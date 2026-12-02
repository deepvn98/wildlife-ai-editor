"""Stages 3 and 5: the narration pauses (skill steps 6 and 8, the two-pass pacing) under the user's sentence rule.

RULE (set by the user): two consecutive sentences are `sentence_gap_seconds` (5.5 s) apart in the edited voice. Python applies
that to every sentence boundary that the audio measurement proved silent, so no cut can land inside a word. The only
exception is a run of closely linked supporting sentences: Claude groups those boundaries and chooses a shorter gap for each
(0 .. 5.5 s). Pass A (story-first) makes the grouping; pass B (footage-informed) may only retune the gaps inside the groups.
"""
from typing import Any, Optional

from app.build import scheduler
from app.build.pipeline import StageCtx, StageOutcome
from app.build.stages import common
from app.build.store import fingerprint, read_optional
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "pacing-4"
PAUSE_TYPES = ["supporting_continuation", "breath", "information_absorption", "suspense", "story_transition"]
MAX_GROUPED_SHARE = 0.6  # most boundaries must keep the full gap, otherwise the rule is only a suggestion
MIN_GROUP_CHECK = 6  # below this many boundaries the share limit is not applied
EPS = 0.005

SCHEMA = {
    "type": "object", "required": ["rationale", "parts"],
    "properties": {
        "rationale": {"type": "string"},
        "parts": {"type": "array", "items": {
            "type": "object", "required": ["part_id", "grouped"],
            "properties": {"part_id": {"type": "string"}, "grouped": {"type": "array", "items": {
                "type": "object", "required": ["gap_id", "resulting_gap_seconds", "pause_type", "reason", "confidence"],
                "properties": {
                    "gap_id": {"type": "string"}, "resulting_gap_seconds": {"type": "number"},
                    "pause_type": {"type": "string", "enum": PAUSE_TYPES}, "reason": {"type": "string"}, "confidence": {"type": "number"},
                    "role": {"type": "string", "enum": [scheduler.ROLE_SUPPORTING, scheduler.ROLE_REST]},
                    "min_gap_seconds": {"type": "number"}, "max_gap_seconds": {"type": "number"},
                },
            }},
            "holds": {"type": "array", "items": {
                "type": "object", "required": ["gap_id", "max_gap_seconds", "reason", "confidence"],
                "properties": {"gap_id": {"type": "string"}, "max_gap_seconds": {"type": "number"}, "reason": {"type": "string"}, "confidence": {"type": "number"}},
            }}},
        }},
    },
}

RULE = """PROJECT RULE (set by the user; it overrides any pause budget or percentage in the skill):
every sentence is separated from the next by exactly {gap} seconds of total gap in the edited voice. The application applies this
to every sentence boundary itself. You decide ONLY the exceptions: boundaries between closely linked SUPPORTING sentences
that must run on (a sentence that merely completes, clarifies, or continues the previous thought; an immediate follow-up;
a list or an enumeration; a short exclamation attached to the sentence before it)."""

TASK_A = RULE + """

PASS A - story-first. `parts[].sentences` lists every sentence in order; each has `gap_after` (the boundary to the next sentence:
gap_id, existing_gap_seconds, ends_beat) or null for the last sentence.
- Return `grouped`: the boundaries (by gap_id) whose sentences are supporting/continuous, each with `resulting_gap_seconds`
  = the TOTAL gap you want there (0 up to {gap}; it includes the existing gap, so a value below existing_gap_seconds means no extra pause).
  Typical: tightly linked 0-1.0 s, a light connection 1.0-2.5 s, a mild shift of thought 2.5-4.0 s.
- Do not group boundaries that end a beat or start a new thought; those keep the full {gap} s. Group sparingly: most boundaries
  must keep the full gap. An empty `grouped` list is valid when every sentence stands on its own.
- Footage has not been analysed yet, so decide only from the story. Give a short reason and a confidence 0-1 for every group."""

TASK_B = RULE + """

PASS B - footage-informed refinement. `current_grouped` are the pass-A exceptions. Using the real footage evidence in `footage`
(what the animals actually do, the action sequences that exist), retune ONLY these boundaries: lengthen a gap so an observable
behaviour can play, or shorten it when the footage cannot carry the time. You may NOT add or remove boundaries and you may not
touch the boundaries that keep the full gap. Return exactly the same gap_ids, with the new `resulting_gap_seconds` (0 up to {gap}).
You may also return `holds`: boundaries that keep the full gap but where the footage shows a REAL, continuous action (a chase, an attack, a takedown) that
deserves a longer narration-free stretch so the picture can carry it alone. For each hold give `max_gap_seconds` (the longest total gap you would accept,
at most {hold_max}; this is a LIMIT, not a target) and a reason that names the footage. The application, not you, decides the actual gap from the pictures
it finally uses, and only grows it when that action really exists. Propose no hold when you are not sure; most scripts need none. A hold boundary must not
be one of the grouped boundaries. You propose roles and limits only: never positions or timestamps."""


