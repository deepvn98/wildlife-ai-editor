"""Stage 8: the picture plan (skill step 10), timed on the EDITED voice clock.

Each beat gets a time window on the edited timeline; the windows tile the whole part. Claude chooses which real,
analysed clip ranges illustrate each beat, FOLLOWING the action sequences planned by the previous stage and judging each cut
against its neighbour (skill: wildlife-visual-sequence-planner). Python validates every range against the analysed footage,
forbids using any clip file more than once (policy chosen by the user: one shot per clip), forbids going back in the story of an event, lays the shots
out back to back and writes whatever is left as an explicit EMPTY slot. Nothing is invented to fill time.
"""
from typing import Any

from app.build import scheduler, voice_check
from app.build.pipeline import StageCtx, StageOutcome
from app.build.stages import common, pacing, voice
from app.build.stages.phases import RANK
from app.build.stages.voice import map_to_edited
from app.build.store import fingerprint, read_optional
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "visual-10"
POLICY = "one_shot_per_clip_leave_empty"
MIN_SHOT_SECONDS = 0.4
EPS = 0.05
MATCH_TYPES = ["direct", "supporting", "establishing", "reaction", "bridge"]

SCHEMA = {
    "type": "object", "required": ["parts"],
    "properties": {"parts": {"type": "array", "items": {
        "type": "object", "required": ["part_id", "beats"],
        "properties": {"part_id": {"type": "string"}, "beats": {"type": "array", "items": {
            "type": "object", "required": ["beat_id", "shots"],
            "properties": {"beat_id": {"type": "string"}, "unfilled_note": {"type": "string"}, "shots": {"type": "array", "items": {
                "type": "object", "required": ["clip_id", "source_in_seconds", "source_out_seconds", "match_type", "reason", "confidence", "continuity_with_previous"],
                "properties": {"clip_id": {"type": "string"}, "source_in_seconds": {"type": "number"}, "source_out_seconds": {"type": "number"},
                               "match_type": {"type": "string", "enum": MATCH_TYPES}, "reason": {"type": "string"}, "confidence": {"type": "number"},
                               "continuity_with_previous": {"type": "string"}},
            }}},
        }}},
    }}},
}

TASK = f"""Plan the picture as a film editor would: shot by shot, judging every cut against the shot before it. For every beat choose an ordered list of
shots from the analysed clips of THAT part only.
- A beat has a `window_seconds` duration on the edited timeline. It includes the narration-free gaps listed in `silent_intervals` (seconds from the start
  of the window): the picture may carry the story alone there. Shots play back to back from the start of the window.
- Follow `action_sequences`. When a beat belongs to a sequence, draw its shots from that sequence's steps, in step order. Across beats the shots of one
  sequence must keep moving FORWARD in the story (setup -> approach -> attack -> pursuit -> outcome -> aftermath); never go back to an earlier stage of the
  same event. Reaction / establishing / behavior shots may sit anywhere. A sequence marked `unverified` must not be presented as one certain event.
- Choose source_in_seconds..source_out_seconds only inside a clip's usable_segments (use the `moments` to know what happens at each time). Each shot should
  last at least {MIN_SHOT_SECONDS}s. One sentence may use several shots and one shot may cover several sentences; not every shot illustrates a sentence.
- WORK PASSAGE BY PASSAGE (see `passage-to-picture.md`): for each beat of the run first decide what HAPPENS in its narration, in order; write the chain of picture steps it
  needs; fill every step with the clip that really shows it; order the chain so each shot's first frame continues the previous last frame. Read your shots
  back as a story without the words: the event must progress without a jump back, a swapped animal or a reversed direction. In `reason` name the step
  ("step 3 of 5: stalking") and the evidence.
- A beat with a `hold` may carry a longer narration-free stretch when the picture shows a REAL, continuous action of one event (an attack, a chase, a takedown):
  for that beat you may fill up to `window_seconds + hold.extra_seconds_allowed`, with whole clips of that action only. Use the extra time for nothing else;
  without such an action keep within `window_seconds`. You never write timestamps: the application decides the gap from the pictures you chose.
- Judge each PAIR of neighbouring shots: action, screen direction, space, time, subject, motion, emotion. Prefer the candidate that continues the motion in
  the same direction. Do not reverse direction, return to an earlier stage, or swap the animal in a way that misleads.
- EACH CLIP FILE MAY APPEAR IN AT MOST ONE SHOT in the whole project (a user rule). Take the single best range of a clip; the rest of that clip stays
  unused. Several different clips that look alike are different clips and may each be used once.
- THE VOICE DECIDES: each beat gets the clips that fit what its narration says. Then, among the fitting clips, choose as the next shot the clip whose
  `start_state` continues how the previous shot ENDS (`end_state`): same subject, place and light, motion going the same way, no jump. The file numbers
  (`story_order`, `file_name`) are only a weak hint; never follow them against the voice or against how the pictures connect. If you place a clip
  far from its number, say why in `reason`.
- FIT THE VOICE: when the clips that belong in a beat are more than its window can hold, do NOT drop clips first: shorten each shot (keep the best part of
  the clip, never below the minimum shot length) so that they all fit. Drop the weakest clip only when shortening is not enough. A clip used shorter is
  fine; the rest of that clip stays unused.
- RHYTHM of this editor: shots mostly 2-6 s (about 4 s), hard cuts, whole clips used from their start when the clip is short. Do not stretch a short
  clip; leave the rest of the window empty (the editor will add stock footage there). Long narration-free gaps are where stock B-roll goes.
- Do not use a shot that would mislead (wrong animal, wrong action, a cause-and-effect the evidence does not support). If a linking shot does not exist
  (see `missing_phases`), choose fewer shots (or none): the rest of the window stays EMPTY on purpose and `unfilled_note` says what is missing.
- Total shot time for a beat should not exceed its window. Give a one-line reason per shot, a confidence 0-1 and `continuity_with_previous`
  (one sentence on how the cut from the previous shot works; say plainly if it is weak; for the very first shot write "first shot")."""


