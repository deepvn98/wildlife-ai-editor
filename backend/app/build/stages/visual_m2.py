"""Stage 8 (picture plan) for milestone-2 projects: the Own chain in the climax, Stock everywhere else and around it.

One pass, in this order (no loops, one Claude call):
 1. The climax range (sentence a..b, confirmed by the user or chosen by the user) becomes a stretch of the voice timeline: from the start of sentence a to the start
    of the sentence after b.
 2. The chain of Own clips comes from the action step in the user's order, with each clip's real length. The chain needs `own_total` seconds; the stretch has
    `available`. The shortfall is shared among the climax-range gaps by the scheduler (holds the pacing step marked first, each up to the action-hold limit) and the
    voice is rendered ONCE with the same code and checks as before. If the limit is not enough, the shortfall is reported for approval; nothing is shortened.
 3. Claude is asked ONCE, on the final timeline, for the Stock shots outside the climax and for Stock inserts inside it. It cannot move or drop an Own clip.
 4. Own clips are laid back to back from the start of the climax, whole and in order; a Stock insert fits only in the slack that is really there (no time is
    reserved for Stock). Stock outside the climax is laid out in the windows of the story beats, trimmed freely.
Nothing is placed with a made-up fit: what no footage covers stays empty with a description of the footage that is needed.
"""
import math
from typing import Any

from app.build import scheduler, voice_check
from app.build.pipeline import StageCtx, StageOutcome
from app.build.sentences import sentence_list  # noqa: F401  (numbering is shared with the story step)
from app.build.stages import common, pacing, voice
from app.build.stages.visual import MATCH_TYPES, MIN_SHOT_SECONDS, beat_windows, integrity_report, moment_at, part_fps, reset_to_base_voice, silent_intervals
from app.build.store import fingerprint, read_optional
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "visual-m2-1"
POLICY = "own_chain_in_climax_stock_elsewhere"
OWN_TARGET_PERCENT = 90.0

_SHOT = {
    "type": "object", "required": ["clip_id", "source_in_seconds", "source_out_seconds", "match_type", "fit", "reason", "confidence"],
    "properties": {"clip_id": {"type": "string"}, "source_in_seconds": {"type": "number"}, "source_out_seconds": {"type": "number"}, "match_type": {"type": "string", "enum": MATCH_TYPES},
                   "fit": {"type": "string", "enum": ["direct", "approximate_needs_review"]}, "reason": {"type": "string"}, "confidence": {"type": "number"},
                   "continuity_with_previous": {"type": "string"}},
}
_MISSING = {"type": "object", "properties": {"subject": {"type": "string"}, "scene_type": {"type": "string"}, "action": {"type": "string"}, "setting": {"type": "string"}}}

SCHEMA = {
    "type": "object", "required": ["parts"],
    "properties": {"parts": {"type": "array", "items": {
        "type": "object", "required": ["part_id", "windows"],
        "properties": {
            "part_id": {"type": "string"},
            "windows": {"type": "array", "items": {
                "type": "object", "required": ["window_id", "shots"],
                "properties": {"window_id": {"type": "string"}, "shots": {"type": "array", "items": _SHOT}, "unfilled_note": {"type": "string"}, "missing": _MISSING},
            }},
            "climax_stock": {"type": "array", "items": {
                "type": "object", "required": ["after_order", "shot"], "properties": {"after_order": {"type": "integer"}, "shot": _SHOT}}},
            "climax_note": {"type": "string"},
            "climax_missing": _MISSING,
        },
    }}},
}