# ------------------------------------------------------------------ data from the transcript
def sentences_of(paths, part: "common.Part", beats: list[dict]) -> tuple[list[dict], list[dict]]:
    """(sentences, boundaries). A boundary is a sentence-end gap; `safe` says the audio proved it silent."""
    tr, al = common.transcript(paths, part.part_id), common.alignment(paths, part.part_id)
    words = tr["words"]
    index = {w["word_id"]: i for i, w in enumerate(words)}
    spans = [(index[b["first_word_id"]], index[b["last_word_id"]], b["beat_id"]) for b in beats]
    beat_ends = {z for _, z, _ in spans}
    gap_after = {g["after_word_id"]: g for g in al["gaps"]}

    def beat_of(i: int) -> str:
        for a, z, bid in spans:
            if a <= i <= z:
                return bid
        return spans[-1][2]

    sentences, boundaries, cur = [], [], []
    for i, w in enumerate(words):
        cur.append(w)
        g = gap_after.get(w["word_id"])
        if g is not None and g["sentence_end"]:
            text = " ".join(x["text"].strip() for x in cur)
            boundary = {
                "gap_id": g["gap_id"], "safe": bool(g["silence_confirmed"]), "beat_id": beat_of(i), "at_seconds": g["safe_anchor_seconds"],
                "existing_gap_seconds": g["existing_gap_seconds"], "ends_beat": i in beat_ends, "after_word_id": w["word_id"], "before_word_id": g["before_word_id"],
            }
            boundaries.append(boundary)
            sentences.append({"text": text, "start_seconds": cur[0]["start_seconds"], "end_seconds": w["end_seconds"], "boundary": boundary})
            cur = []
    if cur:
        sentences.append({"text": " ".join(x["text"].strip() for x in cur), "start_seconds": cur[0]["start_seconds"], "end_seconds": cur[-1]["end_seconds"], "boundary": None})
    return sentences, boundaries


def sentence_boundaries(paths, part, beats) -> list[dict]:
    return sentences_of(paths, part, beats)[1]


# ------------------------------------------------------------------ validation and planning
def validate_grouped(data: dict, safe_ids: dict[str, set[str]], cfg: dict, locked: Optional[dict[str, set[str]]] = None, allow_holds: bool = False) -> None:
    """`locked` (pass B): the exact set of gap_ids each part must return."""
    limit = cfg["sentence_gap_seconds"]
    common.reject_duplicate_parts(data)
    got = {p["part_id"]: p for p in data.get("parts", [])}
    if set(got) != set(safe_ids):
        raise ValueError(f"The answer must contain exactly these parts: {sorted(safe_ids)}.")
    for pid, entry in got.items():
        seen: set[str] = set()
        for g in entry["grouped"]:
            gid = g["gap_id"]
            if gid not in safe_ids[pid]:
                raise ValueError(f"Part {pid}: {gid!r} is not a sentence boundary you may group. Allowed: {sorted(safe_ids[pid])[:60]}")
            if gid in seen:
                raise ValueError(f"Part {pid}: boundary {gid} is listed twice.")
            seen.add(gid)
            if not 0.0 <= float(g["resulting_gap_seconds"]) <= limit + 1e-9:
                raise ValueError(f"Part {pid}, boundary {gid}: resulting_gap_seconds must be between 0 and {limit}.")
            if not 0.0 <= float(g["confidence"]) <= 1.0:
                raise ValueError(f"Part {pid}, boundary {gid}: confidence must be between 0 and 1.")
        held: set[str] = set()
        for h in entry.get("holds", []) or []:
            hid = h["gap_id"]
            if not allow_holds:
                raise ValueError(f"Part {pid}: holds are decided in pass B, not in this pass.")
            if hid not in safe_ids[pid] or hid in seen or hid in held:
                raise ValueError(f"Part {pid}: {hid!r} cannot be a hold (it must be a safe sentence boundary, not grouped, and listed once).")
            held.add(hid)
            if not 0.0 < float(h["max_gap_seconds"]) <= float(cfg.get("action_hold_max_seconds", scheduler.Config().action_hold_max_seconds)) + 1e-9:
                raise ValueError(f"Part {pid}, hold {hid}: max_gap_seconds must be above 0 and at most {cfg.get('action_hold_max_seconds', scheduler.Config().action_hold_max_seconds)}.")
            if not 0.0 <= float(h["confidence"]) <= 1.0:
                raise ValueError(f"Part {pid}, hold {hid}: confidence must be between 0 and 1.")
        if locked is not None:
            if seen != locked[pid]:
                raise ValueError(f"Part {pid}: return exactly the boundaries {sorted(locked[pid])} (no more, no fewer); you returned {sorted(seen)}.")
        elif len(safe_ids[pid]) >= MIN_GROUP_CHECK and len(seen) > MAX_GROUPED_SHARE * len(safe_ids[pid]):
            raise ValueError(f"Part {pid}: {len(seen)} of {len(safe_ids[pid])} boundaries grouped is too many; the rule is {limit} s between sentences. Group at most {int(MAX_GROUPED_SHARE * 100)}%.")


