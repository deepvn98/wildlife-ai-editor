"""Stage 7: the action-sequence plan (skill: wildlife-visual-sequence-planner, layer 2 and 4).

Before any shot is chosen, Claude organises the REAL, usable footage moments into cause-and-effect sequences (stalk -> approach ->
chase -> outcome -> aftermath), says how sure it is that the moments belong to one event, names the stages the footage does not
contain, and assigns the sequences to narrative beats. Python validates every reference (real moments, each used once, ranked
phases only moving forward) and saves the plan; the picture plan then has to follow it.
"""
from typing import Any

from app.build.pipeline import StageCtx, StageOutcome
from app.build.stages import common
from app.build.stages.phases import PHASES, RANK, RANKED_PHASES
from app.build.stages.visual import beat_windows
from app.build.store import fingerprint, read_optional
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "action-6"
KINDS = ["hunt", "chase", "fight", "interaction", "behavior", "journey", "habitat", "other"]
VERIFICATION = ["same_event_confirmed", "same_event_likely", "unverified"]
ROLES = ["main_action", "reaction", "establishing", "bridge", "b_roll"]

SCHEMA = {
    "type": "object", "required": ["parts"],
    "properties": {"parts": {"type": "array", "items": {
        "type": "object", "required": ["part_id", "sequences"],
        "properties": {"part_id": {"type": "string"}, "overall_note": {"type": "string"}, "sequences": {"type": "array", "items": {
            "type": "object", "required": ["sequence_id", "title", "kind", "event_verification", "beat_ids", "steps"],
            "properties": {
                "sequence_id": {"type": "string"}, "title": {"type": "string"}, "kind": {"type": "string", "enum": KINDS},
                "event_verification": {"type": "string", "enum": VERIFICATION}, "verification_note": {"type": "string"},
                "beat_ids": {"type": "array", "items": {"type": "string"}},
                "steps": {"type": "array", "items": {
                    "type": "object", "required": ["phase", "role", "moment_ids"],
                    "properties": {"phase": {"type": "string", "enum": PHASES}, "role": {"type": "string", "enum": ROLES},
                                   "moment_ids": {"type": "array", "items": {"type": "string"}}, "note": {"type": "string"}},
                }},
                "missing_phases": {"type": "array", "items": {
                    "type": "object", "required": ["phase", "note"], "properties": {"phase": {"type": "string", "enum": PHASES}, "note": {"type": "string"}},
                }},
                "warnings": {"type": "array", "items": {"type": "string"}},
            },
        }}},
    }}},
}

TASK = """Plan the ACTION SEQUENCES of each part (what the real footage can tell, in causal order) BEFORE any shot is chosen.
- `moments` are the only footage you may use (all usable, with phase, screen direction, energy, event cues). Refer to them by moment_id.
- Group moments into sequences: an event told as a chain (hunt, chase, fight, crossing, courtship) or a thread of behaviour / habitat.
  Order the steps in cause-and-effect order. Ranked phases (setup, approach, attack, pursuit, outcome, aftermath) may only move FORWARD along
  `main_action` steps; reaction / establishing / behavior / other steps may sit anywhere (a chase may alternate pursuit and reaction).
- For each sequence give event_verification: same_event_confirmed only when visible cues tie the moments together; same_event_likely when
  consistent but not decisive; unverified when they only look compatible (a folder can hold several different hunts). Explain in verification_note.
  Never join different events into one believable-looking event; put them in separate sequences or mark the join `unverified`.
- missing_phases: stages the story needs that no real moment shows (for example the footage has the chase but not the kill). Never invent a moment.
- beat_ids: the beats this sequence will illustrate (an ordered, non-empty list). A beat may use several sequences.
- EACH CLIP FILE may appear in only ONE step of ONE sequence (a user rule: every clip is used once in the whole film). Several moments of the same
  clip may go together in one step (one continuous shot), but never in two steps. Leave a clip out if it does not serve the story; choose the clip
  whose moments serve the story best when several are similar.
- ORDER OF THE CLIPS: the narration (the voice) decides first what each beat needs. Within a sequence, order the clips so that each one CONNECTS to the
  one before: its `start_state` (how the clip begins) should continue the previous clip's `end_state` (how it ends): same subject, place and light, motion
  going the same way, no jump. `clips` lists every clip with those two states. The file numbers (`story_order`, `file_name`) are only a weak hint;
  never follow them against the voice or against how the pictures connect. Say in the sequence note when a pair does not connect.
- Think like a screenwriter: show the hunter, then the prey's side, return to the main action, use reactions to raise tension, hold a long shot
  when the action is clear, leave calm after a climax. The narration is the time axis; `beats[].window_seconds` is the time each beat has
  (it includes the narration-free gaps), so give a beat enough material but do not overload it.
- Add warnings for anything the editor must know (mixed events, thin footage, weak continuity)."""


