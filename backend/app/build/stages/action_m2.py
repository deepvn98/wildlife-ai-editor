"""Stage 7 (action sequence) for milestone-2 projects: the Own clips as one chain, in the order the user prepared them.

The user cut, chose and ORDERED the Own clips before giving them to the application. This step keeps that order exactly. Claude only reads each clip: what it
contributes to the action, whether it can be used, where supporting Stock footage could help, and where a longer pause of the voice would suit the action. It
cannot reorder: the chain is built here, from the order of the input (`media.own_order`), and any order in Claude's answer is ignored. If Claude thinks the
order has a problem it says so in `order_suggestion`, which goes to the review for the user to decide.

Output (`action_sequences.json`, `mode: "milestone2"`): `own_chain` (the clips that will be used, in source order, with their real durations), `unused_own`
(each with the reason), `stock_needs`, `hold_suggestions`, `order_suggestion`. The legacy fields (`sequences`, `moment_index`) are present and empty so older
readers keep working.
"""
from typing import Any

from app.build.pipeline import StageCtx, StageOutcome
from app.build.sentences import sentence_list
from app.build.stages import common, pacing, voice
from app.build.store import fingerprint
from app.core.errors import AppError
from app.media import sources as src
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "action-m2-5"

SCHEMA = {
    "type": "object", "required": ["parts"],
    "properties": {"parts": {"type": "array", "items": {
        "type": "object", "required": ["part_id", "clips"],
        "properties": {
            "part_id": {"type": "string"},
            "clips": {"type": "array", "items": {
                "type": "object", "required": ["clip_id", "role", "summary", "include", "unused_reason", "anchor_sentence"],
                "properties": {"clip_id": {"type": "string"}, "role": {"type": "string"}, "summary": {"type": "string"}, "include": {"type": "boolean"}, "unused_reason": {"type": "string"},
                               "anchor_sentence": {"type": "integer"}, "anchor_reason": {"type": "string"}},
            }},
            "stock_needs": {"type": "array", "items": {
                "type": "object", "required": ["after_order", "description"], "properties": {"after_order": {"type": "integer"}, "description": {"type": "string"}}}},
            "hold_suggestions": {"type": "array", "items": {
                "type": "object", "required": ["after_order", "reason"], "properties": {"after_order": {"type": "integer"}, "reason": {"type": "string"}}}},
            "order_suggestion": {"type": "string"},
            "order_conflict": {"type": "string"},
            "note": {"type": "string"},
        },
    }}},
}

TASK = """The Own clips of each part are listed in `own_clips` in the order the editor prepared them (`order` 1, 2, 3 ...). That order is final.
- Read each clip and return one entry per clip_id (every clip, once): `role` = what the clip contributes to the action in plain words (do not force a fixed list of
  phases), `summary` = one sentence of what it shows, `include` = true for EVERY clip. All Own clips are used (100%, whole, in the editor's order, none left out or repeated): you may not drop a clip because it
  seems unrelated, repeats a picture or is hard to place. A clip that cannot be matched stays included with your best anchor, and the problem goes in `order_conflict`. Leave
  `unused_reason` empty.
- DO NOT REORDER. You cannot change the order of the clips: whatever order you list them in is ignored. If you believe the order has a problem, describe it in
  `order_suggestion` (the user decides); otherwise leave it empty.
- `stock_needs`: places in the chain where supporting Stock footage would help the story (a reaction, a place, a transition, a viewpoint): `after_order` = the `order`
  of the Own clip after which it belongs (0 = before the first clip), and what the Stock shot should show. `stock_summary` tells you what Stock exists. Propose only
  what the story needs.
- `hold_suggestions`: places between two Own clips where a longer pause of the voice would suit the action (a held breath, a moment the picture should carry alone):
  `after_order` and the reason. These are suggestions for the scheduler, which decides the real pauses.
- `anchor_sentence` (every included clip): the number `n` of the narration sentence, from `climax.sentences`, at whose narration this clip should START to show. Judge it from
  what the clip really shows (its `moments`, `start_state`, `end_state`) against what each sentence tells: a clip of stalking goes where the narration stalks, the chase where it
  chases, the kill where the narration reaches the kill, feeding where it feeds. Never place the picture of a result before the sentences that lead to it. A clip may run on over
  several sentences (its `duration_seconds` against the length of the sentences in `speech_seconds`), and several clips may share one anchor sentence. Because the order of the
  clips is final, the anchors must never decrease from one clip to the next.
  Fit the clips to the time the narration really gives: every sentence in `climax.sentences` has `slot_seconds` (from its start to the start of the next sentence on the voice) and
  `gap_after_can_grow` / `max_extra_gap_seconds` (the silence after it can be made longer by the scheduler only where this is true, never beyond that). Clips anchored from sentence n up to
  just before the sentence of the next anchor play one after another from the start of n: their total `duration_seconds` should not exceed those sentences' slots plus the room their growable
  gaps offer. Do not pile many clips on one sentence; spread them over the sentences they illustrate. When the narration has no room for them all, report it in `order_conflict`.
  Every clip needs an anchor from the climax range. If the narration has no room or no matching sentence for a clip, give the nearest sentence that does not contradict the picture
  and report the collision in `order_conflict` (never leave the clip out).
- `order_conflict`: when keeping the editor's order makes it impossible to match the narration (for example the kill is filmed before the chase but the narration tells the chase first),
  say exactly which clips and sentences collide (kind: order, timing or evidence) and give the best anchors you can; otherwise leave it empty. The order is still kept and no clip is dropped: this only reports the problem.
- Use `climax` (the description and the narration sentences of the climax range, when there is one) to understand what the chain is meant to show. Between two consecutive sentences
  the voice is silent for about `climax.gap_after_seconds` (the project rule), so a sentence plus its gap lasts `speech_seconds` + that gap.
- Describe only what the frames support."""