def plan_gaps(boundaries: list[dict], grouped: dict[str, dict], limit: float, holds: Optional[dict[str, dict]] = None) -> list[dict]:
    """One record per safe boundary. The scheduler resolves every gap: grouped boundaries use Claude's total gap (a supporting sentence or a rest), the others the
    user's rule, a hold the user's rule too until the pictures show real action (decided later, in the picture step)."""
    cfg = scheduler.Config(sentence_gap_seconds=limit, band_low=min(5.0, limit), band_high=max(6.0, limit))
    out = []
    for b in boundaries:
        if not b["safe"]:
            continue
        g, h = grouped.get(b["gap_id"]), (holds or {}).get(b["gap_id"])
        if g:
            role = scheduler.role_for(g.get("pause_type") or "supporting_continuation", g.get("role"))
            d = scheduler.resolve_gap(b["gap_id"], b["existing_gap_seconds"], True, role, cfg, proposed=float(g["resulting_gap_seconds"]), min_gap=g.get("min_gap_seconds"), max_gap=g.get("max_gap_seconds"))
        elif h:
            d = scheduler.resolve_gap(b["gap_id"], b["existing_gap_seconds"], True, scheduler.ROLE_ACTION_HOLD, cfg, max_gap=float(h["max_gap_seconds"]))
        else:
            d = scheduler.resolve_gap(b["gap_id"], b["existing_gap_seconds"], True, scheduler.ROLE_INDEPENDENT, cfg)
        out.append({"boundary": b, "grouped": g, "hold": h, "role": d.role, "target": round(d.final, 2), "additional": round(d.additional, 2)})
    return out