# ------------------------------------------------------------------ pipeline interface
def own_input(svc, project_id: str) -> dict:
    if common.is_milestone2(svc, project_id):
        from app.build.stages import action_m2

        return action_m2.own_input(svc, project_id)
    return {"claude": list(svc.runner.config("action_sequence")), "prompt": PROMPT_VERSION}


def has_output(svc, project_id: str) -> bool:
    return any(svc.paths(project_id).action_sequences(p.part_id).exists() for p in common.parts(svc, project_id))


def output(svc, project_id: str) -> dict:
    paths = svc.paths(project_id)
    return {"parts": {p.part_id: read_optional(paths.action_sequences(p.part_id)) for p in common.parts(svc, project_id)}}


# ------------------------------------------------------------------ validation
def usable_moments(fa: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    orders = common.clip_orders(fa["clips"])
    for c in fa["clips"]:
        an = c.get("analysis") or {}
        if c["status"] != "analyzed" or not an.get("usable"):
            continue
        for m in an.get("moments", []):
            if m["usable"]:
                out[m["moment_id"]] = {**m, "clip_id": c["clip_id"], "clip_subject": an.get("subject", ""), "shot_type": an.get("shot_type", "unknown"), "clip_duration_seconds": c["duration_seconds"], **orders[c["clip_id"]]}
    return out


def validate_sequences(data: dict, beat_ids: dict[str, set[str]], moments: dict[str, dict[str, dict]]) -> None:
    common.reject_duplicate_parts(data)
    got = {p["part_id"]: p for p in data.get("parts", [])}
    if set(got) != set(moments):
        raise ValueError(f"The answer must contain exactly these parts: {sorted(moments)}.")
    for pid, entry in got.items():
        used: set[str] = set()
        clip_step: dict[str, tuple[str, int]] = {}
        seen_seq: set[str] = set()
        for s in entry["sequences"]:
            sid = s["sequence_id"]
            if sid in seen_seq:
                raise ValueError(f"Part {pid}: sequence_id {sid!r} appears twice.")
            seen_seq.add(sid)
            if not s["beat_ids"]:
                raise ValueError(f"Part {pid}, sequence {sid}: beat_ids must name at least one beat.")
            for b in s["beat_ids"]:
                if b not in beat_ids[pid]:
                    raise ValueError(f"Part {pid}, sequence {sid}: beat {b!r} does not exist. Valid beats: {sorted(beat_ids[pid])}")
            if not s["steps"]:
                raise ValueError(f"Part {pid}, sequence {sid}: a sequence needs at least one step.")
            last_rank = -1
            for n, st in enumerate(s["steps"], start=1):
                if not st["moment_ids"]:
                    raise ValueError(f"Part {pid}, sequence {sid}, step {n}: moment_ids is empty.")
                for mid in st["moment_ids"]:
                    if mid not in moments[pid]:
                        raise ValueError(f"Part {pid}, sequence {sid}, step {n}: moment {mid!r} is not a usable moment of this part.")
                    if mid in used:
                        raise ValueError(f"Part {pid}: moment {mid} is used twice; footage must not be reused.")
                    used.add(mid)
                    clip = moments[pid][mid]["clip_id"]
                    if clip_step.setdefault(clip, (sid, n)) != (sid, n):
                        raise ValueError(f"Part {pid}: clip {clip} appears in more than one step; each clip file may be used only once. Keep all its moments in one step or use it once.")
                if st["role"] == "main_action":
                    if st["phase"] not in RANK:
                        raise ValueError(f"Part {pid}, sequence {sid}, step {n}: a main_action step needs a ranked phase ({', '.join(RANKED_PHASES)}).")
                    if RANK[st["phase"]] < last_rank:
                        raise ValueError(f"Part {pid}, sequence {sid}, step {n}: phase {st['phase']!r} goes back in the story ({RANKED_PHASES[last_rank]} came before). Ranked phases may only move forward.")
                    last_rank = RANK[st["phase"]]
            for mp in s.get("missing_phases", []):
                if mp["phase"] not in PHASES:
                    raise ValueError(f"Part {pid}, sequence {sid}: unknown missing phase {mp['phase']!r}.")


# ------------------------------------------------------------------ run
def run(ctx: StageCtx) -> StageOutcome:
    if common.is_milestone2(ctx.svc, ctx.project_id):  # Own / Stock projects: the Own chain keeps the user's order
        from app.build.stages import action_m2

        return action_m2.run(ctx)
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    moments: dict[str, dict[str, dict]] = {}
    beat_ids: dict[str, set[str]] = {}
    payload_parts: list[dict] = []
    for p in parts:
        tr = common.transcript(paths, p.part_id)
        words = {w["word_id"]: w for w in tr["words"]}
        beats = common.require_json(paths.beats(p.part_id), "story beats")["beats"]
        timeline = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        fa = common.require_json(paths.footage_analysis(p.part_id), "footage analysis")
        windows = beat_windows(beats, words, timeline)
        orders = common.clip_orders(fa["clips"])
        moments[p.part_id] = usable_moments(fa)
        beat_ids[p.part_id] = {b["beat_id"] for b in beats}
        payload_parts.append({
            "part_id": p.part_id, "name": p.name,
            "beats": [{"beat_id": w["beat"]["beat_id"], "window_seconds": round(w["end"] - w["start"], 2), "text": w["beat"]["text"], "story_purpose": w["beat"]["story_purpose"],
                       "pacing_class": w["beat"]["pacing_class"], "tension_level": w["beat"]["tension_level"], "required_visuals": w["beat"]["required_visuals"]} for w in windows],
            "clips": [{"clip_id": c["clip_id"], "file_name": orders[c["clip_id"]]["file_name"], "story_order": orders[c["clip_id"]]["story_order"], "duration_seconds": c["duration_seconds"],
                       "start_state": c["analysis"].get("start_state", ""), "end_state": c["analysis"].get("end_state", "")}
                      for c in fa["clips"] if c["status"] == "analyzed" and (c.get("analysis") or {}).get("usable")],
            "moments": [{"moment_id": m["moment_id"], "clip_id": m["clip_id"], "start_seconds": m["start_seconds"], "end_seconds": m["end_seconds"],
                         "duration_seconds": round(m["end_seconds"] - m["start_seconds"], 2), "what_happens": m["what_happens"], "phase": m["phase"],
                         "screen_direction": m["screen_direction"], "energy": m["energy"], "event_cues": m["event_cues"], "subject": m["clip_subject"], "shot_type": m["shot_type"],
                         "file_name": m["file_name"], "story_order": m["story_order"]}
                        for m in moments[p.part_id].values()],
        })

    active = {pid_ for pid_, ms in moments.items() if ms}
    chosen: dict[str, dict] = {}
    result = None
    if active:
        sub_moments = {k: moments[k] for k in active}
        ctx.check_cancel()
        ctx.progress(0.2, "Asking Claude for the action sequences", "claude_call", {"what": "action sequences"})
        prompt = common.make_prompt("action_sequence", TASK, {"parts": [x for x in payload_parts if x["part_id"] in active]}, "visual:references/action-sequence-planner.md", visual=True)
        result = svc.runner.call(stage="action_sequence", prompt=prompt, schema=SCHEMA, validate=lambda d: validate_sequences(d, beat_ids, sub_moments), log_dir=paths.ai_calls)
        chosen = {x["part_id"]: x for x in result.data["parts"]}

    stamp = now_iso()
    prov = common.provenance(svc, "action_sequence", PROMPT_VERSION, [result] if result else [])
    fp: dict[str, Any] = {}
    total_seq = 0
    for p in parts:
        entry = chosen.get(p.part_id, {"sequences": [], "overall_note": "No usable footage moments in this part." if p.part_id not in active else ""})
        index: dict[str, dict] = {}
        sequences = []
        for s in entry["sequences"]:
            steps = []
            for n, st in enumerate(s["steps"], start=1):
                steps.append({"step": n, "phase": st["phase"], "role": st["role"], "moment_ids": list(st["moment_ids"]), "note": st.get("note", "")})
                for mid in st["moment_ids"]:
                    index[mid] = {"sequence_id": s["sequence_id"], "step": n, "phase": st["phase"], "role": st["role"]}
            sequences.append({
                "sequence_id": s["sequence_id"], "title": s["title"], "kind": s["kind"], "event_verification": s["event_verification"], "verification_note": s.get("verification_note", ""),
                "beat_ids": list(s["beat_ids"]), "steps": steps, "missing_phases": s.get("missing_phases", []), "warnings": s.get("warnings", []),
            })
        total_seq += len(sequences)
        unassigned = [mid for mid in moments[p.part_id] if mid not in index]
        write_json_atomic(paths.action_sequences(p.part_id), {
            "schema_version": 1, "project_id": pid, "part_id": p.part_id, "order_index": p.index, "created_at": stamp, "updated_at": stamp, "status": "completed",
            "review_state": "unreviewed", "revision": 1, "analysis_provenance": prov, "skill": "wildlife-visual-sequence-planner", "overall_note": entry.get("overall_note", ""),
            "sequences": sequences, "moment_index": index, "unassigned_moment_ids": unassigned, "usable_moments": len(moments[p.part_id]),
        })
        fp[p.part_id] = [[s["sequence_id"], s["event_verification"], [[st["phase"], st["role"], st["moment_ids"]] for st in s["steps"]], s["beat_ids"]] for s in sequences]
    ctx.progress(1.0, "Action sequences saved", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint(fp), summary={"sequences": total_seq, "cost_usd": result.cost_usd if result else 0.0})