def own_input(svc, project_id: str) -> dict:
    return {"claude": list(svc.runner.config("action_sequence")), "prompt": PROMPT_VERSION, "climax": common.climax_basis(svc, project_id)}


def sentence_slots(svc, pid: str, paths, part, rng: list[int] | None, cfg: dict) -> dict[int, dict]:
    """What the narration gives each climax sentence on the base voice: its slot (to the start of the next sentence) and whether, and by how much, the gap after it may grow."""
    if not rng:
        return {}
    a, b = rng
    beats = common.require_json(paths.beats(part.part_id), "story beats")["beats"]
    sents, _ = pacing.sentences_of(paths, part, beats)
    tl = common.require_json(paths.voice_timeline(part.part_id), "voice timeline")
    plan = common.require_json(paths.pacing_plan(part.part_id), "pacing plan")
    grouped = {g["gap_id"] for g in plan.get("grouped_boundaries", [])}
    base = {x["gap_id"]: x["additional_pause_seconds"] for x in plan["pauses"]}
    cap = float(cfg.get("action_hold_max_seconds", 30.0))

    def start(n: int) -> float:
        return voice.map_to_edited(tl["anchors"], sents[n - 1]["start_seconds"]) if n <= len(sents) else tl["edited_duration_seconds"]

    out: dict[int, dict] = {}
    for n in range(a, b + 1):
        bd = sents[n - 1].get("boundary") if n <= len(sents) else None
        grow = bool(bd and bd["safe"] and bd["gap_id"] not in grouped)
        out[n] = {"slot_seconds": round(start(n + 1) - start(n), 1), "gap_after_can_grow": grow,
                  "max_extra_gap_seconds": round(max(0.0, cap - (bd["existing_gap_seconds"] + base.get(bd["gap_id"], 0.0))), 1) if grow else 0.0}
    return out