def own_input(svc, project_id: str) -> dict:
    if common.is_milestone2(svc, project_id):
        from app.build.stages import visual_m2

        return visual_m2.own_input(svc, project_id)
    return {"claude": list(svc.runner.config("visual_plan")), "prompt": PROMPT_VERSION, "policy": POLICY, "min_shot": MIN_SHOT_SECONDS}


def has_output(svc, project_id: str) -> bool:
    return svc.paths(project_id).master_editing_plan.exists()


def output(svc, project_id: str) -> dict:
    paths = svc.paths(project_id)
    return {"plan": read_optional(paths.master_editing_plan), "missing_footage": read_optional(paths.missing_footage)}


def beat_windows(beats: list[dict], words: dict[str, dict], timeline: dict) -> list[dict]:
    """Windows tile [0, edited duration]: each beat starts where its first word starts (edited clock) and ends where the next begins."""
    anchors = timeline["anchors"]
    starts = [0.0] + [map_to_edited(anchors, words[b["first_word_id"]]["start_seconds"]) for b in beats[1:]]
    ends = starts[1:] + [timeline["edited_duration_seconds"]]
    return [{"beat": b, "start": s, "end": e} for b, s, e in zip(beats, starts, ends)]


def moment_at(clip: dict, t: float) -> dict | None:
    """The analysed moment of a clip that contains source time t."""
    moments = (clip.get("analysis") or {}).get("moments", [])
    for m in moments:  # exact containment first, so a time just after a boundary belongs to the later moment
        if m["start_seconds"] <= t < m["end_seconds"]:
            return m
    for m in moments:
        if m["start_seconds"] - EPS <= t < m["end_seconds"] + EPS:
            return m
    return None