TASK = f"""Plan the picture of each part. Own footage is already decided: the chain `climax.own_chain` is placed by the application from the start of the climax,
whole clips, in the editor's order. You do not place, move, cut or drop Own clips. You plan ONLY Stock.
- `windows`: stretches of narration OUTSIDE the climax. Return one entry per window_id with Stock shots (clip_id from `stock_clips`, source_in/out inside a usable segment,
  at least {MIN_SHOT_SECONDS} s). Shots play back to back from the start of the window and the last one is trimmed to the window end. Stock may be cut freely, and one file
  may give several shots from different parts of it. Never place Own here. Use the narration (`text`, `required_visuals`) to choose; do not choose by a keyword only.
- `climax_stock`: Stock shots to interleave INTO the climax chain, each with `after_order` = the `order` of the Own clip it follows (0 = before the first). Add one only
  when it truly helps (a reaction of the prey, a viewpoint, the place, a transition) and does not break the continuity of the Own action. They must fit in
  `climax.stock_budget_seconds` in total (no time is reserved for them); if nothing fits, return none. Fewer is better than a forced one.
- When no footage fits a window, return no shots for it and describe what is needed in `missing` (subject, scene_type, action, setting): never fill it with a shot that
  shows the wrong subject or action. A close but imperfect shot may be used with fit "approximate_needs_review".
- Never speed up, slow down or stretch footage. Describe only what the frames support."""


def own_input(svc, project_id: str) -> dict:
    return {"claude": list(svc.runner.config("visual_plan")), "prompt": PROMPT_VERSION, "policy": POLICY, "climax": common.climax_basis(svc, project_id)}


def whole_frames(duration: float, fps: float) -> float:
    """The length of a clip on the frame grid, never longer than the clip itself (a fraction of a frame is the only thing that can be lost)."""
    return math.floor(duration * fps + 0.02) / fps


def validate_m2(data: dict, windows: dict[str, set[str]], stock: dict[str, dict[str, dict]], orders: dict[str, set[int]], budgets: dict[str, float]) -> None:
    common.reject_duplicate_parts(data)
    got = {p["part_id"]: p for p in data.get("parts", [])}
    if set(got) != set(windows):
        raise ValueError(f"The answer must contain exactly these parts: {sorted(windows)}.")

    def check_shot(pid: str, s: dict, where: str) -> float:
        clip = stock[pid].get(s["clip_id"])
        if clip is None:
            raise ValueError(f"{where}: clip {s['clip_id']!r} is not a usable Stock clip of this part (Own clips are placed by the application and may not appear here).")
        a, z = float(s["source_in_seconds"]), float(s["source_out_seconds"])
        if not (0 <= a < z <= clip["duration_seconds"] + 0.05):
            raise ValueError(f"{where}: range {a}-{z} must lie inside 0..{clip['duration_seconds']} with in < out.")
        if z - a < MIN_SHOT_SECONDS - 1e-6:
            raise ValueError(f"{where}: shots must last at least {MIN_SHOT_SECONDS} s.")
        segs = (clip.get("analysis") or {}).get("usable_segments", [])
        if not any(a >= g["start_seconds"] - 0.05 and z <= g["end_seconds"] + 0.05 for g in segs):
            raise ValueError(f"{where}: range {a}-{z} is not inside one usable segment ({[(g['start_seconds'], g['end_seconds']) for g in segs]}).")
        if not 0.0 <= float(s["confidence"]) <= 1.0:
            raise ValueError(f"{where}: confidence must be between 0 and 1.")
        return z - a

    for pid, entry in got.items():
        seen: set[str] = set()
        for w in entry["windows"]:
            if w["window_id"] not in windows[pid]:
                raise ValueError(f"Part {pid}: window {w['window_id']!r} does not exist. Valid windows: {sorted(windows[pid])}")
            if w["window_id"] in seen:
                raise ValueError(f"Part {pid}: window {w['window_id']} appears twice.")
            seen.add(w["window_id"])
            for s in w["shots"]:
                check_shot(pid, s, f"Part {pid}, window {w['window_id']}")
        total = 0.0
        for ins in entry.get("climax_stock", []) or []:
            if int(ins["after_order"]) not in orders[pid]:
                raise ValueError(f"Part {pid}: climax_stock.after_order {ins['after_order']} is not 0 or the order of a clip in the Own chain ({sorted(orders[pid])}).")
            total += check_shot(pid, ins["shot"], f"Part {pid}, climax_stock")
        if total > budgets[pid] + 0.05:
            raise ValueError(f"Part {pid}: the climax Stock shots add up to {total:.1f} s but only {budgets[pid]:.1f} s are free in the climax (no time is reserved for Stock). "
                             "Drop the non-essential ones or choose shorter ranges.")