def validate(data: dict, expected: dict[str, set[str]], orders: dict[str, dict[str, int]] | None = None, ranges: dict[str, tuple[int, int] | None] | None = None) -> None:
    common.reject_duplicate_parts(data)
    got = {p["part_id"]: p for p in data.get("parts", [])}
    if set(got) != set(expected):
        raise ValueError(f"The answer must contain exactly these parts: {sorted(expected)}.")
    for pid, entry in got.items():
        ids = [c["clip_id"] for c in entry["clips"]]
        if sorted(ids) != sorted(expected[pid]):
            raise ValueError(f"Part {pid}: return exactly these clip_ids once each: {sorted(expected[pid])}. You returned: {sorted(ids)}.")
        for c in entry["clips"]:
            if not c["include"]:
                raise ValueError(f"Part {pid}: clip {c['clip_id']} is left out. All Own clips are used (100%, whole, in order): set include true, give the best anchor_sentence and "
                                 f"describe the collision in order_conflict instead.")
        rng = (ranges or {}).get(pid)
        if rng and orders:
            a, b = rng
            prev_anchor, prev_clip = None, None
            for c in sorted((c for c in entry["clips"] if c["include"]), key=lambda c: orders[pid][c["clip_id"]]):
                n_ = int(c.get("anchor_sentence", 0))
                if not a <= n_ <= b:
                    raise ValueError(f"Part {pid}: clip {c['clip_id']} (order {orders[pid][c['clip_id']]}) has anchor_sentence {n_}; it must be a sentence number from "
                                     f"{a} to {b} (climax.sentences). A clip that matches no sentence still gets the nearest one; report the clash in order_conflict.")
                if prev_anchor is not None and n_ < prev_anchor:
                    raise ValueError(f"Part {pid}: clip {c['clip_id']} (order {orders[pid][c['clip_id']]}) is anchored at sentence {n_} but the clip before it (order {orders[pid][prev_clip]}) is anchored "
                                     f"at {prev_anchor}. The order of the clips is final, so anchors never decrease. Fix the anchors; describe a real clash in order_conflict.")
                prev_anchor, prev_clip = n_, c["clip_id"]
        n = len(ids)
        for key in ("stock_needs", "hold_suggestions"):
            for x in entry.get(key, []):
                if not 0 <= int(x["after_order"]) <= n:
                    raise ValueError(f"Part {pid}: {key}.after_order must be between 0 and {n}.")