def validate_visual(data: dict, windows: dict[str, dict[str, dict]], clips: dict[str, dict[str, dict]], sequences: dict[str, dict[str, dict]] | None = None) -> None:
    """`sequences[part_id]` is the saved action plan's moment_index; when given, shots may not go back in the story of an event."""
    common.reject_duplicate_parts(data)
    got = {p["part_id"]: p for p in data.get("parts", [])}
    if set(got) != set(windows):
        raise ValueError(f"The answer must contain exactly these parts: {sorted(windows)}.")
    claimed: list[tuple[str, float, float]] = []
    for pid, entry in got.items():
        seen_beats = set()
        for b in entry["beats"]:
            if b["beat_id"] not in windows[pid]:
                raise ValueError(f"Part {pid}: beat {b['beat_id']!r} does not exist. Valid beats: {sorted(windows[pid])}")
            if b["beat_id"] in seen_beats:
                raise ValueError(f"Part {pid}: beat {b['beat_id']} appears twice.")
            seen_beats.add(b["beat_id"])
            for s in b["shots"]:
                clip = clips[pid].get(s["clip_id"])
                if clip is None:
                    raise ValueError(f"Part {pid}: clip {s['clip_id']!r} is not an analysed clip of this part.")
                a, z = float(s["source_in_seconds"]), float(s["source_out_seconds"])
                if not (0 <= a < z <= clip["duration_seconds"] + EPS):
                    raise ValueError(f"Clip {s['clip_id']}: range {a}-{z} must lie inside 0..{clip['duration_seconds']} with in < out.")
                if z - a < MIN_SHOT_SECONDS - 1e-6:
                    raise ValueError(f"Clip {s['clip_id']}: shots must last at least {MIN_SHOT_SECONDS}s.")
                segs = (clip.get("analysis") or {}).get("usable_segments", [])
                if not any(a >= g["start_seconds"] - EPS and z <= g["end_seconds"] + EPS for g in segs):
                    raise ValueError(f"Clip {s['clip_id']}: range {a}-{z} is not inside one usable segment ({[(g['start_seconds'], g['end_seconds']) for g in segs]}).")
                if any(other_id == s["clip_id"] for other_id, _, _ in claimed):
                    raise ValueError(f"Clip {s['clip_id']} is already used by another shot; each clip file may be used only once in the whole project.")
                claimed.append((s["clip_id"], a, z))
        if sequences is not None:
            order = {bid: i for i, bid in enumerate(windows[pid])}
            last: dict[str, tuple[int, str]] = {}
            for b in sorted(entry["beats"], key=lambda x: order[x["beat_id"]]):
                for s in b["shots"]:
                    m = moment_at(clips[pid][s["clip_id"]], float(s["source_in_seconds"]) + 0.02)
                    link = sequences[pid].get(m["moment_id"]) if m else None
                    if not link or link["role"] != "main_action" or link["phase"] not in RANK:
                        continue
                    rank = RANK[link["phase"]]
                    if link["sequence_id"] in last and rank < last[link["sequence_id"]][0]:
                        raise ValueError(f"Part {pid}, beat {b['beat_id']}: a {link['phase']} shot of sequence {link['sequence_id']} comes after a {last[link['sequence_id']][1]} shot; "
                                         "an event cannot go back to an earlier stage. Reorder, or leave that part empty.")
                    last[link["sequence_id"]] = (rank, link["phase"])


def silent_intervals(timeline: dict, start: float, end: float) -> list[list[float]]:
    """The narration-free gaps of the edited voice that fall inside [start, end], as seconds from `start`."""
    out = []
    for ins in timeline["insertions"]:
        a, z = max(start, ins["edited_start_seconds"]), min(end, ins["edited_end_seconds"])
        if z - a > 0.01:
            out.append([round(a - start, 2), round(z - start, 2)])
    return out


def _cnt(beats_by_id: dict) -> dict:
    return {"beats": len(beats_by_id), "shots": sum(len(b["shots"]) for b in beats_by_id.values())}


def integrity_report(raw: dict, mapped: dict, beats: list[dict], min_shot: float) -> dict:
    """What Claude returned against what the plan keeps. `raw`/`mapped` = {"beats": n, "shots": n}; `beats` = one dict per beat window:
    {beat_id, claude (shots returned), placed (shots laid out), room_left (seconds of the window still free after the last placed shot)}.
    A shot that was not placed is a LEGITIMATE drop only when the window really had no room left (less than the minimum shot); anything else, and any
    difference between the raw and the kept counts, is a LOSS caused by processing, never a timeline limit."""
    lost, dropped = [], []
    if (raw["beats"], raw["shots"]) != (mapped["beats"], mapped["shots"]):
        lost.append({"type": "overwritten", "detail": f"Claude returned {raw['shots']} shots in {raw['beats']} beat entries; {mapped['shots']} shots in {mapped['beats']} were kept."})
    for b in beats:
        n = b["claude"] - b["placed"]
        if n <= 0:
            continue
        item = {"beat_id": b["beat_id"], "shots": n, "room_left_seconds": round(b["room_left"], 3)}
        if b["room_left"] < min_shot - 1e-6:
            dropped.append({**item, "reason": "the beat's window is full: less than the minimum shot length is left"})
        else:
            lost.append({"type": "not_placed", **item, "detail": f"{n} shot(s) of {b['beat_id']} were not placed although {b['room_left']:.2f} s of the window were free."})
    return {"claude_beats": raw["beats"], "claude_shots": raw["shots"], "placed_shots": sum(b["placed"] for b in beats), "dropped_for_timeline_limit": dropped, "lost": lost}


