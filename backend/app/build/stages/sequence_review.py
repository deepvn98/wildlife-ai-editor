"""Stage 10: sequence-level editorial review (skill: wildlife-visual-sequence-planner, layer 5).

The finished cut is read as a whole: Python first runs the mechanical checks it can prove (screen-direction reversals inside a chase,
an unverified event presented as one event, missing linking stages, phases going backwards), then Claude reads the "film strip"
(shots with phase, direction, narration and silences, plus the empty slots) and reports what a picture editor would fix.
The step only REPORTS: the findings are saved, shown to the user, and counted as warnings by the validation step.
"""
import re
import shutil
from pathlib import Path
from typing import Any

from app.build.pipeline import StageCtx, StageOutcome
from app.build.stages import common, footage
from app.build.stages.phases import LATERAL, RANK
from app.build.store import fingerprint, read_optional
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "seqreview-5"
ISSUE_TYPES = ["action_jump", "repeated_shot", "broken_flow", "illogical_outcome", "false_causality", "screen_direction", "missing_bridge", "narration_mismatch", "pacing", "strength"]
SEVERITY = ["major", "warn", "info"]
VERDICTS = ["good", "acceptable", "needs_work"]

SCHEMA = {
    "type": "object", "required": ["verdict", "summary", "issues"],
    "properties": {
        "verdict": {"type": "string", "enum": VERDICTS}, "summary": {"type": "string"},
        "issues": {"type": "array", "items": {
            "type": "object", "required": ["type", "severity", "shot_ids", "detail", "suggestion"],
            "properties": {"type": {"type": "string", "enum": ISSUE_TYPES}, "severity": {"type": "string", "enum": SEVERITY},
                           "shot_ids": {"type": "array", "items": {"type": "string"}}, "detail": {"type": "string"}, "suggestion": {"type": "string"}},
        }},
    },
}

TASK = """Review the finished picture edit as a whole, like a picture editor watching the cut. `film` lists, in time order for each part, every shot
(with its action sequence, phase, screen direction, energy, what happens in it, the narration of its beat and how it was meant to connect to the shot
before) and every EMPTY slot (footage that does not exist). `silent_gaps` are the narration-free intervals. `mechanical_findings` are problems that
code has already proven; do not repeat them, but you may build on them.
Each shot lists `sentences`: the narration sentences playing under it (number, start and end in seconds, text). Check every shot against them: a picture that shows an outcome,
a detail or an action BEFORE the voice tells it (a result before its cause, a detail before the sentence that mentions it) is a `narration_mismatch` (major when it gives the story away),
and an Own clip shown before its sentence is one too. `during_silence` true means no sentence plays under the shot. If a shot has neither `sentences` nor `during_silence` (an older plan), say the check could not be made for it; do not claim it passed.
Also look at the visual grammar: a new subject or place opened with a close or detail shot before a wide or medium one, runs of look-alike shots (same file or moment, same size and angle),
alternating shot families without a reason, and a cut that ignores the previous shot's size, angle or direction. Report these as `broken_flow` or `repeated_shot` (info or warn).
Report only what the data supports: jumps in action, repeated shots, broken flow, outcomes that do not follow, false cause-and-effect between shots
that may not be one event, unmotivated direction reversals, missing linking shots, shots that contradict the narration, pacing problems.
- Cite the shot_ids concerned (real ids only). Give a concrete suggestion for each issue.
- severity major = the audience would be misled or confused; warn = a noticeable weakness; info = a suggestion or a limit of the evidence.
- verdict: good / acceptable / needs_work. An empty `issues` list is valid when the cut is clean. This step reports only; nothing is changed."""


def own_input(svc, project_id: str) -> dict:
    return {"claude": list(svc.runner.config("sequence_review")), "prompt": PROMPT_VERSION}


def has_output(svc, project_id: str) -> bool:
    return svc.paths(project_id).sequence_review.exists()


def output(svc, project_id: str) -> dict:
    return {"report": read_optional(svc.paths(project_id).sequence_review)}


