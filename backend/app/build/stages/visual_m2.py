"""Stage 8 (picture plan) for milestone-2 projects: the Own chain at the narration it illustrates, Stock everywhere else.

One pass, in this order (no loops, one Claude call per part):
 1. The climax range (sentence a..b, the sentences the user named) becomes a stretch of the voice timeline: from the start of sentence a to the start of the sentence after b.
 2. The Own chain comes from the action step in the editor's order, each clip with its real length and the sentence (`anchor_sentence`) whose narration it starts to show.
    A clip starts at its sentence, or right after the clip before it when that one still runs. Where a clip would start after its sentence, the gaps of the voice before that
    sentence grow (the scheduler, the latest gap first, each up to the action-hold limit) and the voice is rendered ONCE with the same code and checks as before. What cannot
    be grown stays late and is reported as a conflict; nothing is shortened, reordered or moved before its sentence.
 3. What lies between the Own clips (and before the first / after the last inside the climax) is free: it becomes a window like the story windows outside the climax.
 4. Claude is asked ONCE, on the final timeline, for Stock in every window (outside and inside the climax), with the narration, the user's description and the Stock metadata.
    It cannot move or drop an Own clip. Where no Stock fits, the window stays empty with a description of the footage that is needed.
Nothing is placed with a made-up fit. The plan also lists every footage file: used (where, which sentences), not used (by whom and why).
"""
import math
from typing import Any

from app.build import own_anchor, scheduler, voice_check
from app.build.pipeline import StageCtx, StageOutcome
from app.build.sentences import sentence_list  # noqa: F401  (numbering is shared with the story step)
from app.build.stages import common, pacing, voice
from app.build.stages.visual import MATCH_TYPES, MIN_SHOT_SECONDS, beat_windows, integrity_report, moment_at, part_fps, reset_to_base_voice, silent_intervals
from app.build.store import fingerprint, read_optional
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "visual-m2-4"
POLICY = "own_chain_at_its_narration_stock_in_the_gaps"
OWN_TARGET_PERCENT = 100.0  # Own policy: every Own clip is used, whole, in order; anything else is a reported conflict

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
            "story_conflicts": {"type": "array", "items": {"type": "string"}},
        },
    }}},
}

TASK = f"""Plan the Stock picture of each part. Own footage is already decided and placed by the application, whole clips, in the editor's order, each at the narration it
illustrates (`climax.own_chain`, with its `placed_start_seconds`). You do not place, move, cut or drop Own clips. You plan ONLY Stock, in the `windows`.
- Each window is a stretch of narration with no Own clip: the story beats OUTSIDE the climax, and (`inside_climax` true) the free stretches INSIDE the climax between or around the
  Own clips. Return one entry per window_id with Stock shots (clip_id from `stock_clips`, source_in/out inside a usable segment, at least {MIN_SHOT_SECONDS} s). Shots play back to back
  from the start of the window and the last one is trimmed to the window end. Stock may be cut freely, and one file may give several shots from different parts of it. Never place Own here.
- Each window lists the narration sentences it covers (`sentences`: number, start and end in seconds on the final voice, text). Align by meaning: a picture arrives when the voice
  reveals its information, never before (no result before its cause, no detail before the sentence that tells it); it may prepare or hint. Judge each shot against the sentence playing
  under it at its start.
- Choose by what the narration says at that moment (`sentences`, `required_visuals`) AND by what the user described (`story_description`): the user's description names details of the
  story, in order, that the picture should show (for example wind moving through the grass while the lionesses are beside their cubs). Read the metadata of every Stock clip
  (subject, action, environment, moments) and use the clip that shows such a detail where its moment in the story is. `suggested_needs` are the needs the Own step found for a window.
  Do not choose by a keyword in the narration alone, and do not skip a described detail because the narration does not name it.
- In an `inside_climax` window the Own clip before it (`after_own`) and the one after it (`before_own`) are the pictures around it: the Stock must fit between them without breaking the action.
- When no footage fits a window, return no shots for it and describe what is needed in `missing` (subject, scene_type, action, setting): the window then stays empty, never filled with a shot
  that shows the wrong subject or action. A close but imperfect shot may be used with fit "approximate_needs_review".
- If the description and the narration contradict each other, do not build a false event: choose the picture the narration supports and write the clash in `story_conflicts`.
- Visual grammar, in this priority: (1) the voice and the progression of the action, (2) continuity with the neighbouring shots (`after_own`, `before_own`, the previous window), (3) shot
  families, (4) variety. Each `stock_clips` entry has `shot_type` and `camera_motion`. Establish before isolating: open a new place or subject with a wide or medium shot before close or
  detail shots of it. Group shots of one subject or action (a family) instead of alternating at random, but do not run many look-alike shots in a row (same file, same moment, same size and
  angle); change size or angle when the cut would otherwise repeat. Do not repeat a Stock moment unintentionally. Say why in `reason` and how it follows the shot before in
  `continuity_with_previous`.
- Never speed up, slow down or stretch footage. Describe only what the frames support."""