def layout(shots: list[dict], start: float, end: float) -> tuple[list[dict], float]:
    """Back-to-back from the window start; the last shot is trimmed to fit; returns (placed shots, filled_until). (The scheduler does the work.)"""
    return scheduler.layout(shots, start, end, scheduler.Config(min_shot_seconds=MIN_SHOT_SECONDS, fps=24.0))


def part_fps(fa: dict, default: float) -> float:
    """The frame rate the part's sequence will have: the most common rate among its analysed clips."""
    rates = [round(float(c.get("fps") or 0), 3) for c in fa.get("clips", []) if c.get("status") == "analyzed" and c.get("fps")]
    return max(set(rates), key=rates.count) if rates else default


def is_real_action(meta: dict) -> bool:
    """A shot that really shows the main action of a verified event: the only kind that may ask for a longer gap."""
    return bool(meta.get("phase") in pacing.ACTION_PHASES and meta.get("sequence_role") == "main_action" and meta.get("verification") != "unverified"
                and float(meta.get("confidence", 0)) >= 0.5 and meta.get("match_type") in ("direct", "supporting"))


def holds_of(plan: dict, boundaries: list[dict], scfg: scheduler.Config) -> dict[str, list[dict]]:
    """The hold boundaries of a part by beat: where the gap may grow, and by how much at most."""
    by_gap = {b["gap_id"]: b for b in boundaries}
    out: dict[str, list[dict]] = {}
    for h in plan.get("holds", []) or []:
        b = by_gap.get(h["gap_id"])
        if not b or not b["safe"]:
            continue
        cap = min(float(h["max_gap_seconds"]), scfg.action_hold_max_seconds)
        base = max(b["existing_gap_seconds"], scfg.sentence_gap_seconds)
        out.setdefault(b["beat_id"], []).append({"gap_id": h["gap_id"], "max_gap": cap, "existing": b["existing_gap_seconds"], "at_seconds": b["at_seconds"], "extra_allowed": round(max(0.0, cap - base), 2)})
    return out


def matches_base(tl: dict, plan: dict) -> bool:
    """True when the rendered voice has exactly the pauses the pacing plan proposed (the BASE voice), i.e. no earlier run of this step extended a gap."""
    gid_of = {x["pause_id"]: x["gap_id"] for x in plan.get("pauses", [])}
    cur = {(a.get("gap_id") or gid_of.get(a["pause_id"]) or a["pause_id"]): a["pause_seconds"] for a in tl.get("anchors", [])}
    base = {x["gap_id"]: x["additional_pause_seconds"] for x in plan.get("pauses", [])}
    return cur.keys() == base.keys() and all(abs(cur[k] - base[k]) < 0.002 for k in base)


def reset_to_base_voice(svc, pid: str, paths, parts, cfg: dict) -> bool:
    """An earlier run of this step may have grown a gap in the rendered voice. Measuring the pictures against that longer voice would see no need and
    would count the growth twice, so the base voice is rendered again first (same code, same verification) and the scheduler decides from scratch."""
    reset = False
    for p in parts:
        plan, tl = read_optional(paths.pacing_plan(p.part_id)), read_optional(paths.voice_timeline(p.part_id))
        if plan and tl and plan.get("pauses") is not None and not matches_base(tl, plan):
            voice.render_part(svc, pid, paths, p, plan["pauses"], common.alignment(paths, p.part_id), render_status="preview_rendered", revision=tl.get("revision", 1) + 1,
                              stamp=tl.get("created_at"))
            reset = True
    if reset:
        voice.write_master(svc, pid, paths, [common.require_json(paths.voice_timeline(x.part_id), "voice timeline") for x in parts], cfg)
    return reset