def run(ctx: StageCtx) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    unconfirmed = []
    per_part: dict[str, dict[str, Any]] = {}
    payload_parts = []
    expected: dict[str, set[str]] = {}
    orders_: dict[str, dict[str, int]] = {}
    ranges_: dict[str, tuple[int, int] | None] = {}
    cfg = common.build_settings(svc, pid)
    for p in parts:
        seg = svc.media.segment(pid, p.part_id)
        order = src.own_order(seg)
        if not order["confirmed"]:
            unconfirmed.append(p.name)
            continue
        if seg.climax.no_climax and order["files"]:
            raise AppError("no_climax_has_own", f"Part {p.name} is marked as having no climax but has Own footage. Give it a climax guide, or remove its Own footage.", 422, {"parts": [p.name]})
        by_key = {f["file_key"]: f["order"] for f in order["files"]}
        fa = common.require_json(paths.footage_analysis(p.part_id), "footage analysis")
        own = [c for c in fa["clips"] if c.get("kind") == "own"]
        for c in own:
            c["order"] = by_key.get(c.get("file_key"), 10 ** 6)
        own.sort(key=lambda c: c["order"])
        usable = [c for c in own if c["status"] == "analyzed" and (c.get("analysis") or {}).get("usable")]
        stock = [c for c in fa["clips"] if c.get("kind") == "stock" and c["status"] == "analyzed" and (c.get("analysis") or {}).get("usable")]
        sentences = sentence_list(paths, p.part_id) or []
        cl = seg.climax
        span = common.climax_span(svc, pid, p)
        rng = list(span) if span else None
        ranges_[p.part_id] = span
        slots = sentence_slots(svc, pid, paths, p, rng, cfg)
        orders_[p.part_id] = {c["clip_id"]: c["order"] for c in usable}
        per_part[p.part_id] = {"own": own, "usable": usable}
        if usable:
            expected[p.part_id] = {c["clip_id"] for c in usable}
            payload_parts.append({
                "part_id": p.part_id, "name": p.name,
                "climax": {"description": cl.description, "range": rng, "range_confirmed": src.climax_ready(seg),
                           "gap_after_seconds": cfg["sentence_gap_seconds"],
                           "sentences": [{"n": s["n"], "text": s["text"], "speech_seconds": round(s["end_seconds"] - s["start_seconds"], 1), **slots.get(s["n"], {})} for s in sentences if rng and rng[0] <= s["n"] <= rng[1]]},
                "own_clips": [{"order": c["order"], "clip_id": c["clip_id"], "file_name": c["path"].replace("\\", "/").split("/")[-1], "duration_seconds": c["duration_seconds"],
                               "subject": c["analysis"]["subject"], "action": c["analysis"]["action"], "environment": c["analysis"]["environment"], "shot_type": c["analysis"]["shot_type"],
                               "start_state": c["analysis"].get("start_state", ""), "end_state": c["analysis"].get("end_state", ""),
                               "moments": [{"phase": m["phase"], "what_happens": m["what_happens"], "usable": m["usable"]} for m in c["analysis"]["moments"]]} for c in usable],
                "stock_summary": {"files": len(stock), "subjects": sorted({c["analysis"]["subject"] for c in stock if c["analysis"].get("subject")})[:40]},
            })
    if unconfirmed:
        raise AppError("own_order_unconfirmed", "The order of the Own clips is not clear from the file names. Check the order shown for each part and confirm it: " + ", ".join(unconfirmed), 422,
                       {"parts": unconfirmed})

    results = []
    n_cached = 0
    chosen: dict[str, dict] = {}
    for i, pp in enumerate(payload_parts):  # one Claude call per part: a short answer each, and one slow part cannot sink the others
        ctx.check_cancel()
        ctx.progress(0.1 + 0.8 * i / len(payload_parts), f"Asking Claude to read the Own clips of {pp['name']} (their order is kept)", "claude_call", {"what": "own chain", "part": pp["part_id"]})
        prompt = common.make_prompt("action_sequence", TASK, {"parts": [pp]}, "visual:references/own-stock.md", visual=True)
        one = {pp["part_id"]: expected[pp["part_id"]]}
        res, cached = common.call_cached(svc, paths, "action_sequence", pp["part_id"], prompt, SCHEMA, lambda d, one=one: validate(d, one, orders_, ranges_), 900.0)
        results.append(res)
        n_cached += cached
        chosen[pp["part_id"]] = next(x for x in res.data["parts"] if x["part_id"] == pp["part_id"])

    stamp = now_iso()
    prov = common.provenance(svc, "action_sequence", PROMPT_VERSION, results)
    fp: dict[str, Any] = {}
    chain_total = 0
    for p in parts:
        info = per_part[p.part_id]
        entry = chosen.get(p.part_id, {"clips": [], "stock_needs": [], "hold_suggestions": [], "order_suggestion": "", "note": ""})
        read = {c["clip_id"]: c for c in entry["clips"]}
        chain, unused = [], []
        for c in info["own"]:  # always in source order; Claude's own ordering is never looked at
            name = c["path"].replace("\\", "/").split("/")[-1]
            r = read.get(c["clip_id"])
            if r is None:  # unreadable, or no usable moment: the reason comes from the data, not from Claude
                unused.append({"order": c["order"], "clip_id": c["clip_id"], "file_name": name, "reason": "unreadable_or_unusable_footage"})
            elif not r["include"]:
                unused.append({"order": c["order"], "clip_id": c["clip_id"], "file_name": name, "reason": r["unused_reason"].strip()})
            else:
                chain.append({"order": c["order"], "clip_id": c["clip_id"], "file_name": name, "path": c["path"], "file_key": c.get("file_key"), "duration_seconds": round(float(c["duration_seconds"]), 3),
                              "role": r["role"], "summary": r["summary"], "anchor_sentence": int(r.get("anchor_sentence") or 0), "anchor_reason": r.get("anchor_reason", "")})
        assert [x["order"] for x in chain] == sorted(x["order"] for x in chain)
        total = round(sum(x["duration_seconds"] for x in chain), 3)
        chain_total += len(chain)
        write_json_atomic(paths.action_sequences(p.part_id), {
            "schema_version": 2, "mode": "milestone2", "project_id": pid, "part_id": p.part_id, "order_index": p.index, "created_at": stamp, "updated_at": stamp, "status": "completed",
            "review_state": "unreviewed", "revision": 1, "analysis_provenance": prov, "skill": "wildlife-visual-sequence-planner", "overall_note": entry.get("note", ""),
            "own_input_order": [[c["order"], c["path"].replace("\\", "/").split("/")[-1]] for c in info["own"]],
            "own_chain": chain, "unused_own": unused, "own_files": len(info["own"]), "own_chain_seconds": total,
            "stock_needs": entry.get("stock_needs", []), "hold_suggestions": entry.get("hold_suggestions", []), "order_suggestion": entry.get("order_suggestion", ""),
            "order_conflict": entry.get("order_conflict", ""), "climax_range": list(ranges_[p.part_id]) if ranges_.get(p.part_id) else None,
            "sequences": [], "moment_index": {}, "unassigned_moment_ids": [], "usable_moments": 0,
        })
        fp[p.part_id] = [[x["order"], x["clip_id"], x["anchor_sentence"]] for x in chain] + [["unused", x["clip_id"]] for x in unused]
    common.clear_part_cache(paths, "action_sequence")
    ctx.progress(1.0, "Own chain saved", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint(fp), summary={"own_in_chain": chain_total, "claude_calls": len(results) - n_cached, "cached_parts": n_cached, "cost_usd": round(sum(r.cost_usd for r in results), 4)})