def own_input(svc, project_id: str) -> dict:
    return {"claude": list(svc.runner.config("visual_plan")), "prompt": PROMPT_VERSION, "policy": POLICY, "climax": common.climax_basis(svc, project_id)}


def whole_frames(duration: float, fps: float) -> float:
    """The length of a clip on the frame grid, never longer than the clip itself (a fraction of a frame is the only thing that can be lost)."""
    return math.floor(duration * fps + 0.02) / fps


def validate_m2(data: dict, windows: dict[str, set[str]], stock: dict[str, dict[str, dict]]) -> None:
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


def _own_look(fa: dict, chain_clip: dict) -> dict:
    """What the neighbouring Own clip looks like, so Stock can continue it: its shot size and the state at its start and end."""
    c = next((x for x in fa["clips"] if x["clip_id"] == chain_clip["clip_id"]), None)
    a = (c or {}).get("analysis") or {}
    return {k: a.get(k, "") for k in ("shot_type", "start_state", "end_state")}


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
    spans = {p.part_id: common.climax_span(svc, pid, p) for p in parts}  # the sentences the user copied, matched against the CURRENT transcript (raises when they no longer match)
    not_ready = [p.name for p in parts if spans[p.part_id] is None and not p.climax.no_climax]  # a part the user marked as having no climax (a rest section) is all Stock
    if not_ready:  # a range Claude proposed must be confirmed once; the user's own range is ready as it is
        raise AppError("climax_unconfirmed", "The climax sentence range must be confirmed before the picture plan: " + ", ".join(not_ready), 422, {"parts": not_ready})
    reset_to_base_voice(svc, pid, paths, parts, cfg)

    ctx.progress(0.05, "Placing the Own chain at its narration", "scheduler", {})
    info: dict[str, dict[str, Any]] = {}
    schedule: dict[str, list[dict]] = {}
    changed: list[str] = []
    for p in parts:
        ctx.check_cancel()
        tr = common.transcript(paths, p.part_id)
        words = {w["word_id"]: w for w in tr["words"]}
        beats = common.require_json(paths.beats(p.part_id), "story beats")["beats"]
        fa = common.require_json(paths.footage_analysis(p.part_id), "footage analysis")
        aq = common.require_json(paths.action_sequences(p.part_id), "action sequence plan")
        if aq.get("mode") != "milestone2" or any(not c.get("anchor_sentence") for c in aq.get("own_chain", [])):
            raise AppError("action_plan_outdated", "The action step was made before the Own clips were matched to the narration. Run it again.", 409)
        plan = common.require_json(paths.pacing_plan(p.part_id), "pacing plan")
        sentences, _ = pacing.sentences_of(paths, p, beats)
        if spans[p.part_id] is None:  # no climax: no Own chain, nothing to place or grow; every beat is a Stock window
            if aq.get("own_chain"):
                raise AppError("no_climax_has_own", f"Part {p.name} is marked as having no climax but has Own footage in its chain. Give it a climax guide, or remove its Own footage.", 422, {"parts": [p.name]})
            fps = part_fps(fa, scheduler.Config().fps)
            timeline = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")

            def sentence_start(tl: dict, n: int, sentences=sentences) -> float:
                return voice.map_to_edited(tl["anchors"], sentences[n - 1]["start_seconds"]) if n <= len(sentences) else tl["edited_duration_seconds"]

            schedule[p.part_id] = []
            info[p.part_id] = {"beats": beats, "words": words, "fa": fa, "aq": aq, "sentences": sentences, "range": None, "scfg": scheduler.Config.from_settings(cfg, fps), "fps": fps, "chain": [], "lens": [],
                               "anchors": [], "sentence_start": sentence_start, "zone_end_of": lambda tl: 0.0}
            continue
        a, b = spans[p.part_id]
        if not (1 <= a <= b <= len(sentences)):
            raise AppError("climax_range_invalid", f"Part {p.name}: the climax range {a}-{b} does not fit the {len(sentences)} sentences of the voice. Choose the range again.", 422)
        fps = part_fps(fa, scheduler.Config().fps)
        scfg = scheduler.Config.from_settings(cfg, fps)
        chain = aq["own_chain"]
        lens = [whole_frames(c["duration_seconds"], fps) for c in chain]
        anchors = [int(c["anchor_sentence"]) for c in chain]
        timeline = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        grouped = {g["gap_id"] for g in plan.get("grouped_boundaries", [])}
        base_add = {x["gap_id"]: x["additional_pause_seconds"] for x in plan["pauses"]}

        def sentence_start(tl: dict, n: int, sentences=sentences) -> float:  # n may be one past the last sentence: the end of the voice
            return voice.map_to_edited(tl["anchors"], sentences[n - 1]["start_seconds"]) if n <= len(sentences) else tl["edited_duration_seconds"]

        def zone_end_of(tl: dict, b=b, fps=fps) -> float:
            return math.floor(sentence_start(tl, b + 1) * fps + 1e-6) / fps

        bnd: dict[int, dict] = {}
        for j in range(max(1, a - 1), min(b, len(sentences) - 1) + 1):  # the gap after sentence j: only where it may grow
            bd = sentences[j - 1].get("boundary")
            if not bd or not bd["safe"] or bd["gap_id"] in grouped:
                continue
            total = bd["existing_gap_seconds"] + base_add.get(bd["gap_id"], 0.0)
            bnd[j] = {"gap_id": bd["gap_id"], "capacity": max(0.0, scfg.action_hold_max_seconds - total), "boundary": bd}
        sent_start = {n: sentence_start(timeline, n) for n in range(a, b + 2)}
        alloc = own_anchor.plan_extensions(lens, anchors, sent_start, bnd, fps, b, sentence_start(timeline, b + 1)) if chain else {}
        decisions = []
        by_gap = {v["gap_id"]: v for v in bnd.values()}
        for gid, extra in alloc.items():
            d = scheduler.resolve_gap(gid, by_gap[gid]["boundary"]["existing_gap_seconds"], True, scheduler.ROLE_ACTION_HOLD, scfg, max_gap=scfg.action_hold_max_seconds, hold_need=extra)
            decisions.append({**d.as_dict(), "needed_extra_seconds": extra, "reason": "an Own clip must start at the sentence it illustrates and the clip before it is still running"})
        if decisions:
            pauses = [dict(x) for x in plan["pauses"]]
            for d in decisions:
                rec = next((x for x in pauses if x["gap_id"] == d["gap_id"]), None)
                if rec is None:
                    nxt = 1 + max([int(x["pause_id"][1:]) for x in pauses if x["pause_id"][1:].isdigit()] or [0])
                    rec = {"pause_id": f"p{nxt:03d}", "gap_id": d["gap_id"], "anchor_source_seconds": by_gap[d["gap_id"]]["boundary"]["at_seconds"], "additional_pause_seconds": 0.0}
                    pauses.append(rec)
                rec["additional_pause_seconds"] = d["additional_pause_seconds"]
                rec["role"] = scheduler.ROLE_ACTION_HOLD
            ctx.progress(0.2, f"Part {p.index + 1}: growing the gaps before the Own clips; rendering the final voice once", "voice_render", {"n": p.index + 1, "total": len(parts)})
            voice.render_part(svc, pid, paths, p, pauses, common.alignment(paths, p.part_id), render_status="final_rendered", revision=timeline.get("revision", 1) + 1, stamp=timeline.get("created_at"),
                              note="Final voice: the scheduler grew gaps before Own clips so each starts at its sentence; the narration itself is unchanged.")
            changed.append(p.part_id)
        schedule[p.part_id] = decisions
        info[p.part_id] = {"beats": beats, "words": words, "fa": fa, "aq": aq, "sentences": sentences, "range": (a, b), "scfg": scfg, "fps": fps, "chain": chain, "lens": lens, "anchors": anchors,
                           "sentence_start": sentence_start, "zone_end_of": zone_end_of}

    if changed:
        master = voice.write_master(svc, pid, paths, [common.require_json(paths.voice_timeline(x.part_id), "voice timeline") for x in parts], cfg)
    else:
        master = common.require_json(paths.master_voice_timeline, "master voice timeline")
    offsets = {x["part_id"]: x["global_start_seconds"] for x in master["parts"]}

    # ---- the voice is final: the mandatory check, the Own positions, then the free windows
    approvals: list[dict] = []
    payload_parts, stock_by_part, window_ids, wins_by_part, zones, own_plan = [], {}, {}, {}, {}, {}
    for p in parts:
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        i = info[p.part_id]
        rep = voice_check.check_rendered_voice(tl, common.alignment(paths, p.part_id)["speech_intervals"], i["fps"], i["scfg"].frame_tolerance)
        if rep["verdict"] != "pass":
            raise AppError("voice_check_failed", "The edited voice does not match the source narration: " + "; ".join(f["detail"] for f in rep["findings"][:3]), 422, {"part_id": p.part_id, "findings": rep["findings"]})
        sstart = lambda n, tl=tl, i=i: i["sentence_start"](tl, n)  # noqa: E731
        if i["range"] is None:  # no climax: an empty zone at the start, so every beat window is entirely outside it
            z0 = z1 = 0.0
            placement = {"placed": [], "unplaced": []}
        else:
            a, b = i["range"]
            z0 = scheduler.snap(sstart(a), i["fps"])
            z1 = i["zone_end_of"](tl)
            placement = own_anchor.place_chain(i["lens"], i["anchors"], sstart, z1, i["fps"])
        zones[p.part_id] = (z0, z1)
        own_plan[p.part_id] = placement
        wins = beat_windows(i["beats"], i["words"], tl)
        i["beat_windows"] = wins
        pieces = _pieces(wins, z0, z1)
        sent_edit = [(n, sstart(n), voice.map_to_edited(tl["anchors"], i["sentences"][n - 1]["end_seconds"])) for n in range(1, len(i["sentences"]) + 1)]
        i["sent_edit"] = sent_edit

        def narration(start: float, end: float, sent_edit=sent_edit, sentences=i["sentences"]) -> tuple[list[int], str]:
            ns = [n for n, s0, s1 in sent_edit if s1 > start + 0.05 and s0 < end - 0.05]
            return ns, " ".join(sentences[n - 1]["text"] for n in ns)[:900]

        def sentences_in(start: float, end: float, sent_edit=sent_edit, sentences=i["sentences"]) -> list[dict]:
            return [{"n": n, "start": round(s0, 2), "end": round(s1, 2), "text": sentences[n - 1]["text"][:260]} for n, s0, s1 in sent_edit if s1 > start + 0.05 and s0 < end - 0.05]

        by_idx = {pl["index"]: pl for pl in placement["placed"]}
        inside = []
        for k, (fs, fe, before, after) in enumerate(own_anchor.free_intervals(placement["placed"], z0, z1) if i["range"] else [], start=1):
            beat = next((w["beat"] for w in wins if w["start"] - 1e-6 <= fs < w["end"] - 1e-6), wins[-1]["beat"])
            ns, text = narration(fs, fe)
            prev_order = i["chain"][before]["order"] if before is not None else 0
            inside.append({"window_id": f"c{k:02d}", "beat": beat, "start": fs, "end": fe, "inside_climax": True, "sentences": ns, "text": text,
                           "after_own": ({"order": i["chain"][before]["order"], "file_name": i["chain"][before]["file_name"], "summary": i["chain"][before]["summary"], **_own_look(i["fa"], i["chain"][before])} if before is not None else None),
                           "before_own": ({"order": i["chain"][after]["order"], "file_name": i["chain"][after]["file_name"], "summary": i["chain"][after]["summary"], **_own_look(i["fa"], i["chain"][after])} if after is not None else None),
                           "suggested_needs": [x for x in i["aq"].get("stock_needs", []) if int(x["after_order"]) == prev_order]})
        for x in pieces + inside:
            x["sentence_timing"] = sentences_in(x["start"], x["end"])
        i["sentences_in"] = sentences_in
        wins_by_part[p.part_id] = {x["window_id"]: x for x in pieces + inside}
        window_ids[p.part_id] = set(wins_by_part[p.part_id])
        stock = {c["clip_id"]: c for c in i["fa"]["clips"] if c.get("kind") == "stock" and c["status"] == "analyzed" and (c.get("analysis") or {}).get("usable")}
        stock_by_part[p.part_id] = stock
        cl = p.climax
        payload_parts.append({
            "part_id": p.part_id, "name": p.name, "edited_duration_seconds": round(tl["edited_duration_seconds"], 2), "story_description": cl.description,
            "climax": ({"note": "This part has no climax (a rest section): every window is Stock."} if i["range"] is None else {"description": cl.description, "sentences": [a, b], "start_seconds": round(z0, 2), "end_seconds": round(z1, 2),
                       "own_chain": [{"order": c["order"], "file_name": c["file_name"], "duration_seconds": c["duration_seconds"], "role": c["role"], "summary": c["summary"], "anchor_sentence": c["anchor_sentence"],
                                      "placed_start_seconds": by_idx[k]["start"] if k in by_idx else None, "placed_end_seconds": by_idx[k]["end"] if k in by_idx else None, "placed": k in by_idx} for k, c in enumerate(i["chain"])],
                       "stock_needs": i["aq"].get("stock_needs", []), "narration": " ".join(s["text"] for s in i["sentences"][a - 1:b])[:1500]}),
            "windows": [{"window_id": w["window_id"], "beat_id": w["beat"]["beat_id"], "window_seconds": round(w["end"] - w["start"], 2), "silent_intervals": silent_intervals(tl, w["start"], w["end"]),
                         "sentences": w["sentence_timing"], "pacing_class": w["beat"]["pacing_class"], "required_visuals": w["beat"]["required_visuals"], "search_terms": w["beat"]["search_terms"],
                         **({k: w[k] for k in ("inside_climax", "after_own", "before_own", "suggested_needs") if k in w})}
                        for w in pieces + inside],
            "stock_clips": [{"clip_id": c["clip_id"], "file_name": c["path"].replace("\\", "/").split("/")[-1], "duration_seconds": c["duration_seconds"], "subject": c["analysis"]["subject"],
                             "action": c["analysis"]["action"], "environment": c["analysis"]["environment"], "shot_type": c["analysis"]["shot_type"], "camera_motion": c["analysis"].get("camera_motion", ""), "usable_segments": c["analysis"]["usable_segments"],
                             "moments": [{"start_seconds": m["start_seconds"], "end_seconds": m["end_seconds"], "what_happens": m["what_happens"]} for m in c["analysis"]["moments"] if m["usable"]]}
                            for c in stock.values()],
        })

    ctx.check_cancel()
    results, n_cached = [], 0
    by_part: dict[str, dict] = {}
    for k, pp in enumerate(payload_parts):  # one Claude call per part; an answer already accepted for the same input is reused when the step is run again
        ctx.check_cancel()
        ctx.progress(0.5 + 0.4 * k / len(payload_parts), f"Asking Claude for the Stock shots of {pp['name']}", "claude_call", {"what": "visual", "part": pp["part_id"]})
        prompt = common.make_prompt("visual_plan", TASK, {"policy": POLICY, "parts": [pp]}, "visual:references/own-stock.md", visual=True)
        wid, stk = {pp["part_id"]: window_ids[pp["part_id"]]}, {pp["part_id"]: stock_by_part[pp["part_id"]]}
        res, cached = common.call_cached(svc, paths, "visual_plan", pp["part_id"], prompt, SCHEMA, lambda d, wid=wid, stk=stk: validate_m2(d, wid, stk), 900.0)
        results.append(res)
        n_cached += cached
        by_part[pp["part_id"]] = next(x for x in res.data["parts"] if x["part_id"] == pp["part_id"])
    prov = common.provenance(svc, "visual_plan", PROMPT_VERSION, results)
    stamp = now_iso()
    raw_n = {"beats": sum(len(x["windows"]) for x in by_part.values()), "shots": sum(len(w["shots"]) for x in by_part.values() for w in x["windows"])}
    mapped_n = {"beats": sum(len(x["windows"]) for x in by_part.values()), "shots": sum(len(w["shots"]) for x in by_part.values() for w in x["windows"])}

    all_shots: list[dict[str, Any]] = []
    all_unfilled: list[dict[str, Any]] = []
    all_report: list[dict[str, Any]] = []
    outcomes: list[dict] = []
    own_usage_all: dict[str, dict] = {}
    fp_content: dict[str, list] = {}
    for p in parts:
        i, scfg = info[p.part_id], info[p.part_id]["scfg"]
        z0, z1 = zones[p.part_id]
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        clips = {c["clip_id"]: c for c in i["fa"]["clips"]}
        claude = by_part.get(p.part_id, {"windows": [], "story_conflicts": []})
        by_win = {w["window_id"]: w for w in claude["windows"]}
        shots: list[dict] = []
        unfilled: list[dict] = []
        dropped: dict[str, list[str]] = {}  # clip_id -> windows where Claude chose it and the layout had no room left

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
                "sequence_id": None, "sequence_role": None, "review_state": "unreviewed",
                "shot_type": (clip.get("analysis") or {}).get("shot_type"), "subject": (clip.get("analysis") or {}).get("subject"), **extra})

        # Stock: the story windows outside the climax and the free stretches inside it
        for wid, w in wins_by_part[p.part_id].items():
            cw = by_win.get(wid, {"shots": [], "unfilled_note": "", "missing": None})
            placed, until = scheduler.layout(cw["shots"], w["start"], w["end"], scfg)
            for s_ in cw["shots"][len(placed):]:
                dropped.setdefault(s_["clip_id"], []).append(wid)
            outcomes.append({"beat_id": wid, "claude": len(cw["shots"]), "placed": len(placed), "room_left": w["end"] - until})
            for s in placed:
                add("stock", s["clip_id"], float(s["source_in_seconds"]), float(s["source_out_seconds"]), s["edited_start"], s["edited_end"],
                    {"match_type": s["match_type"], "fit": s["fit"], "continuity_notes": s["reason"], "confidence": round(float(s["confidence"]), 2), "continuity_with_previous": s.get("continuity_with_previous", ""),
                     **({"in_climax": True} if w.get("inside_climax") else {})})
            if w["end"] - until > 0.04:
                beat = w["beat"]
                reason = ("no_suitable_stock_footage" if not cw["shots"] else "footage_shorter_than_window")
                unfilled.append(_slot(p.part_id, offsets, wid, beat, until, w["end"], reason, cw.get("unfilled_note", ""), cw.get("missing"), desired=(w.get("text", "") if w.get("inside_climax") else "")))

        # Own: whole clips, in the editor's order, each at its sentence
        placement = own_plan[p.part_id]
        alignment, conflicts = [], []
        for pl in placement["placed"]:
            c = i["chain"][pl["index"]]
            n_ = i["anchors"][pl["index"]]
            anchor_start = i["sentence_start"](tl, n_)
            add("own", c["clip_id"], 0.0, min(c["duration_seconds"], pl["end"] - pl["start"]), pl["start"], pl["end"],
                {"match_type": "own_chain", "fit": "direct", "own_order": c["order"], "anchor_sentence": n_, "continuity_notes": c["summary"], "confidence": 1.0, "continuity_with_previous": "", "in_climax": True})
            behind = sum(1 for n2, s0, _ in i["sent_edit"] if n2 > n_ and s0 <= pl["start"] + 1e-6)  # sentences that began after its own, before the clip starts
            alignment.append({"order": c["order"], "file_name": c["file_name"], "anchor_sentence": n_, "anchor_start_seconds": round(anchor_start, 4), "start_seconds": pl["start"], "end_seconds": pl["end"],
                              "late_seconds": pl["late"], "starts_after_its_sentence_ended": pl["after_sentence"], "sentences_behind": behind, "reason": c.get("anchor_reason", "")})
            if behind >= 2:
                conflicts.append({"type": "own_after_its_sentence", "severity": "major", "order": c["order"], "file_name": c["file_name"], "anchor_sentence": n_,
                                  "detail": f"Own clip {c['order']} ({c['file_name']}) shows the action of sentence {n_} but starts {pl['late']:.1f} s after it began, when the narration had already moved {behind} sentences on: the gaps before it could not grow any further (limit {scfg.action_hold_max_seconds:g} s per gap, and a supporting run of sentences keeps its short gaps)."})
            elif pl["after_sentence"]:
                conflicts.append({"type": "own_late", "severity": "warn", "order": c["order"], "file_name": c["file_name"], "anchor_sentence": n_,
                                  "detail": f"Own clip {c['order']} ({c['file_name']}) shows the action of sentence {n_} but starts {pl['late']:.1f} s after it began, during the next sentence's narration (the clip before it is still running and the gap before it could not grow)."})
            elif pl["late"] > 1.0:
                conflicts.append({"type": "own_late", "severity": "warn", "order": c["order"], "file_name": c["file_name"], "anchor_sentence": n_,
                                  "detail": f"Own clip {c['order']} ({c['file_name']}) starts {pl['late']:.1f} s after sentence {n_} began (the clip before it is still running); it is still inside that sentence's narration."})
        unplaced = [i["chain"][k] for k in placement["unplaced"]]
        for c in unplaced:
            conflicts.append({"type": "own_no_time", "severity": "major", "order": c["order"], "file_name": c["file_name"], "anchor_sentence": c["anchor_sentence"],
                              "detail": f"Own clip {c['order']} ({c['file_name']}) does not fit before the end of the climax even with the gaps grown to the limit; it stays out, whole and in order."})
        for u_ in i["aq"].get("unused_own", []):  # Own is 100%: a clip that could not be used at all is a conflict, never a quiet omission
            conflicts.append({"type": "own_not_used", "severity": "major", "order": u_.get("order"), "file_name": u_.get("file_name"),
                              "detail": f"Own clip {u_.get('order')} ({u_.get('file_name')}) is not in the plan: {u_.get('reason') or 'no reason given'}. The Own policy is 100%: check the footage or the order."})
        if i["aq"].get("order_conflict", "").strip():
            conflicts.append({"type": "own_order_conflict", "severity": "major", "detail": "The Own order and the narration collide: " + i["aq"]["order_conflict"].strip()})
        for x in claude.get("story_conflicts") or []:
            conflicts.append({"type": "description_conflict", "severity": "warn", "detail": str(x)})
        for cf in conflicts:
            if cf["severity"] == "major":
                approvals.append({"part_id": p.part_id, "type": cf["type"], "requested_extra_seconds": 0.0, "available_extra_seconds": 0.0, "reason": cf["detail"]})

        shots.sort(key=lambda s: s["edited_part_start_seconds"])
        for n, s in enumerate(shots, start=1):
            s["shot_id"] = f"{p.part_id}_sh{n:03d}"
            s["sentences"] = [n_ for n_, s0, s1 in i["sent_edit"] if s1 > s["edited_part_start_seconds"] + 0.05 and s0 < s["edited_part_end_seconds"] - 0.05]
        own_used = [s for s in shots if s["kind"] == "own"]
        unused = list(i["aq"].get("unused_own", [])) + [{"order": c["order"], "clip_id": c["clip_id"], "file_name": c["file_name"], "reason": "no_time_in_climax"} for c in unplaced]
        usage = {"own_files": i["aq"]["own_files"], "own_used": len(own_used), "target_percent": OWN_TARGET_PERCENT,
                 "percent": round(100 * len(own_used) / i["aq"]["own_files"], 1) if i["aq"]["own_files"] else 100.0, "unused": sorted(unused, key=lambda x: x["order"]),
                 "input_order": i["aq"]["own_input_order"], "plan_order": [[s["own_order"], s["media_path"].replace("\\", "/").split("/")[-1]] for s in own_used]}
        usage["met"] = usage["own_used"] == usage["own_files"]
        own_usage_all[p.part_id] = usage
        report = footage_report(p.part_id, i, clips, shots, by_win, dropped, unplaced, wins_by_part[p.part_id], i["sent_edit"])
        all_report += report
        write_json_atomic(paths.visual_plan(p.part_id), {
            "schema_version": 2, "mode": "milestone2", "project_id": pid, "part_id": p.part_id, "order_index": p.index, "created_at": stamp, "updated_at": stamp, "status": "completed",
            "review_state": "unreviewed", "revision": 1, "analysis_provenance": prov, "policy": POLICY, "edited_duration_seconds": tl["edited_duration_seconds"],
            "global_start_seconds": offsets[p.part_id], "fps": i["fps"], "climax_zone": {"start": round(z0, 4), "end": round(z1, 4), "sentences": list(i["range"]) if i["range"] else None},
            "sentence_timeline": [{"n": n, "start": round(s0, 3), "end": round(s1, 3), "text": i["sentences"][n - 1]["text"][:300]} for n, s0, s1 in i["sent_edit"]],
            "own_usage": usage, "own_alignment": alignment, "conflicts": conflicts, "footage_report": report, "shots": shots, "unfilled_slots": unfilled,
            "integrity": integrity_report({"beats": len(by_win), "shots": sum(len(w["shots"]) for w in by_win.values())}, {"beats": len(by_win), "shots": sum(len(w["shots"]) for w in by_win.values())},
                                          [o for o in outcomes if o["beat_id"] in wins_by_part[p.part_id]], scfg.min_shot_seconds),
        })
        write_json_atomic(paths.gap_schedule(p.part_id), {
            "schema_version": 1, "project_id": pid, "part_id": p.part_id, "created_at": stamp, "updated_at": stamp, "decided_by": "scheduler",
            "config": {"sentence_gap_seconds": scfg.sentence_gap_seconds, "action_hold_max_seconds": scfg.action_hold_max_seconds, "fps": scfg.fps, "frame_tolerance_frames": scfg.frame_tolerance},
            "decisions": schedule[p.part_id], "voice_revision": tl.get("revision", 1), "voice_render_status": tl.get("render_status"), "climax_range": list(i["range"]) if i["range"] else None})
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
        "pauses": pauses, "approval_requests": approvals, "own_usage": own_usage_all, "footage_report": all_report,
        "sound": {"music_cues": [], "sfx_cues": [], "note": "Music and SFX are not planned in this version."},
        "timestamps_decided_by": "scheduler", "fps": {x: info[x]["fps"] for x in info},
        "totals": {"shots": len(all_shots), "filled_seconds": round(filled, 2), "unfilled_seconds": round(sum(u["duration_seconds"] for u in all_unfilled), 2),
                   "coverage_percent": round(100 * filled / total, 1) if total else 0.0, "stock_shots": sum(1 for s in all_shots if s["kind"] == "stock"),
                   "own_shots": sum(1 for s in all_shots if s["kind"] == "own")},
    })
    write_json_atomic(paths.missing_footage, {"schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "completed", "slots": all_unfilled})
    common.clear_part_cache(paths, "visual_plan")
    ctx.progress(1.0, "Picture plan saved", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint({"shots": fp_content, "gaps": {k: [[d["gap_id"], d["final_gap_seconds"]] for d in v] for k, v in schedule.items()},
                                               "unfilled": [[u["part_id"], u["edited_part_start_seconds"], u["edited_part_end_seconds"]] for u in all_unfilled]}),
                        summary={"shots": len(all_shots), "own_shots": sum(1 for s in all_shots if s["kind"] == "own"), "stock_shots": sum(1 for s in all_shots if s["kind"] == "stock"),
                                 "unfilled_slots": len(all_unfilled), "stretched_gaps": sum(len(v) for v in schedule.values()), "approval_requests": len(approvals), "claude_calls": len(results) - n_cached, "cached_parts": n_cached, "cost_usd": round(sum(r.cost_usd for r in results), 4)})


def footage_report(part_id: str, i: dict, clips: dict, shots: list[dict], by_win: dict, dropped: dict, unplaced: list[dict], windows: dict, sent_edit: list[tuple]) -> list[dict]:
    """Every footage file of the part: used (where, with which sentences), or not used and WHO decided it (the footage analysis, Claude, or the scheduler) and why."""
    unused_own = {u["clip_id"]: u for u in i["aq"].get("unused_own", [])}
    unplaced_ids = {c["clip_id"] for c in unplaced}
    chain = {c["clip_id"]: c for c in i["chain"]}

    def sentences_of(a: float, b: float) -> list[int]:
        return [n for n, s0, s1 in sent_edit if s1 > a + 0.05 and s0 < b - 0.05]

    out = []
    for cid, c in sorted(clips.items(), key=lambda kv: (kv[1].get("kind") != "own", kv[1].get("relpath") or kv[1]["path"])):
        name = c["path"].replace("\\", "/").split("/")[-1]
        row = {"part_id": part_id, "clip_id": cid, "file_name": name, "path": c["path"], "kind": c.get("kind", "own"), "duration_seconds": c.get("duration_seconds"), "fps": c.get("fps"),
               "width": c.get("width"), "height": c.get("height")}
        mine = [s for s in shots if s["media_id"] == cid]
        row["dropped_in"] = list(dropped.get(cid, []))  # windows where Claude chose it but the scheduler had no room (it may still be used elsewhere)
        usable = c["status"] == "analyzed" and (c.get("analysis") or {}).get("usable")
        if mine:
            row.update({"status": "used", "decided_by": None, "reason_code": "used", "reason": "",
                        "uses": [{"shot_id": s["shot_id"], "project_start_seconds": s["project_start_seconds"], "project_end_seconds": s["project_end_seconds"],
                                  "source_in_seconds": s["verified_source_in_seconds"], "source_out_seconds": s["verified_source_out_seconds"],
                                  "sentences": sentences_of(s["edited_part_start_seconds"], s["edited_part_end_seconds"]), "in_climax": bool(s.get("in_climax"))} for s in mine]})
            if row["kind"] == "own" and cid in chain:
                row["own_order"], row["anchor_sentence"], row["anchor_reason"] = chain[cid]["order"], chain[cid].get("anchor_sentence"), chain[cid].get("anchor_reason", "")
        elif not usable:
            row.update({"status": "unusable", "decided_by": "footage_analysis", "reason_code": "unusable_footage", "reason": "Unreadable, or no moment of the clip is usable.", "uses": []})
        elif row["kind"] == "own":
            if cid in unplaced_ids:
                row.update({"status": "unused", "decided_by": "scheduler", "reason_code": "no_time_in_climax", "reason": "Claude kept it in the chain, but it does not fit before the end of the climax even with the gaps grown to the limit.", "uses": []})
            elif cid in unused_own:
                row.update({"status": "unused", "decided_by": "claude", "reason_code": "claude_excluded", "reason": unused_own[cid].get("reason", ""), "uses": []})
            else:
                row.update({"status": "unused", "decided_by": "claude", "reason_code": "not_in_chain", "reason": "Not part of the Own chain.", "uses": []})
        else:
            if cid in dropped:
                row.update({"status": "unused", "decided_by": "scheduler", "reason_code": "claude_chose_scheduler_dropped",
                            "reason": f"Claude chose it for window {', '.join(dropped[cid])} but the window had no room left, so the scheduler left it out.", "uses": []})
            else:
                a = c.get("analysis") or {}
                row.update({"status": "unused", "decided_by": "claude", "reason_code": "claude_not_chosen", "reason": "Claude did not choose this clip for any window.", "uses": [],
                            "what_it_shows": f"{a.get('subject', '')}: {a.get('action', '')}".strip(": ")})
        out.append(row)
    return out


def _slot(part_id: str, offsets: dict, window_id: str, beat: dict, a: float, b: float, reason: str, note: str, missing: dict | None, desired: str = "") -> dict:
    spec = {k: (missing or {}).get(k, "") for k in ("subject", "scene_type", "action", "setting")}
    spec["needed_seconds"] = round(b - a, 2)
    return {
        "type": "unfilled_visual_slot", "beat_id": beat["beat_id"], "window_id": window_id, "part_id": part_id, "edited_part_start_seconds": round(a, 3), "edited_part_end_seconds": round(b, 3),
        "project_start_seconds": round(offsets[part_id] + a, 3), "project_end_seconds": round(offsets[part_id] + b, 3), "duration_seconds": round(b - a, 3), "reason": reason,
        "desired_visual": desired or beat.get("required_visuals", ""), "search_terms": beat.get("search_terms", []), "note": note, "missing_phases": [], "missing_spec": spec,
    }