class _Pacing:
    def __init__(self, label: str) -> None:
        self.label = label  # "A" or "B"
        self.stage = f"pacing_pass_{label.lower()}"

    # ---- pipeline interface
    def own_input(self, svc, project_id: str) -> dict:
        return {"claude": list(svc.runner.config(self.stage)), "prompt": PROMPT_VERSION, "rule": common.build_settings(svc, project_id)}

    def has_output(self, svc, project_id: str) -> bool:
        paths = svc.paths(project_id)
        probe = paths.pacing_pass_a if self.label == "A" else paths.pacing_plan
        return any(probe(p.part_id).exists() for p in common.parts(svc, project_id))

    def output(self, svc, project_id: str) -> dict:
        paths = svc.paths(project_id)
        probe = paths.pacing_pass_a if self.label == "A" else paths.pacing_plan
        return {"plans": {p.part_id: read_optional(probe(p.part_id)) for p in common.parts(svc, project_id)}}

    def run(self, ctx: StageCtx) -> StageOutcome:
        svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
        parts = common.parts(svc, pid)
        cfg = common.build_settings(svc, pid)
        limit = cfg["sentence_gap_seconds"]
        beats = {p.part_id: common.require_json(paths.beats(p.part_id), "story beats")["beats"] for p in parts}
        sent = {p.part_id: sentences_of(paths, p, beats[p.part_id]) for p in parts}
        boundaries = {pid_: s[1] for pid_, s in sent.items()}
        safe_ids = {pid_: {b["gap_id"] for b in bs if b["safe"]} for pid_, bs in boundaries.items()}

        locked: Optional[dict[str, set[str]]] = None
        current: dict[str, dict[str, dict]] = {}
        if self.label == "B":
            pass_a = {p.part_id: common.require_json(paths.pacing_pass_a(p.part_id), "pass-A pacing plan") for p in parts}
            current = {pid_: {g["gap_id"]: g for g in plan.get("grouped_boundaries", [])} for pid_, plan in pass_a.items()}
            locked = {pid_: set(c) for pid_, c in current.items()}

        result = None
        chosen: dict[str, dict[str, dict]] = {pid_: {} for pid_ in boundaries}
        holds: dict[str, dict[str, dict]] = {pid_: {} for pid_ in boundaries}
        rationale = "No supporting sentences were grouped; every sentence keeps the full gap."
        if self.label == "B" and not any(current.values()) and not _has_action_footage(svc, pid, parts):
            chosen = current  # nothing to retune: pass B has no work and costs nothing
            rationale = "Pass A grouped no sentences and the footage shows no attack or chase, so there is nothing to refine."
        else:
            payload: dict[str, Any] = {
                "rule": {"sentence_gap_seconds": limit},
                "parts": [{
                    "part_id": p.part_id, "name": p.name, "duration_seconds": common.transcript(paths, p.part_id)["duration_seconds"],
                    "beats": [{"beat_id": b["beat_id"], "text": b["text"], "story_purpose": b["story_purpose"], "pacing_class": b["pacing_class"], "tension_level": b["tension_level"]} for b in beats[p.part_id]],
                    "sentences": [{
                        "n": n, "text": s["text"],
                        "gap_after": None if s["boundary"] is None or not s["boundary"]["safe"] else {
                            "gap_id": s["boundary"]["gap_id"], "existing_gap_seconds": s["boundary"]["existing_gap_seconds"], "ends_beat": s["boundary"]["ends_beat"], "beat_id": s["boundary"]["beat_id"]},
                    } for n, s in enumerate(sent[p.part_id][0], start=1)],
                } for p in parts],
            }
            if self.label == "B":
                payload["current_grouped"] = {pid_: [{"gap_id": g["gap_id"], "resulting_gap_seconds": g["resulting_gap_seconds"], "reason": g["reason"]} for g in c.values()] for pid_, c in current.items()}
                payload["footage"] = _footage_brief(svc, pid, parts)
            task = (TASK_A if self.label == "A" else TASK_B).format(gap=limit, hold_max=cfg.get("action_hold_max_seconds", scheduler.Config().action_hold_max_seconds))
            prompt = common.make_prompt(self.stage, task, payload, "references/voice-pacing.md", "references/editorial-style.md")
            ctx.check_cancel()
            ctx.progress(0.2, "Asking Claude for the pauses", "claude_call", {"what": f"pacing {self.label}"})
            result = svc.runner.call(stage=self.stage, prompt=prompt, schema=SCHEMA, validate=lambda d: validate_grouped(d, safe_ids, cfg, locked, allow_holds=self.label == "B"), log_dir=paths.ai_calls)
            chosen = {p["part_id"]: {g["gap_id"]: g for g in p["grouped"]} for p in result.data["parts"]}
            holds = {p["part_id"]: {h["gap_id"]: h for h in (p.get("holds") or [])} for p in result.data["parts"]}
            rationale = result.data["rationale"]

        stamp = now_iso()
        prov = common.provenance(svc, self.stage, PROMPT_VERSION, [result] if result else [])
        fp_content: dict[str, Any] = {}
        total_added = 0.0
        for part in parts:
            tr = common.transcript(paths, part.part_id)
            gaps = plan_gaps(boundaries[part.part_id], chosen[part.part_id], limit, holds[part.part_id])
            records = []
            for n, x in enumerate(sorted((g for g in gaps if g["additional"] > EPS), key=lambda g: g["boundary"]["at_seconds"]), start=1):
                b, g = x["boundary"], x["grouped"]
                records.append({
                    "pause_id": f"p{n:03d}", "part_id": part.part_id, "gap_id": b["gap_id"], "anchor_source_seconds": b["at_seconds"], "after_word_id": b["after_word_id"],
                    "existing_gap_seconds": b["existing_gap_seconds"], "additional_pause_seconds": x["additional"], "resulting_gap_seconds": round(b["existing_gap_seconds"] + x["additional"], 2),
                    "pause_type": g["pause_type"] if g else "sentence_gap", "kind": "grouped" if g else "sentence", "role": x["role"], "beat_id": b["beat_id"],
                    "editorial_purpose": g["reason"] if g else f"Sentence rule: {limit} s between sentences.", "boundary_confidence": 1.0, "acoustic_safety": "safe",
                    "confidence": round(float(g["confidence"]), 2) if g else 1.0,
                    "evidence": {"silence_confirmed": True, "measured_by": "ffmpeg silencedetect"}, "status": "proposed" if self.label == "A" else "refined",
                    "review_state": "unreviewed", "locked": False, "revision": 1 if self.label == "A" else 2,
                })
            added = round(sum(r["additional_pause_seconds"] for r in records), 2)
            total_added += added
            unsafe = [{"type": "unsafe_sentence_boundary", "gap_id": b["gap_id"], "detail": "The audio does not show clear silence here, so no pause was inserted."} for b in boundaries[part.part_id] if not b["safe"]]
            grouped_list = [{"gap_id": gid, "resulting_gap_seconds": round(float(g["resulting_gap_seconds"]), 2), "pause_type": g["pause_type"], "reason": g["reason"], "confidence": round(float(g["confidence"]), 2),
                             **({k: g[k] for k in ("role", "min_gap_seconds", "max_gap_seconds") if k in g})} for gid, g in chosen[part.part_id].items()]
            plan = {
                "schema_version": 2, "project_id": pid, "part_id": part.part_id, "order_index": part.index, "created_at": stamp, "updated_at": stamp,
                "status": "completed", "review_state": "unreviewed", "revision": 1 if self.label == "A" else 2, "pass": self.label,
                "rule": {"sentence_gap_seconds": limit}, "sentence_boundaries": len(boundaries[part.part_id]), "grouped_boundaries": grouped_list,
                "holds": [{"gap_id": gid, "role": scheduler.ROLE_ACTION_HOLD, "max_gap_seconds": round(float(h["max_gap_seconds"]), 2), "reason": h["reason"], "confidence": round(float(h["confidence"]), 2), "status": "proposed"}
                          for gid, h in holds[part.part_id].items()],
                "analysis_provenance": prov, "source_duration_seconds": tr["duration_seconds"], "proposed_added_duration_seconds": added,
                "proposed_edited_duration_seconds": round(tr["duration_seconds"] + added, 3), "pauses": records, "validation_notes": unsafe, "rationale": rationale,
            }
            if self.label == "A":
                write_json_atomic(paths.pacing_pass_a(part.part_id), plan)
            write_json_atomic(paths.pacing_plan(part.part_id), plan)
            fp_content[part.part_id] = [[r["gap_id"], r["additional_pause_seconds"]] for r in records] + [["hold", gid, round(float(h["max_gap_seconds"]), 2)] for gid, h in sorted(holds[part.part_id].items())]
        ctx.progress(1.0, "Pauses saved", "stage_saved", {})
        return StageOutcome(output_fp=fingerprint({"pass": self.label, "pauses": fp_content}),
                            summary={"added_seconds": round(total_added, 2), "grouped": sum(len(c) for c in chosen.values()), "cost_usd": result.cost_usd if result else 0.0})