def run(ctx: StageCtx) -> StageOutcome:
    if common.is_milestone2(ctx.svc, ctx.project_id):  # Own chain in the climax, Stock elsewhere
        from app.build.stages import visual_m2

        return visual_m2.run(ctx)
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    cfg = common.build_settings(svc, pid)
    reset_to_base_voice(svc, pid, paths, parts, cfg)
    master = common.require_json(paths.master_voice_timeline, "master voice timeline")
    offsets = {p["part_id"]: p["global_start_seconds"] for p in master["parts"]}

    windows: dict[str, dict[str, dict]] = {}
    clips: dict[str, dict[str, dict]] = {}
    seq_index: dict[str, dict] = {}
    seq_plans: dict[str, dict] = {}
    plans: dict[str, dict] = {}
    holds: dict[str, dict[str, list[dict]]] = {}
    scfgs: dict[str, scheduler.Config] = {}
    beats_of: dict[str, list[dict]] = {}
    words_of: dict[str, dict] = {}
    payload_parts = []
    for p in parts:
        tr = common.transcript(paths, p.part_id)
        words = {w["word_id"]: w for w in tr["words"]}
        beats = common.require_json(paths.beats(p.part_id), "story beats")["beats"]
        beats_of[p.part_id], words_of[p.part_id] = beats, words
        timeline = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        fa = common.require_json(paths.footage_analysis(p.part_id), "footage analysis")
        scfgs[p.part_id] = scheduler.Config.from_settings(cfg, part_fps(fa, scheduler.Config().fps))
        plans[p.part_id] = read_optional(paths.pacing_plan(p.part_id)) or {}
        holds[p.part_id] = holds_of(plans[p.part_id], pacing.sentence_boundaries(paths, p, beats), scfgs[p.part_id]) if plans[p.part_id].get("holds") else {}
        w = beat_windows(beats, words, timeline)
        windows[p.part_id] = {x["beat"]["beat_id"]: x for x in w}
        orders = common.clip_orders(fa["clips"])
        clips[p.part_id] = {c["clip_id"]: c for c in fa["clips"] if c["status"] == "analyzed" and (c.get("analysis") or {}).get("usable")}
        seq_plan = common.require_json(paths.action_sequences(p.part_id), "action sequence plan")
        seq_index[p.part_id] = seq_plan["moment_index"]
        seq_plans[p.part_id] = seq_plan

        def beat_entry(x, hs=holds[p.part_id]):
            e = {"beat_id": x["beat"]["beat_id"], "window_seconds": round(x["end"] - x["start"], 2), "silent_intervals": silent_intervals(timeline, x["start"], x["end"]),
                 "text": x["beat"]["text"], "pacing_class": x["beat"]["pacing_class"], "required_visuals": x["beat"]["required_visuals"], "search_terms": x["beat"]["search_terms"]}
            extra = round(sum(h["extra_allowed"] for h in hs.get(x["beat"]["beat_id"], [])), 2)
            if extra > 0:
                e["hold"] = {"extra_seconds_allowed": extra}
            return e

        payload_parts.append({
            "part_id": p.part_id, "name": p.name, "edited_duration_seconds": round(timeline["edited_duration_seconds"], 2),
            "beats": [beat_entry(x) for x in w],
            "action_sequences": [{"sequence_id": q["sequence_id"], "title": q["title"], "kind": q["kind"], "event_verification": q["event_verification"], "verification_note": q["verification_note"],
                                  "beat_ids": q["beat_ids"], "steps": q["steps"], "missing_phases": q["missing_phases"], "warnings": q["warnings"]} for q in seq_plan["sequences"]],
            "clips": [{"clip_id": c["clip_id"], "file_name": orders[c["clip_id"]]["file_name"], "story_order": orders[c["clip_id"]]["story_order"], "start_state": c["analysis"].get("start_state", ""), "end_state": c["analysis"].get("end_state", ""),
                       "duration_seconds": c["duration_seconds"], "subject": c["analysis"]["subject"], "action": c["analysis"]["action"], "shot_type": c["analysis"]["shot_type"],
                       "environment": c["analysis"]["environment"], "usable_segments": c["analysis"]["usable_segments"],
                       "moments": [{"moment_id": m["moment_id"], "start_seconds": m["start_seconds"], "end_seconds": m["end_seconds"], "what_happens": m["what_happens"], "phase": m["phase"],
                                    "screen_direction": m["screen_direction"], "energy": m["energy"]} for m in c["analysis"]["moments"] if m["usable"]]} for c in clips[p.part_id].values()],
        })

    ctx.check_cancel()
    ctx.progress(0.2, "Asking Claude for the picture plan", "claude_call", {"what": "visual"})
    prompt = common.make_prompt("visual_plan", TASK, {"policy": POLICY, "parts": payload_parts}, "references/footage-and-rhythm.md", "visual:references/continuity-and-selection.md", "visual:references/passage-to-picture.md", visual=True)
    result = svc.runner.call(stage="visual_plan", prompt=prompt, schema=SCHEMA, validate=lambda d: validate_visual(d, windows, clips, seq_index), log_dir=paths.ai_calls)
    prov = common.provenance(svc, "visual_plan", PROMPT_VERSION, [result])
    stamp = now_iso()
    by_part = {p["part_id"]: {b["beat_id"]: b for b in p["beats"]} for p in result.data["parts"]}
    raw_counts = {"beats": sum(len(p["beats"]) for p in result.data["parts"]), "shots": sum(len(b["shots"]) for p in result.data["parts"] for b in p["beats"])}
    mapped_counts = {"beats": sum(len(v) for v in by_part.values()), "shots": sum(len(b["shots"]) for v in by_part.values() for b in v.values())}
    outcomes: dict[str, list[dict]] = {}

    def meta_of(part_id: str, s: dict) -> dict:
        clip = clips[part_id][s["clip_id"]]
        mom = moment_at(clip, float(s["source_in_seconds"]) + 0.02)
        link = seq_index[part_id].get(mom["moment_id"]) if mom else None
        seq = next((q for q in seq_plans[part_id]["sequences"] if link and q["sequence_id"] == link["sequence_id"]), None)
        return {"phase": mom["phase"] if mom else None, "sequence_role": link["role"] if link else None, "verification": seq["event_verification"] if seq else None,
                "confidence": s["confidence"], "match_type": s["match_type"], "moment": mom, "link": link, "clip": clip}

    # ---- the scheduler decides the gaps: a hold grows only when the pictures really show a continuous action that needs the time
    schedule: dict[str, dict] = {}
    changed: list[str] = []
    for p in parts:
        ctx.check_cancel()
        scfg, decisions, needs = scfgs[p.part_id], [], {}
        for bid, hs in holds[p.part_id].items():
            claude_beat = by_part.get(p.part_id, {}).get(bid, {"shots": []})
            win = windows[p.part_id][bid]
            placed, _ = scheduler.layout(claude_beat["shots"], win["start"], win["end"], scfg, allow_overflow=1e9)  # measure what the action really needs, not what was allowed
            cluster = [s for s in placed if is_real_action(meta_of(p.part_id, s))]
            remaining = scheduler.plan_extension(win["end"], cluster)
            needs[bid] = round(remaining, 3)
            for h in hs:
                d = scheduler.resolve_gap(h["gap_id"], h["existing"], True, scheduler.ROLE_ACTION_HOLD, scfg, max_gap=h["max_gap"], hold_need=remaining if remaining > 0 else None)
                remaining = max(0.0, remaining - max(0.0, d.final - d.base))
                decisions.append((h, d))
        if not decisions:
            continue
        schedule[p.part_id] = {"decisions": [{**d.as_dict(), "beat_id": next(b for b, hs in holds[p.part_id].items() if h in hs), "needed_extra_seconds": needs.get(next(b for b, hs in holds[p.part_id].items() if h in hs))}
                                            for h, d in decisions]}
        if any(d.stretched for _, d in decisions):
            old = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
            pauses = [dict(x) for x in plans[p.part_id]["pauses"]]
            for h, d in decisions:
                if not d.stretched:
                    continue
                rec = next((x for x in pauses if x["gap_id"] == h["gap_id"]), None)
                if rec is None:
                    nxt = 1 + max([int(x["pause_id"][1:]) for x in pauses if x["pause_id"][1:].isdigit()] or [0])
                    rec = {"pause_id": f"p{nxt:03d}", "gap_id": h["gap_id"], "anchor_source_seconds": h["at_seconds"], "additional_pause_seconds": 0.0, "role": scheduler.ROLE_ACTION_HOLD}
                    pauses.append(rec)
                rec["additional_pause_seconds"] = d.additional
                rec["role"] = scheduler.ROLE_ACTION_HOLD
            part = next(x for x in parts if x.part_id == p.part_id)
            ctx.progress(0.5, f"Part {part.index + 1}: a gap grows for real action; rendering the final voice", "voice_render", {"n": part.index + 1, "total": len(parts)})
            voice.render_part(svc, pid, paths, part, pauses, common.alignment(paths, p.part_id), render_status="final_rendered", revision=old.get("revision", 1) + 1, stamp=old.get("created_at"),
                              note="Final voice: the scheduler grew a gap so real action can play; the narration itself is unchanged.")
            changed.append(p.part_id)

    if changed:  # part offsets move, every window of the changed parts is recomputed
        timelines = [common.require_json(paths.voice_timeline(x.part_id), "voice timeline") for x in parts]
        master = voice.write_master(svc, pid, paths, timelines, cfg)
        offsets = {x["part_id"]: x["global_start_seconds"] for x in master["parts"]}
        for p in parts:
            timeline = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
            windows[p.part_id] = {x["beat"]["beat_id"]: x for x in beat_windows(beats_of[p.part_id], words_of[p.part_id], timeline)}

    # ---- the mandatory voice check: any failure stops the build before a plan is written
    for p in parts:
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        report = voice_check.check_rendered_voice(tl, common.alignment(paths, p.part_id)["speech_intervals"], scfgs[p.part_id].fps, scfgs[p.part_id].frame_tolerance)
        if report["verdict"] != "pass":
            raise AppError("voice_check_failed", "The edited voice does not match the source narration: " + "; ".join(f["detail"] for f in report["findings"][:3]), 422, {"part_id": p.part_id, "findings": report["findings"]})

    all_shots: list[dict[str, Any]] = []
    all_unfilled: list[dict[str, Any]] = []
    fp_content: dict[str, list] = {}
    for p in parts:
        scfg = scfgs[p.part_id]
        shots, unfilled, n = [], [], 0
        for bid, win in windows[p.part_id].items():
            claude_beat = by_part.get(p.part_id, {}).get(bid, {"shots": [], "unfilled_note": ""})
            placed, filled_until = scheduler.layout(claude_beat["shots"], win["start"], win["end"], scfg)
            outcomes.setdefault(p.part_id, []).append({"beat_id": bid, "claude": len(claude_beat["shots"]), "placed": len(placed), "room_left": win["end"] - filled_until})
            for s in placed:
                n += 1
                m = meta_of(p.part_id, s)
                clip, mom, link = m["clip"], m["moment"], m["link"]
                shots.append({
                    "shot_id": f"{p.part_id}_sh{n:03d}", "beat_id": bid, "part_id": p.part_id, "media_id": s["clip_id"], "media_path": clip["path"],
                    "verified_source_in_seconds": round(float(s["source_in_seconds"]), 3), "verified_source_out_seconds": s["source_out_seconds"],
                    "edited_part_start_seconds": s["edited_start"], "edited_part_end_seconds": s["edited_end"],
                    "project_start_seconds": round(offsets[p.part_id] + s["edited_start"], 4), "project_end_seconds": round(offsets[p.part_id] + s["edited_end"], 4),
                    "match_type": s["match_type"], "continuity_notes": s["reason"], "confidence": round(float(s["confidence"]), 2), "evidence_type": "sampled_frames",
                    "continuity_with_previous": s.get("continuity_with_previous", ""), "moment_id": mom["moment_id"] if mom else None,
                    "moment_description": mom["what_happens"] if mom else "", "phase": mom["phase"] if mom else None, "screen_direction": mom["screen_direction"] if mom else None,
                    "energy": mom["energy"] if mom else None, "sequence_id": link["sequence_id"] if link else None, "sequence_role": link["role"] if link else None,
                    "review_state": "unreviewed",
                })
            if win["end"] - filled_until > 0.04:
                unfilled.append({
                    "type": "unfilled_visual_slot", "beat_id": bid, "part_id": p.part_id, "edited_part_start_seconds": round(filled_until, 3), "edited_part_end_seconds": round(win["end"], 3),
                    "project_start_seconds": round(offsets[p.part_id] + filled_until, 3), "project_end_seconds": round(offsets[p.part_id] + win["end"], 3),
                    "duration_seconds": round(win["end"] - filled_until, 3), "reason": "no_suitable_unused_footage" if not claude_beat["shots"] else "footage_shorter_than_beat",
                    "desired_visual": win["beat"]["required_visuals"], "search_terms": win["beat"]["search_terms"], "note": claude_beat.get("unfilled_note", ""),
                    "missing_phases": [{"sequence_id": q["sequence_id"], **mp} for q in seq_plans[p.part_id]["sequences"] if bid in q["beat_ids"] for mp in q["missing_phases"]],
                })
        timeline = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        write_json_atomic(paths.visual_plan(p.part_id), {
            "schema_version": 1, "project_id": pid, "part_id": p.part_id, "order_index": p.index, "created_at": stamp, "updated_at": stamp, "status": "completed",
            "review_state": "unreviewed", "revision": 1, "analysis_provenance": prov, "policy": POLICY, "edited_duration_seconds": timeline["edited_duration_seconds"],
            "global_start_seconds": offsets[p.part_id], "fps": scfg.fps, "shots": shots, "unfilled_slots": unfilled,
            "integrity": integrity_report(_cnt(by_part.get(p.part_id, {})), _cnt(by_part.get(p.part_id, {})), outcomes.get(p.part_id, []), scfg.min_shot_seconds),
        })
        sched = schedule.get(p.part_id, {"decisions": []})
        write_json_atomic(paths.gap_schedule(p.part_id), {
            "schema_version": 1, "project_id": pid, "part_id": p.part_id, "created_at": stamp, "updated_at": stamp, "decided_by": "scheduler",
            "config": {"sentence_gap_seconds": scfg.sentence_gap_seconds, "action_hold_max_seconds": scfg.action_hold_max_seconds, "fps": scfg.fps, "frame_tolerance_frames": scfg.frame_tolerance},
            "decisions": sched["decisions"], "voice_revision": timeline.get("revision", 1), "voice_render_status": timeline.get("render_status"),
        })
        all_shots += shots
        all_unfilled += unfilled
        fp_content[p.part_id] = [[s["media_id"], s["verified_source_in_seconds"], s["verified_source_out_seconds"], s["edited_part_start_seconds"]] for s in shots]

    report = integrity_report(raw_counts, mapped_counts, [b for v in outcomes.values() for b in v], min(c.min_shot_seconds for c in scfgs.values()))
    if report["lost"]:  # nothing may vanish silently: stop before a plan with missing shots is saved or approved
        raise AppError("visual_plan_integrity", "The picture plan lost shots while it was being built: " + "; ".join(x["detail"] for x in report["lost"][:3]), 500, {"integrity": report})
    approvals = [{"part_id": pid_, "gap_id": d["gap_id"], "requested_gap_seconds": d["requested_gap_seconds"], "capped_at_seconds": d["final_gap_seconds"], "reason": d["reasons"][-1]}
                 for pid_, sc in schedule.items() for d in sc["decisions"] if d["needs_approval"]]
    pauses = []
    for p in parts:
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        for ins in tl["insertions"]:
            pauses.append({"part_id": p.part_id, "pause_id": ins["pause_id"], "project_start_seconds": round(offsets[p.part_id] + ins["edited_start_seconds"], 3),
                           "project_end_seconds": round(offsets[p.part_id] + ins["edited_end_seconds"], 3)})
    total = master["total_duration_seconds"]
    filled = sum(s["project_end_seconds"] - s["project_start_seconds"] for s in all_shots)
    write_json_atomic(paths.master_editing_plan, {
        "schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "completed", "review_state": "unreviewed", "revision": 1,
        "analysis_provenance": prov, "policy": POLICY, "parts": master["parts"], "total_duration_seconds": total, "shots": all_shots, "unfilled_slots": all_unfilled,
        "pauses": pauses, "approval_requests": approvals, "sound": {"music_cues": [], "sfx_cues": [], "note": "Music and SFX are not planned in this version."},
        "timestamps_decided_by": "scheduler", "fps": {pid_: scfgs[pid_].fps for pid_ in scfgs},
        "totals": {"shots": len(all_shots), "filled_seconds": round(filled, 2), "unfilled_seconds": round(sum(u["duration_seconds"] for u in all_unfilled), 2),
                   "coverage_percent": round(100 * filled / total, 1) if total else 0.0},
    })
    write_json_atomic(paths.missing_footage, {"schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "completed", "slots": all_unfilled})
    ctx.progress(1.0, "Picture plan saved", "stage_saved", {})
    gaps_fp = {pid_: [[d["gap_id"], d["final_gap_seconds"]] for d in sc["decisions"]] for pid_, sc in schedule.items()}
    return StageOutcome(output_fp=fingerprint({"shots": fp_content, "gaps": gaps_fp, "unfilled": [[u["part_id"], u["edited_part_start_seconds"], u["edited_part_end_seconds"]] for u in all_unfilled]}),
                        summary={"shots": len(all_shots), "unfilled_slots": len(all_unfilled), "stretched_gaps": sum(len([d for d in sc["decisions"] if d["stretched"]]) for sc in schedule.values()),
                                 "approval_requests": len(approvals), "cost_usd": result.cost_usd})