def _pieces(windows: list[dict], z0: float, z1: float) -> list[dict]:
    """The parts of each beat window that lie outside the climax stretch [z0, z1]."""
    out: list[dict] = []
    for w in windows:
        pieces = []
        if w["start"] < z0 - 0.04:
            pieces.append((w["start"], min(w["end"], z0)))
        if w["end"] > z1 + 0.04:
            pieces.append((max(w["start"], z1), w["end"]))
        for k, (a, b) in enumerate(pieces):
            if b - a > 0.04:
                bid = w["beat"]["beat_id"]
                out.append({"window_id": bid if k == 0 else f"{bid}~2", "beat": w["beat"], "start": a, "end": b})
    return out


def run(ctx: StageCtx) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    cfg = common.build_settings(svc, pid)
    status = svc.media.status(pid)
    spans = {p.part_id: common.climax_span(svc, pid, p) for p in parts}  # the sentences the user copied, matched against the CURRENT transcript (raises when they no longer match)
    not_ready = [p.name for p in parts if spans[p.part_id] is None]
    if not_ready:  # a range Claude proposed must be confirmed once; the user's own range is ready as it is
        raise AppError("climax_unconfirmed", "The climax sentence range must be confirmed before the picture plan: " + ", ".join(not_ready), 422, {"parts": not_ready})
    reset_to_base_voice(svc, pid, paths, parts, cfg)

    ctx.progress(0.05, "Sizing the climax to the Own chain", "scheduler", {})
    info: dict[str, dict[str, Any]] = {}
    schedule: dict[str, list[dict]] = {}
    approvals: list[dict] = []
    changed: list[str] = []
    for p in parts:
        ctx.check_cancel()
        tr = common.transcript(paths, p.part_id)
        words = {w["word_id"]: w for w in tr["words"]}
        beats = common.require_json(paths.beats(p.part_id), "story beats")["beats"]
        fa = common.require_json(paths.footage_analysis(p.part_id), "footage analysis")
        aq = common.require_json(paths.action_sequences(p.part_id), "action sequence plan")
        if aq.get("mode") != "milestone2":
            raise AppError("action_plan_outdated", "The action step was made before milestone 2 was switched on. Run it again.", 409)
        plan = common.require_json(paths.pacing_plan(p.part_id), "pacing plan")
        sentences, _ = pacing.sentences_of(paths, p, beats)
        a, b = spans[p.part_id]
        if not (1 <= a <= b <= len(sentences)):
            raise AppError("climax_range_invalid", f"Part {p.name}: the climax range {a}-{b} does not fit the {len(sentences)} sentences of the voice. Choose the range again.", 422)
        fps = part_fps(fa, scheduler.Config().fps)
        scfg = scheduler.Config.from_settings(cfg, fps)
        chain = aq["own_chain"]
        lens = [whole_frames(c["duration_seconds"], fps) for c in chain]
        own_total = round(sum(lens), 4)
        timeline = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")

        def zone_of(tl: dict, sentences=sentences, a=a, b=b, fps=fps) -> tuple[float, float]:  # (bound now: this runs after the loop)
            """The climax as a stretch on the frame grid (start rounded to a frame, end rounded down), so the Own run and the Stock after it can never overlap."""
            z0 = voice.map_to_edited(tl["anchors"], sentences[a - 1]["start_seconds"])
            z1 = voice.map_to_edited(tl["anchors"], sentences[b]["start_seconds"]) if b < len(sentences) else tl["edited_duration_seconds"]
            return scheduler.snap(z0, fps), math.floor(z1 * fps + 1e-6) / fps

        z0, z1 = zone_of(timeline)
        need = max(0.0, own_total + 1.0 / fps - (z1 - z0))  # one frame of margin: the whole chain must fit on the grid
        grouped = {g["gap_id"] for g in plan.get("grouped_boundaries", [])}
        holds = {h["gap_id"] for h in plan.get("holds", []) or []}
        base_add = {x["gap_id"]: x["additional_pause_seconds"] for x in plan["pauses"]}
        slots = []
        for k in range(a, b + 1):  # the gaps after sentences a..b that lie inside (or close) the stretch
            bd = sentences[k - 1].get("boundary")
            if not bd or not bd["safe"] or bd["gap_id"] in grouped:
                continue
            total = bd["existing_gap_seconds"] + base_add.get(bd["gap_id"], 0.0)
            slots.append({"gap_id": bd["gap_id"], "capacity": max(0.0, scfg.action_hold_max_seconds - total), "preferred": bd["gap_id"] in holds, "boundary": bd})
        alloc, shortfall = scheduler.distribute_extension(slots, need)
        decisions = []
        for sl in slots:
            if sl["gap_id"] in alloc:
                d = scheduler.resolve_gap(sl["gap_id"], sl["boundary"]["existing_gap_seconds"], True, scheduler.ROLE_ACTION_HOLD, scfg, max_gap=scfg.action_hold_max_seconds, hold_need=alloc[sl["gap_id"]])
                decisions.append({**d.as_dict(), "needed_extra_seconds": alloc[sl["gap_id"]], "reason": "the Own chain needs more time than the climax has", "preferred": sl["preferred"]})
        if shortfall > scheduler.EPS:
            approvals.append({"part_id": p.part_id, "type": "own_chain_needs_more_time", "requested_extra_seconds": round(need, 3), "available_extra_seconds": round(need - shortfall, 3),
                              "reason": f"The Own chain needs {need:.1f} s more than the climax has; the gaps in the climax can give {need - shortfall:.1f} s within the {scfg.action_hold_max_seconds:g} s limit. "
                                        "The clips that do not fit are left unplaced (never shortened or reordered); approve a larger limit or change the range."})
        if decisions:
            pauses = [dict(x) for x in plan["pauses"]]
            for d in decisions:
                rec = next((x for x in pauses if x["gap_id"] == d["gap_id"]), None)
                if rec is None:
                    nxt = 1 + max([int(x["pause_id"][1:]) for x in pauses if x["pause_id"][1:].isdigit()] or [0])
                    bd = next(s["boundary"] for s in slots if s["gap_id"] == d["gap_id"])
                    rec = {"pause_id": f"p{nxt:03d}", "gap_id": d["gap_id"], "anchor_source_seconds": bd["at_seconds"], "additional_pause_seconds": 0.0}
                    pauses.append(rec)
                rec["additional_pause_seconds"] = d["additional_pause_seconds"]
                rec["role"] = scheduler.ROLE_ACTION_HOLD
            ctx.progress(0.2, f"Part {p.index + 1}: stretching the climax gaps; rendering the final voice once", "voice_render", {"n": p.index + 1, "total": len(parts)})
            voice.render_part(svc, pid, paths, p, pauses, common.alignment(paths, p.part_id), render_status="final_rendered", revision=timeline.get("revision", 1) + 1, stamp=timeline.get("created_at"),
                              note="Final voice: the scheduler grew gaps inside the climax for the Own chain; the narration itself is unchanged.")
            changed.append(p.part_id)
        schedule[p.part_id] = decisions
        info[p.part_id] = {"beats": beats, "words": words, "fa": fa, "aq": aq, "sentences": sentences, "range": (a, b), "scfg": scfg, "fps": fps, "chain": chain, "lens": lens,
                           "own_total": own_total, "zone_of": zone_of, "shortfall": shortfall}

    if changed:
        master = voice.write_master(svc, pid, paths, [common.require_json(paths.voice_timeline(x.part_id), "voice timeline") for x in parts], cfg)
    else:
        master = common.require_json(paths.master_voice_timeline, "master voice timeline")
    offsets = {x["part_id"]: x["global_start_seconds"] for x in master["parts"]}

    # ---- the voice is final: the mandatory check, then the windows
    payload_parts, stock_by_part, window_ids, orders, budgets, wins_by_part, zones = [], {}, {}, {}, {}, {}, {}
    for p in parts:
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        i = info[p.part_id]
        rep = voice_check.check_rendered_voice(tl, common.alignment(paths, p.part_id)["speech_intervals"], i["fps"], i["scfg"].frame_tolerance)
        if rep["verdict"] != "pass":
            raise AppError("voice_check_failed", "The edited voice does not match the source narration: " + "; ".join(f["detail"] for f in rep["findings"][:3]), 422, {"part_id": p.part_id, "findings": rep["findings"]})
        z0, z1 = i["zone_of"](tl)
        zones[p.part_id] = (z0, z1)
        wins = beat_windows(i["beats"], i["words"], tl)
        i["beat_windows"] = wins
        pieces = _pieces(wins, z0, z1)
        wins_by_part[p.part_id] = {x["window_id"]: x for x in pieces}
        window_ids[p.part_id] = set(wins_by_part[p.part_id])
        stock = {c["clip_id"]: c for c in i["fa"]["clips"] if c.get("kind") == "stock" and c["status"] == "analyzed" and (c.get("analysis") or {}).get("usable")}
        stock_by_part[p.part_id] = stock
        orders[p.part_id] = {0} | {c["order"] for c in i["chain"]}
        slack = max(0.0, (z1 - z0) - i["own_total"])
        budgets[p.part_id] = round(slack, 3)
        cl = p.climax
        payload_parts.append({
            "part_id": p.part_id, "name": p.name, "edited_duration_seconds": round(tl["edited_duration_seconds"], 2),
            "climax": {"description": cl.description, "window_seconds": round(z1 - z0, 2), "own_total_seconds": i["own_total"], "stock_budget_seconds": round(slack, 2),
                       "own_chain": [{"order": c["order"], "file_name": c["file_name"], "duration_seconds": c["duration_seconds"], "role": c["role"], "summary": c["summary"]} for c in i["chain"]],
                       "stock_needs": i["aq"].get("stock_needs", []), "narration": " ".join(s["text"] for s in i["sentences"][i["range"][0] - 1:i["range"][1]])[:1500]},
            "windows": [{"window_id": w["window_id"], "beat_id": w["beat"]["beat_id"], "window_seconds": round(w["end"] - w["start"], 2), "silent_intervals": silent_intervals(tl, w["start"], w["end"]),
                         "text": w["beat"]["text"], "pacing_class": w["beat"]["pacing_class"], "required_visuals": w["beat"]["required_visuals"], "search_terms": w["beat"]["search_terms"]}
                        for w in pieces],
            "stock_clips": [{"clip_id": c["clip_id"], "file_name": c["path"].replace("\\", "/").split("/")[-1], "duration_seconds": c["duration_seconds"], "subject": c["analysis"]["subject"],
                             "action": c["analysis"]["action"], "environment": c["analysis"]["environment"], "shot_type": c["analysis"]["shot_type"], "usable_segments": c["analysis"]["usable_segments"],
                             "moments": [{"start_seconds": m["start_seconds"], "end_seconds": m["end_seconds"], "what_happens": m["what_happens"]} for m in c["analysis"]["moments"] if m["usable"]]}
                            for c in stock.values()],
        })

    ctx.check_cancel()
    ctx.progress(0.5, "Asking Claude for the Stock shots", "claude_call", {"what": "visual"})
    prompt = common.make_prompt("visual_plan", TASK, {"policy": POLICY, "parts": payload_parts}, "visual:references/own-stock.md", visual=True)
    result = svc.runner.call(stage="visual_plan", prompt=prompt, schema=SCHEMA, validate=lambda d: validate_m2(d, window_ids, stock_by_part, orders, budgets), log_dir=paths.ai_calls)
    prov = common.provenance(svc, "visual_plan", PROMPT_VERSION, [result])
    stamp = now_iso()
    by_part = {x["part_id"]: x for x in result.data["parts"]}
    raw_n = {"beats": sum(len(x["windows"]) for x in result.data["parts"]), "shots": sum(len(w["shots"]) for x in result.data["parts"] for w in x["windows"]) + sum(len(x.get("climax_stock") or []) for x in result.data["parts"])}
    mapped_n = {"beats": sum(len(x["windows"]) for x in by_part.values()), "shots": sum(len(w["shots"]) for x in by_part.values() for w in x["windows"]) + sum(len(x.get("climax_stock") or []) for x in by_part.values())}

    all_shots: list[dict[str, Any]] = []
    all_unfilled: list[dict[str, Any]] = []
    outcomes: list[dict] = []
    own_usage_all: dict[str, dict] = {}
    fp_content: dict[str, list] = {}
    stock_inserts = {"proposed": 0, "placed": 0}
    for p in parts:
        i, scfg = info[p.part_id], info[p.part_id]["scfg"]
        z0, z1 = zones[p.part_id]
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        clips = {c["clip_id"]: c for c in i["fa"]["clips"]}
        claude = by_part.get(p.part_id, {"windows": [], "climax_stock": []})
        by_win = {w["window_id"]: w for w in claude["windows"]}
        shots: list[dict] = []
        unfilled: list[dict] = []

        def beat_at(t: float) -> dict:
            for w in i["beat_windows"]:
                if w["start"] - 1e-6 <= t < w["end"] - 1e-6:
                    return w["beat"]
            return i["beat_windows"][-1]["beat"]

        def add(kind: str, clip_id: str, a_in: float, a_out: float, start: float, end: float, extra: dict) -> None:
            clip = clips[clip_id]
            mom = moment_at(clip, a_in + 0.02)
            beat = beat_at(start)
            shots.append({
                "shot_id": "", "beat_id": beat["beat_id"], "part_id": p.part_id, "media_id": clip_id, "media_path": clip["path"], "kind": kind,
                "verified_source_in_seconds": round(a_in, 3), "verified_source_out_seconds": round(a_out, 3),
                "edited_part_start_seconds": round(start, 4), "edited_part_end_seconds": round(end, 4),
                "project_start_seconds": round(offsets[p.part_id] + start, 4), "project_end_seconds": round(offsets[p.part_id] + end, 4),
                "evidence_type": "sampled_frames", "moment_id": mom["moment_id"] if mom else None, "moment_description": mom["what_happens"] if mom else "",
                "phase": mom["phase"] if mom else None, "screen_direction": mom["screen_direction"] if mom else None, "energy": mom["energy"] if mom else None,
                "sequence_id": None, "sequence_role": None, "review_state": "unreviewed", **extra})

        # Stock outside the climax
        for wid, w in wins_by_part[p.part_id].items():
            cw = by_win.get(wid, {"shots": [], "unfilled_note": "", "missing": None})
            placed, until = scheduler.layout(cw["shots"], w["start"], w["end"], scfg)
            outcomes.append({"beat_id": wid, "claude": len(cw["shots"]), "placed": len(placed), "room_left": w["end"] - until})
            for s in placed:
                add("stock", s["clip_id"], float(s["source_in_seconds"]), float(s["source_out_seconds"]), s["edited_start"], s["edited_end"],
                    {"match_type": s["match_type"], "fit": s["fit"], "continuity_notes": s["reason"], "confidence": round(float(s["confidence"]), 2), "continuity_with_previous": s.get("continuity_with_previous", "")})
            if w["end"] - until > 0.04:
                beat = w["beat"]
                unfilled.append(_slot(p.part_id, offsets, wid, beat, until, w["end"], "no_suitable_stock_footage" if not cw["shots"] else "footage_shorter_than_window", cw.get("unfilled_note", ""), cw.get("missing")))

        # the climax: Own whole and in order, Stock inserts where they fit
        inserts: dict[int, list[dict]] = {}
        for ins in claude.get("climax_stock") or []:
            inserts.setdefault(int(ins["after_order"]), []).append(ins["shot"])
        t, unplaced = z0, []
        stock_inserts["proposed"] += sum(len(v) for v in inserts.values())

        def put_stock(shot: dict) -> bool:
            nonlocal t
            length = whole_frames(float(shot["source_out_seconds"]) - float(shot["source_in_seconds"]), i["fps"])
            if length < MIN_SHOT_SECONDS - 1e-6 or t + length > z1 + 1e-6:
                return False
            add("stock", shot["clip_id"], float(shot["source_in_seconds"]), float(shot["source_in_seconds"]) + length, t, t + length,
                {"match_type": shot["match_type"], "fit": shot["fit"], "continuity_notes": shot["reason"], "confidence": round(float(shot["confidence"]), 2),
                 "continuity_with_previous": shot.get("continuity_with_previous", ""), "in_climax": True})
            t = round(t + length, 6)
            return True

        for sh in inserts.get(0, []):
            put_stock(sh)
        for c, length in zip(i["chain"], i["lens"]):
            if t + length > z1 + 1e-6:  # no room: the clip (and the ones after it) stay unplaced, whole and in order: nothing is shortened to fit
                unplaced.append(c)
                continue
            add("own", c["clip_id"], 0.0, min(c["duration_seconds"], length), t, t + length,
                {"match_type": "own_chain", "fit": "direct", "own_order": c["order"], "continuity_notes": c["summary"], "confidence": 1.0, "continuity_with_previous": "", "in_climax": True})
            t = round(t + length, 6)
            for sh in inserts.get(c["order"], []):
                put_stock(sh)
        stock_inserts["placed"] += sum(1 for s in shots if s["kind"] == "stock" and s.get("in_climax"))
        if z1 - t > 1.0:
            unfilled.append(_slot(p.part_id, offsets, "climax", beat_at(t), t, z1, "climax_not_filled", claude.get("climax_note", ""), claude.get("climax_missing"), desired=p.climax.description))

        shots.sort(key=lambda s: s["edited_part_start_seconds"])
        for n, s in enumerate(shots, start=1):
            s["shot_id"] = f"{p.part_id}_sh{n:03d}"
        own_used = [s for s in shots if s["kind"] == "own"]
        unused = list(i["aq"].get("unused_own", [])) + [{"order": c["order"], "clip_id": c["clip_id"], "file_name": c["file_name"], "reason": "no_time_in_climax"} for c in unplaced]
        usage = {"own_files": i["aq"]["own_files"], "own_used": len(own_used), "target_percent": OWN_TARGET_PERCENT,
                 "percent": round(100 * len(own_used) / i["aq"]["own_files"], 1) if i["aq"]["own_files"] else 100.0, "unused": sorted(unused, key=lambda x: x["order"]),
                 "stock_inserts_in_climax": dict(stock_inserts), "input_order": i["aq"]["own_input_order"], "plan_order": [[s["own_order"], s["media_path"].replace("\\", "/").split("/")[-1]] for s in own_used]}
        usage["met"] = usage["percent"] >= OWN_TARGET_PERCENT
        own_usage_all[p.part_id] = usage
        write_json_atomic(paths.visual_plan(p.part_id), {
            "schema_version": 2, "mode": "milestone2", "project_id": pid, "part_id": p.part_id, "order_index": p.index, "created_at": stamp, "updated_at": stamp, "status": "completed",
            "review_state": "unreviewed", "revision": 1, "analysis_provenance": prov, "policy": POLICY, "edited_duration_seconds": tl["edited_duration_seconds"],
            "global_start_seconds": offsets[p.part_id], "fps": i["fps"], "climax_zone": {"start": round(z0, 4), "end": round(z1, 4), "sentences": list(i["range"])},
            "own_usage": usage, "shots": shots, "unfilled_slots": unfilled,
            "integrity": integrity_report({"beats": len(by_win), "shots": sum(len(w["shots"]) for w in by_win.values())}, {"beats": len(by_win), "shots": sum(len(w["shots"]) for w in by_win.values())},
                                          [o for o in outcomes if o["beat_id"] in wins_by_part[p.part_id]], scfg.min_shot_seconds),
        })
        write_json_atomic(paths.gap_schedule(p.part_id), {
            "schema_version": 1, "project_id": pid, "part_id": p.part_id, "created_at": stamp, "updated_at": stamp, "decided_by": "scheduler",
            "config": {"sentence_gap_seconds": scfg.sentence_gap_seconds, "action_hold_max_seconds": scfg.action_hold_max_seconds, "fps": scfg.fps, "frame_tolerance_frames": scfg.frame_tolerance},
            "decisions": schedule[p.part_id], "voice_revision": tl.get("revision", 1), "voice_render_status": tl.get("render_status"), "climax_range": list(i["range"])})
        all_shots += shots
        all_unfilled += unfilled
        fp_content[p.part_id] = [[s["media_id"], s["verified_source_in_seconds"], s["verified_source_out_seconds"], s["edited_part_start_seconds"]] for s in shots]

    rep = integrity_report(raw_n, mapped_n, outcomes, min(info[x]["scfg"].min_shot_seconds for x in info))
    if rep["lost"]:
        raise AppError("visual_plan_integrity", "The picture plan lost shots while it was being built: " + "; ".join(x["detail"] for x in rep["lost"][:3]), 500, {"integrity": rep})

    pauses = []
    for p in parts:
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        for ins in tl["insertions"]:
            pauses.append({"part_id": p.part_id, "pause_id": ins["pause_id"], "project_start_seconds": round(offsets[p.part_id] + ins["edited_start_seconds"], 3),
                           "project_end_seconds": round(offsets[p.part_id] + ins["edited_end_seconds"], 3)})
    total = master["total_duration_seconds"]
    filled = sum(s["project_end_seconds"] - s["project_start_seconds"] for s in all_shots)
    write_json_atomic(paths.master_editing_plan, {
        "schema_version": 2, "mode": "milestone2", "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "completed", "review_state": "unreviewed", "revision": 1,
        "analysis_provenance": prov, "policy": POLICY, "parts": master["parts"], "total_duration_seconds": total, "shots": all_shots, "unfilled_slots": all_unfilled,
        "pauses": pauses, "approval_requests": approvals, "own_usage": own_usage_all, "sound": {"music_cues": [], "sfx_cues": [], "note": "Music and SFX are not planned in this version."},
        "timestamps_decided_by": "scheduler", "fps": {x: info[x]["fps"] for x in info},
        "totals": {"shots": len(all_shots), "filled_seconds": round(filled, 2), "unfilled_seconds": round(sum(u["duration_seconds"] for u in all_unfilled), 2),
                   "coverage_percent": round(100 * filled / total, 1) if total else 0.0, "stock_shots": sum(1 for s in all_shots if s["kind"] == "stock"),
                   "own_shots": sum(1 for s in all_shots if s["kind"] == "own")},
    })
    write_json_atomic(paths.missing_footage, {"schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "completed", "slots": all_unfilled})
    ctx.progress(1.0, "Picture plan saved", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint({"shots": fp_content, "gaps": {k: [[d["gap_id"], d["final_gap_seconds"]] for d in v] for k, v in schedule.items()},
                                               "unfilled": [[u["part_id"], u["edited_part_start_seconds"], u["edited_part_end_seconds"]] for u in all_unfilled]}),
                        summary={"shots": len(all_shots), "own_shots": sum(1 for s in all_shots if s["kind"] == "own"), "stock_shots": sum(1 for s in all_shots if s["kind"] == "stock"),
                                 "unfilled_slots": len(all_unfilled), "stretched_gaps": sum(len(v) for v in schedule.values()), "approval_requests": len(approvals), "cost_usd": result.cost_usd})


def _slot(part_id: str, offsets: dict, window_id: str, beat: dict, a: float, b: float, reason: str, note: str, missing: dict | None, desired: str = "") -> dict:
    spec = {k: (missing or {}).get(k, "") for k in ("subject", "scene_type", "action", "setting")}
    spec["needed_seconds"] = round(b - a, 2)
    return {
        "type": "unfilled_visual_slot", "beat_id": beat["beat_id"], "window_id": window_id, "part_id": part_id, "edited_part_start_seconds": round(a, 3), "edited_part_end_seconds": round(b, 3),
        "project_start_seconds": round(offsets[part_id] + a, 3), "project_end_seconds": round(offsets[part_id] + b, 3), "duration_seconds": round(b - a, 3), "reason": reason,
        "desired_visual": desired or beat.get("required_visuals", ""), "search_terms": beat.get("search_terms", []), "note": note, "missing_phases": [], "missing_spec": spec,
    }