def mechanical_findings(part_id: str, shots: list[dict], sequences: list[dict], legacy: bool = True) -> list[dict]:
    """Checks the code can prove from the saved plan. Shots must be in time order."""
    out: list[dict] = []
    by_seq = {s["sequence_id"]: s for s in sequences}
    last_rank: dict[str, tuple[int, dict]] = {}
    for prev, cur in zip(shots, shots[1:]):
        same = cur["sequence_id"] and cur["sequence_id"] == prev["sequence_id"]
        if same and prev["phase"] in ("attack", "pursuit") and cur["phase"] in ("attack", "pursuit") \
                and prev["screen_direction"] in LATERAL and cur["screen_direction"] in LATERAL and prev["screen_direction"] != cur["screen_direction"]:
            out.append({"type": "screen_direction", "severity": "warn", "part_id": part_id, "shot_ids": [prev["shot_id"], cur["shot_id"]],
                        "detail": f"The chase runs {prev['screen_direction'].replace('_', ' ')} and then {cur['screen_direction'].replace('_', ' ')} with no cutaway between: it can read as the animals turning back.",
                        "suggestion": "Put a reaction or establishing shot between them, or reorder so the direction stays the same."})
    for s in shots:
        if s["sequence_id"] and s["sequence_role"] == "main_action" and s["phase"] in RANK:
            r = RANK[s["phase"]]
            if s["sequence_id"] in last_rank and r < last_rank[s["sequence_id"]][0]:
                out.append({"type": "action_jump", "severity": "major", "part_id": part_id, "shot_ids": [last_rank[s["sequence_id"]][1]["shot_id"], s["shot_id"]],
                            "detail": f"Sequence {s['sequence_id']} goes from {last_rank[s['sequence_id']][1]['phase']} back to {s['phase']}.", "suggestion": "Reorder the shots so the event only moves forward."})
            last_rank[s["sequence_id"]] = (r, s)
    nums = []
    for s in shots:
        m = re.search(r"(\d+)\.[A-Za-z0-9]+$", str(s.get("media_path", "")).replace("\\", "/").split("/")[-1])
        if m:
            nums.append((int(m.group(1)), s))
    back = [(a, b) for a, b in zip(nums, nums[1:]) if b[0] < a[0] - 3]
    if legacy and len(nums) >= 6 and len(back) / (len(nums) - 1) >= 0.2:
        out.append({"type": "story_order", "severity": "info", "part_id": part_id, "shot_ids": [b[1]["shot_id"] for _, b in back],
                    "detail": f"{len(back)} of {len(nums) - 1} cuts jump back to a lower file number. The file numbers are only a weak hint of the story order (the voice and the picture connection decide).",
                    "suggestion": "Check that these jumps are intended."})
    for sid, seq in by_seq.items():
        placed = [s for s in shots if s["sequence_id"] == sid]
        ranked = [s for s in placed if s["phase"] in RANK]
        if seq["event_verification"] == "unverified" and len(ranked) >= 2:
            out.append({"type": "false_causality", "severity": "warn", "part_id": part_id, "shot_ids": [s["shot_id"] for s in ranked],
                        "detail": f"Sequence '{seq['title']}' joins shots that could not be verified as one event ({seq.get('verification_note') or 'no note'}).",
                        "suggestion": "Check in the footage that these shots are the same event before keeping the cause-and-effect order."})
        if placed and seq["missing_phases"]:
            out.append({"type": "missing_bridge", "severity": "info", "part_id": part_id, "shot_ids": [s["shot_id"] for s in placed],
                        "detail": f"Sequence '{seq['title']}' is missing: " + "; ".join(f"{m['phase']} ({m['note']})" for m in seq["missing_phases"]) + ".",
                        "suggestion": "Add footage of the missing stage in Premiere, or accept a shorter version of the event."})
    return out


CUT_SCHEMA = {
    "type": "object", "required": ["cut_checks"],
    "properties": {"cut_checks": {"type": "array", "items": {
        "type": "object", "required": ["cut_id", "rating", "reason"],
        "properties": {"cut_id": {"type": "string"}, "rating": {"type": "string", "enum": ["smooth", "acceptable", "weak", "jarring"]},
                       "reason": {"type": "string"}, "suggestion": {"type": "string"}}}}},
}
CUT_TASK = """Check every CUT of the finished edit by looking at the real pictures. Each sheet image (open it with the Read tool) is a grid with two columns: every row
is one cut; the LEFT cell is the last frame of the shot before the cut and the RIGHT cell is the first frame of the shot after it. `sheets` lists, in order,
the rows of each sheet with the cut id and what each shot is meant to show.
Rate each cut from what you SEE: smooth (same subject, place and light; the motion or action continues), acceptable, weak (a noticeable change of place,
light, subject, shot size or direction that the story does not explain), jarring (it looks like a different scene, reverses the direction, or contradicts
the story). Never invent a link you cannot see. Give a short reason for every cut and, for weak or jarring cuts, a concrete suggestion (a bridging shot, a
different order). Return exactly the cut ids listed, once each."""
MAX_CUTS = 32
CUTS_PER_SHEET = 8