ACTION_PHASES = ("attack", "pursuit", "outcome")


def _has_action_footage(svc, project_id: str, parts) -> bool:
    """True when the analysed footage has at least one usable attack / chase / outcome moment: only then can a gap hold real action."""
    paths = svc.paths(project_id)
    for p in parts:
        fa = read_optional(paths.footage_analysis(p.part_id)) or {"clips": []}
        for c in fa["clips"]:
            if any(m.get("usable") and m.get("phase") in ACTION_PHASES for m in (c.get("analysis") or {}).get("moments", [])):
                return True
    return False


def _footage_brief(svc, project_id: str, parts) -> dict:
    paths = svc.paths(project_id)
    brief = {}
    for p in parts:
        fa = read_optional(paths.footage_analysis(p.part_id)) or {"clips": []}
        brief[p.part_id] = {
            "clip_count": len(fa["clips"]), "total_clip_seconds": fa.get("totals", {}).get("total_seconds", 0), "usable_seconds": fa.get("totals", {}).get("usable_seconds", 0),
            "clips": [{"clip_id": c["clip_id"], "duration_seconds": c["duration_seconds"], "subject": (c.get("analysis") or {}).get("subject", ""), "action": (c.get("analysis") or {}).get("action", ""),
                       "moments": [{"phase": m["phase"], "what_happens": m["what_happens"], "duration_seconds": round(m["end_seconds"] - m["start_seconds"], 1)} for m in (c.get("analysis") or {}).get("moments", []) if m.get("usable")]}
                      for c in fa["clips"]],
        }
    return brief


PassA = _Pacing("A")
PassB = _Pacing("B")
