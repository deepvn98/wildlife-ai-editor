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
from app.build.stages import common
from app.build.store import fingerprint
from app.core.errors import AppError
from app.media import sources as src
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "action-m2-1"

SCHEMA = {
    "type": "object", "required": ["parts"],
    "properties": {"parts": {"type": "array", "items": {
        "type": "object", "required": ["part_id", "clips"],
        "properties": {
            "part_id": {"type": "string"},
            "clips": {"type": "array", "items": {
                "type": "object", "required": ["clip_id", "role", "summary", "include", "unused_reason"],
                "properties": {"clip_id": {"type": "string"}, "role": {"type": "string"}, "summary": {"type": "string"}, "include": {"type": "boolean"}, "unused_reason": {"type": "string"}},
            }},
            "stock_needs": {"type": "array", "items": {
                "type": "object", "required": ["after_order", "description"], "properties": {"after_order": {"type": "integer"}, "description": {"type": "string"}}}},
            "hold_suggestions": {"type": "array", "items": {
                "type": "object", "required": ["after_order", "reason"], "properties": {"after_order": {"type": "integer"}, "reason": {"type": "string"}}}},
            "order_suggestion": {"type": "string"},
            "note": {"type": "string"},
        },
    }}},
}

TASK = """The Own clips of each part are listed in `own_clips` in the order the editor prepared them (`order` 1, 2, 3 ...). That order is final.
- Read each clip and return one entry per clip_id (every clip, once): `role` = what the clip contributes to the action in plain words (do not force a fixed list of
  phases), `summary` = one sentence of what it shows, `include` = true to use it, false to leave it out. Every clip you leave out needs an honest `unused_reason`
  (it shows something unrelated to the described climax, it repeats the picture of the previous clip, the footage is unusable ...). Aim to use at least 90% of the
  clips, but never include a clip only to reach a number.
- DO NOT REORDER. You cannot change the order of the clips: whatever order you list them in is ignored. If you believe the order has a problem, describe it in
  `order_suggestion` (the user decides); otherwise leave it empty.
- `stock_needs`: places in the chain where supporting Stock footage would help the story (a reaction, a place, a transition, a viewpoint): `after_order` = the `order`
  of the Own clip after which it belongs (0 = before the first clip), and what the Stock shot should show. `stock_summary` tells you what Stock exists. Propose only
  what the story needs.
- `hold_suggestions`: places between two Own clips where a longer pause of the voice would suit the action (a held breath, a moment the picture should carry alone):
  `after_order` and the reason. These are suggestions for the scheduler, which decides the real pauses.
- Use `climax` (the description and the narration sentences of the climax range, when there is one) to understand what the chain is meant to show.
- Describe only what the frames support."""


def own_input(svc, project_id: str) -> dict:
    return {"claude": list(svc.runner.config("action_sequence")), "prompt": PROMPT_VERSION, "climax": common.climax_basis(svc, project_id)}


def validate(data: dict, expected: dict[str, set[str]]) -> None:
    common.reject_duplicate_parts(data)
    got = {p["part_id"]: p for p in data.get("parts", [])}
    if set(got) != set(expected):
        raise ValueError(f"The answer must contain exactly these parts: {sorted(expected)}.")
    for pid, entry in got.items():
        ids = [c["clip_id"] for c in entry["clips"]]
        if sorted(ids) != sorted(expected[pid]):
            raise ValueError(f"Part {pid}: return exactly these clip_ids once each: {sorted(expected[pid])}. You returned: {sorted(ids)}.")
        for c in entry["clips"]:
            if not c["include"] and not str(c.get("unused_reason", "")).strip():
                raise ValueError(f"Part {pid}: clip {c['clip_id']} is left out without a reason. Give an honest unused_reason.")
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
    for p in parts:
        seg = svc.media.segment(pid, p.part_id)
        order = src.own_order(seg)
        if not order["confirmed"]:
            unconfirmed.append(p.name)
            continue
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
        per_part[p.part_id] = {"own": own, "usable": usable}
        if usable:
            expected[p.part_id] = {c["clip_id"] for c in usable}
            payload_parts.append({
                "part_id": p.part_id, "name": p.name,
                "climax": {"description": cl.description, "range": rng, "range_confirmed": src.climax_ready(seg),
                           "sentences": [{"n": s["n"], "text": s["text"]} for s in sentences if rng and rng[0] <= s["n"] <= rng[1]]},
                "own_clips": [{"order": c["order"], "clip_id": c["clip_id"], "file_name": c["path"].replace("\\", "/").split("/")[-1], "duration_seconds": c["duration_seconds"],
                               "subject": c["analysis"]["subject"], "action": c["analysis"]["action"], "environment": c["analysis"]["environment"], "shot_type": c["analysis"]["shot_type"],
                               "start_state": c["analysis"].get("start_state", ""), "end_state": c["analysis"].get("end_state", ""),
                               "moments": [{"phase": m["phase"], "what_happens": m["what_happens"], "usable": m["usable"]} for m in c["analysis"]["moments"]]} for c in usable],
                "stock_summary": {"files": len(stock), "subjects": sorted({c["analysis"]["subject"] for c in stock if c["analysis"].get("subject")})[:40]},
            })
    if unconfirmed:
        raise AppError("own_order_unconfirmed", "The order of the Own clips is not clear from the file names. Check the order shown for each part and confirm it: " + ", ".join(unconfirmed), 422,
                       {"parts": unconfirmed})

    result = None
    chosen: dict[str, dict] = {}
    if payload_parts:
        ctx.check_cancel()
        ctx.progress(0.2, "Asking Claude to read the Own clips (their order is kept)", "claude_call", {"what": "own chain"})
        prompt = common.make_prompt("action_sequence", TASK, {"parts": payload_parts}, "visual:references/own-stock.md", visual=True)
        result = svc.runner.call(stage="action_sequence", prompt=prompt, schema=SCHEMA, validate=lambda d: validate(d, expected), log_dir=paths.ai_calls)
        chosen = {x["part_id"]: x for x in result.data["parts"]}

    stamp = now_iso()
    prov = common.provenance(svc, "action_sequence", PROMPT_VERSION, [result] if result else [])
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
                              "role": r["role"], "summary": r["summary"]})
        assert [x["order"] for x in chain] == sorted(x["order"] for x in chain)
        total = round(sum(x["duration_seconds"] for x in chain), 3)
        chain_total += len(chain)
        write_json_atomic(paths.action_sequences(p.part_id), {
            "schema_version": 2, "mode": "milestone2", "project_id": pid, "part_id": p.part_id, "order_index": p.index, "created_at": stamp, "updated_at": stamp, "status": "completed",
            "review_state": "unreviewed", "revision": 1, "analysis_provenance": prov, "skill": "wildlife-visual-sequence-planner", "overall_note": entry.get("note", ""),
            "own_input_order": [[c["order"], c["path"].replace("\\", "/").split("/")[-1]] for c in info["own"]],
            "own_chain": chain, "unused_own": unused, "own_files": len(info["own"]), "own_chain_seconds": total,
            "stock_needs": entry.get("stock_needs", []), "hold_suggestions": entry.get("hold_suggestions", []), "order_suggestion": entry.get("order_suggestion", ""),
            "sequences": [], "moment_index": {}, "unassigned_moment_ids": [], "usable_moments": 0,
        })
        fp[p.part_id] = [[x["order"], x["clip_id"]] for x in chain] + [["unused", x["clip_id"]] for x in unused]
    ctx.progress(1.0, "Own chain saved", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint(fp), summary={"own_in_chain": chain_total, "cost_usd": result.cost_usd if result else 0.0})