def _frame(video: str, t: float, out: Path) -> bool:
    footage._run([shutil.which("ffmpeg"), "-y", "-v", "error", "-ss", f"{max(t, 0.0):.3f}", "-i", video, "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "4", str(out)], 120)
    return out.exists() and out.stat().st_size > 0


def build_cut_sheets(part_id: str, shots: list[dict], out_dir: Path, beats: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    """For every hard cut (two shots back to back) one row: the last frame of the shot before, the first frame of the shot after.
    Returns (cuts, sheets); a cut whose frames cannot be read is skipped."""
    ordered = sorted(shots, key=lambda s: s["edited_part_start_seconds"])
    pairs = [(a, b) for a, b in zip(ordered, ordered[1:]) if b["edited_part_start_seconds"] - a["edited_part_end_seconds"] <= 0.5][:MAX_CUTS]
    ready: list[dict] = []
    work = out_dir / f"_work_{part_id}"
    work.mkdir(parents=True, exist_ok=True)
    for k, (a, b) in enumerate(pairs, start=1):
        fa, fb = work / f"c{k:02d}a.jpg", work / f"c{k:02d}b.jpg"
        ta = max(a["verified_source_in_seconds"], a["verified_source_out_seconds"] - 0.12)
        tb = min(b["verified_source_out_seconds"], b["verified_source_in_seconds"] + 0.1)
        if _frame(a["media_path"], ta, fa) and _frame(b["media_path"], tb, fb):
            ready.append({"cut_id": f"{part_id}_cut{k:02d}", "from_shot": a["shot_id"], "to_shot": b["shot_id"], "fa": fa, "fb": fb,
                          "from_shows": a.get("moment_description", ""), "to_shows": b.get("moment_description", ""), "narration_after": beats[b["beat_id"]]["text"][:160]})
    sheets: list[dict] = []
    ffmpeg = shutil.which("ffmpeg")
    for n in range(0, len(ready), CUTS_PER_SHEET):
        chunk = ready[n:n + CUTS_PER_SHEET]
        seq = work / f"s{n // CUTS_PER_SHEET + 1}"
        seq.mkdir(exist_ok=True)
        i = 0
        for c in chunk:
            for src in (c["fa"], c["fb"]):
                i += 1
                shutil.copyfile(src, seq / f"f{i:02d}.jpg")
        sheet = out_dir / f"{part_id}_cuts{n // CUTS_PER_SHEET + 1}.jpg"
        footage._run([ffmpeg, "-y", "-v", "error", "-framerate", "1", "-start_number", "1", "-i", str(seq / "f%02d.jpg"), "-vf", f"tile=2x{len(chunk)}", "-frames:v", "1", "-q:v", "4", str(sheet)], 120)
        if sheet.exists():
            sheets.append({"sheet_file": str(sheet), "rows": [{"row": r + 1, **{k: v for k, v in c.items() if k not in ("fa", "fb")}} for r, c in enumerate(chunk)]})
    shutil.rmtree(work, ignore_errors=True)
    return ready, sheets


def check_cuts(ctx: StageCtx, shots_by_part: dict[str, list[dict]], beats_by_part: dict[str, dict]) -> tuple[list[dict], list[Any]]:
    """Claude looks at the real frames around every cut. Never blocks the build: if it fails, one info note says so."""
    svc, paths = ctx.svc, ctx.paths
    out_dir = paths.sequence_review.parent / "cuts"
    out_dir.mkdir(parents=True, exist_ok=True)
    found: list[dict] = []
    results: list[Any] = []
    sheets_all: list[dict] = []
    for pid_, shots in shots_by_part.items():
        _, sheets = build_cut_sheets(pid_, shots, out_dir, beats_by_part[pid_])
        sheets_all += sheets
    if not sheets_all:
        return found, results
    expected = {r["cut_id"]: r for s in sheets_all for r in s["rows"]}
    ctx.check_cancel()
    ctx.progress(0.6, "Claude is looking at the pictures around every cut", "claude_call", {"what": "cut check"})
    prompt = common.make_prompt("sequence_review", CUT_TASK, {"sheets": sheets_all}, "visual:references/sequence-review.md", visual=True)

    def check(d: dict) -> None:
        got = [c["cut_id"] for c in d["cut_checks"]]
        if sorted(got) != sorted(expected):
            raise ValueError(f"Return exactly these cut ids once each: {sorted(expected)}. You returned: {sorted(got)}.")

    try:
        res = svc.runner.call(stage="sequence_review", prompt=prompt, schema=CUT_SCHEMA, validate=check, images_dir=out_dir, log_dir=paths.ai_calls)
    except AppError as e:
        found.append({"type": "broken_flow", "severity": "info", "part_id": None, "shot_ids": [], "source": "pictures",
                      "detail": f"The picture check of the cuts could not run ({e.code}); the cuts were not checked by looking at the frames.", "suggestion": "Run this step again."})
        return found, results
    results.append(res)
    for c in res.data["cut_checks"]:
        if c["rating"] in ("weak", "jarring"):
            r = expected[c["cut_id"]]
            found.append({"type": "broken_flow", "severity": "warn" if c["rating"] == "jarring" else "info", "part_id": c["cut_id"].rsplit("_cut", 1)[0],
                          "shot_ids": [r["from_shot"], r["to_shot"]], "source": "pictures",
                          "detail": f"Cut {r['from_shot']} -> {r['to_shot']} looks {c['rating']}: {c['reason']}",
                          "suggestion": c.get("suggestion") or "Reorder, trim, or add a bridging shot."})
    return found, results


def grammar_findings(part_id: str, shots: list[dict]) -> list[dict]:
    """Visual-grammar checks the code can prove from the plan (Stock and Own alike): look-alike neighbours, long runs of one shot size, and a close shot that opens a new subject."""
    out: list[dict] = []
    for a, b in zip(shots, shots[1:]):
        if a["media_id"] == b["media_id"] and a.get("kind") == "stock" == b.get("kind"):
            lo, hi = float(a["verified_source_in_seconds"]), float(a["verified_source_out_seconds"])
            lo2, hi2 = float(b["verified_source_in_seconds"]), float(b["verified_source_out_seconds"])
            if lo2 < hi + 0.5 and lo < hi2 + 0.5:  # overlapping or within half a second of each other
                out.append({"type": "repeated_shot", "severity": "warn", "part_id": part_id, "shot_ids": [a["shot_id"], b["shot_id"]],
                            "detail": f"Two neighbouring Stock shots come from the same moment of {str(a.get('media_path', '')).replace(chr(92), '/').split('/')[-1]} ({lo:.1f}-{hi:.1f} s and {lo2:.1f}-{hi2:.1f} s): the cut shows almost the same picture.",
                            "suggestion": "Use a different part of the file, another file, or one longer shot."})
    run: list[dict] = []
    for s in shots + [None]:
        if s is not None and s.get("shot_type") and s["shot_type"] != "unknown" and run and run[-1]["shot_type"] == s["shot_type"]:
            run.append(s)
            continue
        if len(run) >= 4:
            out.append({"type": "broken_flow", "severity": "info", "part_id": part_id, "shot_ids": [x["shot_id"] for x in run],
                        "detail": f"{len(run)} shots in a row are all '{run[0]['shot_type']}' shots: little variety of shot size.",
                        "suggestion": "Change shot size or angle somewhere in the run, unless the repetition is deliberate (one family of one action)."})
        run = [s] if s is not None and s.get("shot_type") and s["shot_type"] != "unknown" else []
    seen: set[str] = set()
    for s in shots:  # a close or detail shot as the first picture of a subject
        subj = str(s.get("subject") or "").strip().lower()
        if subj and subj not in seen and s.get("shot_type") in ("close", "detail"):
            out.append({"type": "broken_flow", "severity": "info", "part_id": part_id, "shot_ids": [s["shot_id"]],
                        "detail": f"The first picture of '{s['subject']}' is a {s['shot_type']} shot: the subject and the place are not established before it.",
                        "suggestion": "Open with a wide or medium shot of the same subject, unless the story begins on the detail on purpose."})
        if subj:
            seen.add(subj)
    return out


def own_stock_findings(part_id: str, vp: dict, aq: dict) -> list[dict]:
    """What the plan itself proves about Own and Stock: the use of the Own files, the order suggestion, Stock that needs review, the footage still missing."""
    out: list[dict] = []
    u = vp.get("own_usage", {})
    if u and not u.get("met", True):
        out.append({"type": "own_usage", "severity": "major", "part_id": part_id, "shot_ids": [],
                    "detail": f"Own policy is 100% (whole clips, in order, in the climax): {u['own_used']} of {u['own_files']} Own files are used ({u['percent']}%). Not in the plan: " + "; ".join(f"{x['file_name']} ({x['reason']})" for x in u["unused"]),
                    "suggestion": "Decide: lengthen the climax range, raise the gap limit, check the order, or fix an unusable clip. No clip was dropped silently and none was moved or shortened to fit."})
    if aq.get("order_suggestion", "").strip():
        out.append({"type": "own_order_suggestion", "severity": "info", "part_id": part_id, "shot_ids": [], "detail": "About the order of the Own clips (not changed): " + aq["order_suggestion"].strip(),
                    "suggestion": "The order is yours to decide; the plan keeps it."})
    for cf in vp.get("conflicts", []):  # what the picture step could not place right, in its own words
        out.append({"type": cf["type"], "severity": "major" if cf["severity"] == "major" else "warn", "part_id": part_id, "shot_ids": [], "detail": cf["detail"],
                    "suggestion": "Nothing was reordered or shown early to hide it. Decide on the Own order, the climax range or the gap limit."})
    weak = [s["shot_id"] for s in vp["shots"] if s.get("kind") == "stock" and (s.get("fit") == "approximate_needs_review" or float(s.get("confidence", 1)) < 0.6)]
    if weak:
        out.append({"type": "stock_to_review", "severity": "info", "part_id": part_id, "shot_ids": weak, "detail": f"{len(weak)} Stock shot(s) are approximate or uncertain.", "suggestion": "Look at them and replace if needed."})
    missing = [u_ for u_ in vp["unfilled_slots"] if u_.get("missing_spec")]
    if missing:
        out.append({"type": "missing_footage", "severity": "info", "part_id": part_id, "shot_ids": [], "detail": f"{len(missing)} place(s) have no suitable footage and are marked MISSING_FOOTAGE ({sum(m['duration_seconds'] for m in missing):.0f} s in total).",
                    "suggestion": "Add Stock footage for them; each marker says what is needed."})
    return out


def run(ctx: StageCtx) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    film, shots_all, issues, seq_summary = [], {}, [], []
    shots_by_part: dict[str, list[dict]] = {}
    beats_by_part: dict[str, dict] = {}
    for p in parts:
        vp = common.require_json(paths.visual_plan(p.part_id), "visual plan")
        aq = common.require_json(paths.action_sequences(p.part_id), "action sequence plan")
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        beats = {b["beat_id"]: b for b in common.require_json(paths.beats(p.part_id), "story beats")["beats"]}
        shots = sorted(vp["shots"], key=lambda s: s["edited_part_start_seconds"])
        timeline = vp.get("sentence_timeline", [])
        shots_all[p.part_id] = {s["shot_id"] for s in shots}
        shots_by_part[p.part_id] = shots
        beats_by_part[p.part_id] = beats
        for f in mechanical_findings(p.part_id, shots, aq["sequences"], legacy=aq.get("mode") != "milestone2"):
            issues.append({**f, "source": "code"})
        if aq.get("mode") == "milestone2":
            for f in own_stock_findings(p.part_id, vp, aq) + grammar_findings(p.part_id, shots):
                issues.append({**f, "source": "code"})
        items: list[dict[str, Any]] = [{
            "shot_id": s["shot_id"], "start_seconds": s["edited_part_start_seconds"], "end_seconds": s["edited_part_end_seconds"], "beat_id": s["beat_id"],
            "narration": (beats[s["beat_id"]]["text"][:220] if not timeline else ""), "during_silence": bool(timeline) and not s.get("sentences"), "sentences": [{"n": t["n"], "start": t["start"], "end": t["end"], "text": t["text"][:200]} for t in timeline if t["n"] in s.get("sentences", [])],
            "kind": s.get("kind"), "shot_type": s.get("shot_type"), "sequence_id": s["sequence_id"], "phase": s["phase"], "role": s["sequence_role"], "screen_direction": s["screen_direction"],
            "energy": s["energy"], "what_happens": s["moment_description"], "match_type": s["match_type"], "continuity_with_previous": s["continuity_with_previous"],
        } for s in shots]
        items += [{"empty_slot": True, "start_seconds": u["edited_part_start_seconds"], "end_seconds": u["edited_part_end_seconds"], "beat_id": u["beat_id"], "missing_phases": u.get("missing_phases", [])}
                  for u in vp["unfilled_slots"]]
        film.append({"part_id": p.part_id, "name": p.name,
                     "sequences": [{"sequence_id": q["sequence_id"], "title": q["title"], "event_verification": q["event_verification"], "warnings": q["warnings"]} for q in aq["sequences"]],
                     "items": sorted(items, key=lambda x: x["start_seconds"]),
                     "silent_gaps": [[i["edited_start_seconds"], i["edited_end_seconds"]] for i in tl["insertions"]]})
        for q in aq["sequences"]:
            seq_summary.append({"part_id": p.part_id, "sequence_id": q["sequence_id"], "title": q["title"], "kind": q["kind"], "event_verification": q["event_verification"],
                                "shots": sum(1 for s in shots if s["sequence_id"] == q["sequence_id"]), "missing_phases": q["missing_phases"]})

    result = None
    extra_results: list[Any] = []
    verdict, summary = "good", "No shots were placed, so there is nothing to review."
    if any(shots_all.values()):
        ctx.check_cancel()
        ctx.progress(0.2, "Asking Claude to review the whole cut", "claude_call", {"what": "sequence review"})
        mech = [{k: i[k] for k in ("type", "part_id", "shot_ids", "detail")} for i in issues]
        prompt = common.make_prompt("sequence_review", TASK, {"film": film, "mechanical_findings": mech}, "visual:references/sequence-review.md", visual=True)
        every = set().union(*shots_all.values())

        def check(d: dict) -> None:
            for i in d["issues"]:
                bad = [x for x in i["shot_ids"] if x not in every]
                if bad:
                    raise ValueError(f"Unknown shot ids {bad}. Cite only shot ids that appear in `film`.")

        result = svc.runner.call(stage="sequence_review", prompt=prompt, schema=SCHEMA, validate=check, log_dir=paths.ai_calls)
        verdict, summary = result.data["verdict"], result.data["summary"]
        part_of = {sid: pid_ for pid_, ids in shots_all.items() for sid in ids}
        for i in result.data["issues"]:
            issues.append({**i, "source": "claude", "part_id": part_of[i["shot_ids"][0]] if i["shot_ids"] else None})
        cut_issues, extra_results = check_cuts(ctx, {k: v for k, v in shots_by_part.items() if v}, beats_by_part)
        issues += cut_issues

    for n, i in enumerate(issues, start=1):
        i["issue_id"] = f"r{n:03d}"
    counts = {k: sum(1 for i in issues if i["severity"] == k) for k in SEVERITY}
    if counts["major"] and verdict != "needs_work":
        verdict = "needs_work"
    elif counts["warn"] and verdict == "good":
        verdict = "acceptable"
    stamp = now_iso()
    write_json_atomic(paths.sequence_review, {
        "schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "completed", "review_state": "unreviewed", "revision": 1,
        "skill": "wildlife-visual-sequence-planner", "analysis_provenance": common.provenance(svc, "sequence_review", PROMPT_VERSION, ([result] if result else []) + extra_results),
        "verdict": verdict, "summary": summary, "counts": counts, "issues": issues, "sequences": seq_summary,
        "note": "This step only reports. Fix problems by editing in Premiere or by running the picture plan again.",
    })
    ctx.progress(1.0, "Sequence review saved", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint({"verdict": verdict, "issues": [[i["type"], i["severity"], i["shot_ids"]] for i in issues]}),
                        summary={"verdict": verdict, **counts, "cost_usd": round((result.cost_usd if result else 0.0) + sum(r.cost_usd for r in extra_results), 4)})
