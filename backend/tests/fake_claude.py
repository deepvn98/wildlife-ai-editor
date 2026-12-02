"""A stand-in for `claude -p` used by the pipeline tests.

It reads the real prompt the app builds (stage + machine-readable INPUT_JSON), computes a valid answer for that stage,
and prints the same JSON envelope Claude Code prints. Failures and slowness can be injected with env vars:
  FAKE_CLAUDE_LOG    file that receives one JSON line per call (args + stage)
  FAKE_CLAUDE_STATE  file holding per-stage call counters
  FAKE_CLAUDE_FAIL   {"stage": {"after": N, "times": M, "kind": "usage_limit|overloaded|invalid"}}
  FAKE_PAUSE_SECONDS total gap it proposes for grouped (supporting) sentences (default 1.0)
  FAKE_SLEEP         seconds to wait before answering
"""
import json
import os
import re
import sys
import time

args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
    sys.exit(0)

prompt = sys.stdin.read()
m = re.search(r"### STAGE: (\w+)", prompt)
stage = m.group(1) if m else "unknown"
body = re.search(r"### INPUT_JSON\n```json\n(.*?)\n```", prompt, re.S)
inp = json.loads(body.group(1)) if body else {}

state_path = os.environ.get("FAKE_CLAUDE_STATE")
state = json.load(open(state_path)) if state_path and os.path.exists(state_path) else {}
n = state.get(stage, 0) + 1
state[stage] = n
if state_path:
    json.dump(state, open(state_path, "w"))
if os.environ.get("FAKE_CLAUDE_LOG"):
    with open(os.environ["FAKE_CLAUDE_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"stage": stage, "n": n, "args": args, "correction": "CORRECTION NEEDED" in prompt}) + "\n")
if os.environ.get("FAKE_SLEEP"):
    time.sleep(float(os.environ["FAKE_SLEEP"]))

fail = json.loads(os.environ.get("FAKE_CLAUDE_FAIL", "{}")).get(stage)
kind = None
if fail and fail.get("after", 0) < n <= fail.get("after", 0) + fail.get("times", 1):
    kind = fail["kind"]


def reply(obj=None, error=None, status=None):
    out = {"type": "result", "is_error": error is not None, "total_cost_usd": 0.01, "modelUsage": {args[args.index("--model") + 1]: {}}}
    if error is not None:
        out["result"] = error
        out["api_error_status"] = status
    else:
        out["result"] = json.dumps(obj)
        out["structured_output"] = obj
    print(json.dumps(out))
    sys.exit(1 if error is not None else 0)


if kind == "usage_limit":
    reply(error="Claude usage limit reached|1893456000", status=429)
if kind == "overloaded":
    reply(error="API Error: overloaded_error", status=529)

pause = float(os.environ.get("FAKE_PAUSE_SECONDS", "1.0"))


def story():
    parts, k = [], 0
    for p in inp["parts"]:
        segs = [s["segment_id"] for s in p["segments"]]
        beats = []
        for i in range(0, len(segs), 2):
            k += 1
            chunk = segs[i:i + 2]
            beats.append({"beat_id": f"b{k:02d}", "start_segment": chunk[0], "end_segment": chunk[-1], "story_purpose": "Move the story forward.",
                          "action_or_claim": "The narration continues.", "emotional_state": "calm", "tension_level": 2 + (k % 3), "pacing_class": ["establishing", "observational", "anticipation", "action", "aftermath"][k % 5],
                          "required_visuals": "wildlife in its habitat", "search_terms": ["savanna", "lion"]})
        entry = {"part_id": p["part_id"], "summary": f"Summary of {p['name']}", "beats": beats}
        if (p.get("climax_guide") or {}).get("needs_range") and p.get("sentences") and not os.environ.get("FAKE_NO_CLIMAX_PROPOSAL"):
            n = len(p["sentences"])
            entry["climax"] = {"from_sentence": int(os.environ.get("FAKE_CLIMAX_FROM", "3")), "to_sentence": min(n, int(os.environ.get("FAKE_CLIMAX_TO", "6"))),
                               "rationale": "The described chase starts here and ends with the takedown."}
        parts.append(entry)
    if kind == "invalid":
        for p in parts:
            p["beats"] = p["beats"][:-1]  # leaves the end of the transcript uncovered
    return {"logline": "A pride faces the dry season.", "central_question": "Will the pride survive?", "characters": [{"label": "the pride", "description": "A group of lions"}],
            "action_climax_beat_id": "b02", "structural_climax_beat_id": "b03", "cross_part_bridges": [], "uncertain_claims": [], "parts": parts}


def pacing():
    """Pass A groups every third sentence boundary (total gap = FAKE_PAUSE_SECONDS); pass B keeps them and lengthens the first by half a second."""
    keep = {pid: {x["gap_id"]: x for x in groups} for pid, groups in inp.get("current_grouped", {}).items()}
    parts = []
    for p in inp["parts"]:
        boundaries = [x["gap_after"] for x in p["sentences"] if x["gap_after"]]
        grouped = []
        if p["part_id"] in keep:
            for i, (gid, x) in enumerate(keep[p["part_id"]].items()):
                grouped.append({"gap_id": gid, "resulting_gap_seconds": min(inp["rule"]["sentence_gap_seconds"], x["resulting_gap_seconds"] + (0.5 if i == 0 else 0.0)),
                                "pause_type": "supporting_continuation", "reason": "Let the observed behaviour play. " + x["reason"], "confidence": 0.8})
        else:
            for g in ([] if os.environ.get("FAKE_NO_GROUPS") else boundaries[1::3]):
                grouped.append({"gap_id": g["gap_id"], "resulting_gap_seconds": pause, "pause_type": "supporting_continuation", "reason": "A supporting sentence that continues the thought.", "confidence": 0.7})
        if kind == "invalid":
            grouped = [{"gap_id": "g9999", "resulting_gap_seconds": pause, "pause_type": "breath", "reason": "x", "confidence": 0.5}]
        entry = {"part_id": p["part_id"], "grouped": grouped}
        if os.environ.get("FAKE_HOLD") and "footage" in inp and len(boundaries) > 2:  # pass B: the third boundary carries a real chase
            entry["holds"] = [{"gap_id": boundaries[2]["gap_id"], "max_gap_seconds": float(os.environ["FAKE_HOLD"]), "reason": "The pursuit footage can carry the silence.", "confidence": 0.8}]
        parts.append(entry)
    return {"rationale": "Supporting sentences run on; the rest keep the full gap.", "parts": parts}


RANKS = ["setup", "approach", "attack", "pursuit", "outcome", "aftermath"]


def footage():
    clips = []
    for c in inp["clips"]:
        d = c["duration_seconds"]
        mk = lambda a, z, phase: {"start_seconds": round(d * a, 2), "end_seconds": round(d * z, 2), "what_happens": f"{phase} of the hunt", "phase": phase, "screen_direction": "left_to_right",  # noqa: E731
                                  "energy": "medium", "event_cues": "golden grass, same light", "usable": True, "confidence": 0.8}
        clips.append({"clip_id": c["clip_id"], "subject": "a lioness", "species_guess": "lion", "action": "stalking", "environment": "savanna", "shot_type": "wide", "camera_motion": "static",
                      "lighting": "daylight", "continuity_cues": "golden grass", "notes": "",
                      "start_state": "A lioness stands left of frame in golden grass, moving right.", "end_state": "The lioness is right of frame, still moving right.", "moments": [mk(0.1, 0.5, "approach"), mk(0.5, 0.9, "pursuit")]})
    if kind == "invalid":
        clips = clips[:-1]
    return {"clips": clips}


def action_m2():
    skip = {int(x) for x in os.environ.get("FAKE_OWN_SKIP", "").split(",") if x}
    parts = []
    for p in inp["parts"]:
        clips = []
        sents = [x["n"] for x in p["climax"]["sentences"]]
        kept = [c for c in p["own_clips"] if c["order"] not in skip]
        forced = {int(k): int(v) for k, v in (x.split(":") for x in os.environ.get("FAKE_ANCHORS", "").split(",") if x)}
        for c in p["own_clips"]:
            keep = c["order"] not in skip
            idx = kept.index(c) if keep else 0
            anchor = (forced.get(c["order"]) or sents[min(len(sents) - 1, idx * len(sents) // max(1, len(kept)))]) if (keep and sents) else 0  # spread over the climax sentences, in order
            clips.append({"clip_id": c["clip_id"], "role": f"step {c['order']} of the action", "summary": f"Shows {c['subject']} ({c['action']}).", "include": keep,
                          "unused_reason": "" if keep else "It repeats the picture of the clip before it.", "anchor_sentence": anchor, "anchor_reason": "the narration of that sentence tells this step"})
        if os.environ.get("FAKE_OWN_SHUFFLE"):
            clips = clips[::-1]  # Claude lists them in another order: it must make no difference
        parts.append({"part_id": p["part_id"], "clips": clips, "stock_needs": [], "hold_suggestions": [], "note": "",
                      "order_suggestion": os.environ.get("FAKE_ORDER_SUGGESTION", ""), "order_conflict": os.environ.get("FAKE_ORDER_CONFLICT", "")})
    return {"parts": parts}


def action():
    if inp["parts"] and "own_clips" in inp["parts"][0]:
        return action_m2()
    parts = []
    for p in inp["parts"]:
        clip_ids = list(dict.fromkeys(m["clip_id"] for m in p["moments"]))  # each clip goes into ONE step: the first clip approaches, the rest pursue
        by_phase = {"approach": [m["moment_id"] for m in p["moments"] if m["clip_id"] in clip_ids[:1]], "pursuit": [m["moment_id"] for m in p["moments"] if m["clip_id"] in clip_ids[1:]]}
        steps = [{"phase": ph, "role": "main_action", "moment_ids": ids, "note": f"all {ph} moments"} for ph, ids in by_phase.items() if ids]
        if kind == "invalid" and steps:
            steps[0]["moment_ids"] = ["nope.m1"]
        seqs = [{"sequence_id": "s1", "title": "The hunt", "kind": "hunt", "event_verification": "same_event_likely", "verification_note": "Same grass and light.",
                 "beat_ids": [b["beat_id"] for b in p["beats"]], "steps": steps, "missing_phases": [{"phase": "outcome", "note": "no kill was filmed"}], "warnings": []}] if steps else []
        parts.append({"part_id": p["part_id"], "sequences": seqs, "overall_note": "One hunt told from the footage that exists."})
    return {"parts": parts}


def visual_m2():
    parts = []
    uses: dict[str, int] = {}
    for p in inp["parts"]:
        stock = p["stock_clips"]
        windows, cycle = [], 0
        for w in p["windows"]:
            shots, remaining = [], w["window_seconds"]
            overflow = bool(os.environ.get("FAKE_STOCK_OVERFLOW"))  # Claude asks for more footage than the window can hold
            while stock and (remaining >= 1.0 or (overflow and len(shots) < 4)) and not os.environ.get("FAKE_NO_STOCK_SHOTS"):
                c = stock[cycle % len(stock)]
                cycle += 1
                seg = c["usable_segments"][0]
                n = uses.get(c["clip_id"], 0)
                uses[c["clip_id"]] = n + 1
                a = round(seg["start_seconds"] + 1.0 * n, 2)  # the same file again, from a later part of it
                take = round(min(2.5, remaining if not overflow else 2.5, seg["end_seconds"] - a), 2)
                if take < 0.5:
                    break
                shots.append({"clip_id": c["clip_id"], "source_in_seconds": a, "source_out_seconds": round(a + take, 2), "match_type": "supporting", "fit": os.environ.get("FAKE_STOCK_FIT", "direct"),
                              "reason": "Shows the habitat the narration describes.", "confidence": 0.7, "continuity_with_previous": "first shot" if not shots else "same place"})
                remaining -= take
                if len(shots) >= int(os.environ.get("FAKE_STOCK_PER_WINDOW", "3")):
                    break
            entry = {"window_id": w["window_id"], "shots": shots, "unfilled_note": "" if shots else "no suitable Stock"}
            if not shots:
                entry["missing"] = {"subject": "a lioness", "scene_type": "wide establishing shot", "action": "resting in the shade", "setting": "dry savanna at midday"}
            windows.append(entry)
        entry = {"part_id": p["part_id"], "windows": windows}
        if os.environ.get("FAKE_STORY_CONFLICT"):
            entry["story_conflicts"] = [os.environ["FAKE_STORY_CONFLICT"]]
        parts.append(entry)
    return {"parts": parts}


def visual():
    if inp["parts"] and "stock_clips" in inp["parts"][0]:
        return visual_m2()
    parts = []
    for p in inp["parts"]:
        pool = [(c["clip_id"], min(m["start_seconds"] for m in c["moments"]), max(m["end_seconds"] for m in c["moments"])) for c in p["clips"]]  # one shot per clip
        beats = []
        used = set()
        for b in p["beats"]:
            held = bool(b.get("hold")) and os.environ.get("FAKE_HOLD")
            allow = b["hold"]["extra_seconds_allowed"] if held and not os.environ.get("FAKE_HOLD_OVERFILL") else (24.5 if held else 0.0)
            remaining, shots = b["window_seconds"] + allow, []
            if held:  # real action: the pursuit moment of every clip that is still unused
                pool = [(c["clip_id"], c["moments"][1]["start_seconds"], c["moments"][1]["end_seconds"]) for c in p["clips"] if c["clip_id"] not in used]
            while remaining >= 0.4 and pool:
                cid, a, z = pool[0]
                used.add(cid)
                take = min(z - a, remaining)
                if take < 0.4:
                    pool.pop(0)
                    continue
                shots.append({"clip_id": cid, "source_in_seconds": round(a, 2), "source_out_seconds": round(a + take, 2), "match_type": "direct", "reason": "Shows the narrated habitat.", "confidence": 0.7,
                              "continuity_with_previous": "first shot" if not shots else "continues the same left-to-right motion"})
                remaining -= take
                pool.pop(0)  # a clip is used once, even if only part of it fitted
            beats.append({"beat_id": b["beat_id"], "shots": shots, "unfilled_note": "" if shots else "no footage left"})
        parts.append({"part_id": p["part_id"], "beats": beats})
    if kind == "invalid":
        parts[0]["beats"][0]["beat_id"] = "nope"
    if os.environ.get("FAKE_NO_SHOTS"):
        for p in parts:
            for b in p["beats"]:
                b["shots"], b["unfilled_note"] = [], "no suitable footage"
    if os.environ.get("FAKE_SPLIT_PARTS") and "CORRECTION NEEDED" not in prompt:  # the mistake seen with real Claude: one `parts` entry per beat, all with the same part_id
        parts = [{"part_id": p["part_id"], "beats": [b]} for p in parts for b in p["beats"]]
    return {"parts": parts}


def review():
    if "sheets" in inp:  # the picture check of the cuts
        rows = [r for s in inp["sheets"] for r in s["rows"]]
        return {"cut_checks": [{"cut_id": r["cut_id"], "rating": "smooth", "reason": "Same grass and light, motion continues."} for r in rows]}
    ids = [i["shot_id"] for part in inp["film"] for i in part["items"] if "shot_id" in i]
    issues = [{"type": "pacing", "severity": "info", "shot_ids": [ids[0]], "detail": "The opening shot could be held a little longer.", "suggestion": "Trim the next shot."}] if ids else []
    if kind == "invalid":
        issues = [{"type": "pacing", "severity": "info", "shot_ids": ["sh999"], "detail": "x", "suggestion": "y"}]
    return {"verdict": "acceptable", "summary": "A clean approach-to-pursuit sequence; the outcome is missing from the footage.", "issues": issues}


def sfx_tags():
    """Narration labels: a word list stands in for Claude's reading; every quote is a word copied from the beat text."""
    words = {"herd": "HERD", "calls": "VOCALIZATION", "cub": "YOUNG", "eats": "FEEDING", "fight": "CONTACT"}
    part = inp["parts"][0]
    out = []
    for b in part["beats"]:
        low = b["text"].lower()
        events = [{"event": ev, "state": "NEGATED" if ("no " + w) in low else "AFFIRMED", "confidence": 0.9, "species": [], "quote": w} for w, ev in words.items() if w in low]
        out.append({"beat_id": b["beat_id"], "species": [], "events": events})
    return {"parts": [{"part_id": part["part_id"], "beats": out}]}


answers = {"story_sfx_tags": sfx_tags, "story_map": story, "pacing_pass_a": pacing, "pacing_pass_b": pacing, "footage_index": footage, "action_sequence": action, "visual_plan": visual, "sequence_review": review}
if stage not in answers:
    reply(error=f"Unknown stage {stage}", status=400)
reply(answers[stage]())
