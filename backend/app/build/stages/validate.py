"""Stage 8: the global validation gate (skill step 12). It only reads saved artifacts and re-derives every invariant."""
from pathlib import Path

from app.build import scheduler, voice_check
from app.build.pipeline import StageCtx, StageOutcome
from app.build.stages import common
from app.build.store import fingerprint, read_optional
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

VALIDATE_VERSION = 5
EPS = 0.01


def own_input(svc, project_id: str) -> dict:
    return {"validate": VALIDATE_VERSION, "rule": common.build_settings(svc, project_id)}


def has_output(svc, project_id: str) -> bool:
    return svc.paths(project_id).review_report.exists()


def output(svc, project_id: str) -> dict:
    return {"report": read_optional(svc.paths(project_id).review_report)}


def _check(checks: list, cid: str, ok: bool, detail: str, warn: bool = False) -> None:
    checks.append({"id": cid, "status": "pass" if ok else ("warn" if warn else "fail"), "detail": detail})


def run(ctx: StageCtx) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    cfg = common.build_settings(svc, pid)
    checks: list[dict] = []
    master = common.require_json(paths.master_editing_plan, "master editing plan")
    master_voice = common.require_json(paths.master_voice_timeline, "master voice timeline")

    total_added = 0.0
    for p in parts:
        ctx.check_cancel()
        tr, al = common.transcript(paths, p.part_id), common.alignment(paths, p.part_id)
        plan = common.require_json(paths.pacing_plan(p.part_id), "pacing plan")
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        vp = common.require_json(paths.visual_plan(p.part_id), "visual plan")
        fa = common.require_json(paths.footage_analysis(p.part_id), "footage analysis")
        label = f"Part {p.index + 1}"

        words = tr["words"]
        mono = all(words[i]["start_seconds"] >= words[i - 1]["start_seconds"] for i in range(1, len(words)))
        _check(checks, f"transcript_{p.part_id}", bool(words) and mono and al["timing_problem_count"] == 0, f"{label}: {len(words)} words, timing anomalies: {al['timing_problem_count']}", warn=bool(words) and mono)

        sched = read_optional(paths.gap_schedule(p.part_id)) or {"decisions": []}
        decided = {d["gap_id"]: d for d in sched["decisions"]}  # gaps the scheduler decided in the picture step (a hold that grew)
        gid_of = {x["pause_id"]: x["gap_id"] for x in plan["pauses"]}
        final = {}  # gap_id -> silence actually inserted in the rendered voice
        for a in tl["anchors"]:
            final[a.get("gap_id") or gid_of.get(a["pause_id"])] = a["pause_seconds"]
        added = sum(a["pause_seconds"] for a in tl["anchors"])
        total_added += added
        _check(checks, f"pause_arithmetic_{p.part_id}", abs(tl["edited_duration_seconds"] - (tl["source_duration_seconds"] + added)) < 0.01 and abs(tl["added_seconds"] - added) < 0.01,
               f"{label}: edited {tl['edited_duration_seconds']:.2f}s = source {tl['source_duration_seconds']:.2f}s + pauses {added:.2f}s")
        gap_ids = {g["gap_id"] for g in al["gaps"] if g["silence_confirmed"]}
        bad = [a["pause_id"] for a in tl["anchors"] if (a.get("gap_id") or gid_of.get(a["pause_id"])) not in gap_ids or a["pause_seconds"] < 0 or not (0 < a["anchor_source_seconds"] < tl["source_duration_seconds"])]
        _check(checks, f"pause_anchors_{p.part_id}", not bad, f"{label}: every pause sits in a silence-confirmed gap" if not bad else f"{label}: unsafe pauses {bad}")

        # the user's rule: 5.5 s between sentences; only the boundaries Claude grouped may be shorter, and none may be longer
        limit = cfg["sentence_gap_seconds"]
        grouped = {g["gap_id"]: g for g in plan.get("grouped_boundaries", [])}
        by_gap = {x["gap_id"]: x for x in plan["pauses"]}
        wrong, n_full = [], 0
        for g in al["gaps"]:
            if not (g["sentence_end"] and g["silence_confirmed"]):
                continue
            hold = decided.get(g["gap_id"])
            pause = by_gap.get(g["gap_id"])
            planned = g["existing_gap_seconds"] + (pause["additional_pause_seconds"] if pause else 0.0)
            total = g["existing_gap_seconds"] + final.get(g["gap_id"], 0.0)  # what the rendered voice really has
            if hold is None and abs(total - planned) > 0.01:
                wrong.append(f"{g['gap_id']} is {total:.2f}s in the rendered voice but the pacing plan says {planned:.2f}s")
                continue
            if hold is not None:  # decided by the scheduler: at least the user's rule, exactly what it wrote, never above the limit it was given
                if abs(total - hold["final_gap_seconds"]) > 0.01 or total < limit - 0.01 or total > sched.get("config", {}).get("action_hold_max_seconds", 30.0) + 0.01:
                    wrong.append(f"{g['gap_id']} (action hold) is {total:.2f}s, the scheduler decided {hold['final_gap_seconds']:.2f}s")
                continue
            if g["gap_id"] in grouped:
                if total > limit + 0.01:
                    wrong.append(f"{g['gap_id']} grouped but {total:.2f}s")
            else:
                n_full += 1
                if g["existing_gap_seconds"] < limit and abs(total - limit) > 0.01:
                    wrong.append(f"{g['gap_id']} is {total:.2f}s, not {limit}s")
        _check(checks, f"sentence_gap_rule_{p.part_id}", not wrong,
               f"{label}: {n_full} sentence boundaries keep the {limit}s gap, {len(grouped)} supporting-sentence boundaries are shorter" if not wrong else f"{label}: " + "; ".join(wrong[:5]))
        unsafe = [n for n in plan.get("validation_notes", []) if n.get("type") == "unsafe_sentence_boundary"]
        if unsafe:
            _check(checks, f"sentence_gap_unsafe_{p.part_id}", False, f"{label}: {len(unsafe)} sentence boundaries have no clear silence, so the {limit}s gap could not be inserted there", warn=True)

        report = voice_check.check_rendered_voice(tl, al["speech_intervals"], vp.get("fps", scheduler.Config().fps), cfg.get("frame_tolerance", 1.0))
        _check(checks, f"voice_integrity_{p.part_id}", report["verdict"] == "pass",
               f"{label}: every spoken stretch keeps its content, order, length and position ({report['speech_stretches']} stretches)" if report["verdict"] == "pass"
               else f"{label}: " + "; ".join(f["detail"] for f in report["findings"][:3]))
        ver = tl.get("verification", {})
        wav_ok = Path(tl.get("rendered_file", "")).is_file()
        _check(checks, f"voice_render_{p.part_id}", wav_ok and ver.get("duration_matches") and ver.get("narration_bit_exact"), f"{label}: edited WAV exists, correct length, narration unchanged")
        ms = tl["speech_mappings"]
        ordered = all(ms[i]["edited_start_seconds"] >= ms[i - 1]["edited_end_seconds"] - 0.002 for i in range(1, len(ms)))
        same_len = all(abs((m["edited_end_seconds"] - m["edited_start_seconds"]) - (m["source_end_seconds"] - m["source_start_seconds"])) < 0.002 for m in ms)
        _check(checks, f"speech_mapping_{p.part_id}", ordered and same_len, f"{label}: speech keeps its order and its duration after the edit")

        clips = {c["clip_id"]: c for c in fa["clips"]}
        shots = sorted(vp["shots"], key=lambda s: s["edited_part_start_seconds"])
        problems = []
        for s in shots:
            c = clips.get(s["media_id"])
            if c is None or not Path(c["path"]).is_file():
                problems.append(f"{s['shot_id']}: media missing")
            elif not (0 <= s["verified_source_in_seconds"] < s["verified_source_out_seconds"] <= c["duration_seconds"] + 0.05):
                problems.append(f"{s['shot_id']}: range outside the clip")
        for a, b in zip(shots, shots[1:]):
            if b["edited_part_start_seconds"] < a["edited_part_end_seconds"] - 0.001:
                problems.append(f"{a['shot_id']} overlaps {b['shot_id']}")
        used: set[str] = set()
        for s in shots:
            if s.get("kind", "own") != "own":  # Stock may be used for several shots; a legacy shot has no kind and keeps the one-use rule
                continue
            if s["media_id"] in used:
                problems.append(f"{s['shot_id']} uses a clip that another shot already uses")
            used.add(s["media_id"])
        _check(checks, f"shots_{p.part_id}", not problems, f"{label}: {len(shots)} shots, all real, inside their clips, no overlap, every clip used once" if not problems else f"{label}: " + "; ".join(problems[:5]))

        if vp.get("mode") == "milestone2":
            aq = common.require_json(paths.action_sequences(p.part_id), "action sequence plan")
            z = vp["climax_zone"]
            own = [s for s in shots if s.get("kind") == "own"]
            outside = [s["shot_id"] for s in own if s["edited_part_start_seconds"] < z["start"] - 0.001 or s["edited_part_end_seconds"] > z["end"] + 0.05]
            _check(checks, f"own_inside_climax_{p.part_id}", not outside, (f"{label}: no climax, no Own clips (Stock only)" if z.get("sentences") is None else f"{label}: every Own clip lies inside the climax ({z['start']:.1f}-{z['end']:.1f} s)") if not outside else f"{label}: Own outside the climax: {outside[:5]}")
            names = {o: n for o, n in aq.get("own_input_order", [])}
            orders = [s.get("own_order") for s in sorted(own, key=lambda s: s["edited_part_start_seconds"])]
            wrong = [s["shot_id"] for s in own if names.get(s.get("own_order")) != s["media_path"].replace(chr(92), "/").split("/")[-1]]
            ordered = orders == sorted(orders) and len(set(orders)) == len(orders) and not wrong
            _check(checks, f"own_order_{p.part_id}", ordered, f"{label}: the {len(own)} Own clips keep the order they were given" if ordered else f"{label}: the Own order differs from the input order ({orders}; mismatched {wrong[:3]})")
            al = vp.get("own_alignment", [])
            fr = 1.0 / vp.get("fps", scheduler.Config().fps)
            early = [x["order"] for x in al if x["start_seconds"] < x["anchor_start_seconds"] - fr - EPS]
            _check(checks, f"own_at_narration_{p.part_id}", not early, f"{label}: no Own clip starts before the sentence it illustrates" if not early else f"{label}: Own clips shown before their sentence: {early[:5]}")
            after = [f"{x['order']} (sentence {x['anchor_sentence']}, {x['late_seconds']:.1f} s late)" for x in al if x["starts_after_its_sentence_ended"]]
            if after:
                _check(checks, f"own_after_sentence_{p.part_id}", False, f"{label}: Own clips that start only after their sentence ended: {', '.join(after[:5])}", warn=True)
            n_rep, n_clips = len(vp.get("footage_report", [])), len(fa["clips"])
            _check(checks, f"footage_report_{p.part_id}", n_rep == n_clips, f"{label}: every footage file is accounted for ({n_rep})" if n_rep == n_clips else f"{label}: the footage list has {n_rep} of {n_clips} files")
            kinds = {c["clip_id"]: c.get("kind") for c in fa["clips"]}
            badkind = [s["shot_id"] for s in shots if kinds.get(s["media_id"]) != s.get("kind")]
            _check(checks, f"source_kind_{p.part_id}", not badkind, f"{label}: every shot comes from a source labelled as it is used" if not badkind else f"{label}: wrong source label: {badkind[:5]}")
            u = vp["own_usage"]
            if not u["met"]:
                _check(checks, f"own_usage_{p.part_id}", False, f"{label}: {u['own_used']} of {u['own_files']} Own files used ({u['percent']}%; policy is 100%, whole clips in order); not in the plan: "
                       + "; ".join(f"{x['file_name']} ({x['reason']})" for x in u["unused"][:6]), warn=True)
        fps = vp.get("fps", scheduler.Config().fps)
        off = scheduler.check_frames([(f"{s['shot_id']} {k}", s[f"edited_part_{k}_seconds"]) for s in shots for k in ("start", "end")], fps, cfg.get("frame_tolerance", 1.0))
        _check(checks, f"timestamps_frames_{p.part_id}", not off, f"{label}: every shot starts and ends within {cfg.get('frame_tolerance', 1.0):g} frame of the {fps:g} fps grid" if not off else f"{label}: off the frame grid: " + "; ".join(f"{o['label']} ({o['error_frames']} frames)" for o in off[:3]))
        approvals = [d for d in sched["decisions"] if d["needs_approval"]]
        if approvals:
            _check(checks, f"gap_needs_approval_{p.part_id}", False, f"{label}: {len(approvals)} action gaps would need more than the allowed maximum; they are capped and wait for the user's approval", warn=True)

        covered = sum(s["edited_part_end_seconds"] - s["edited_part_start_seconds"] for s in shots) + sum(u["duration_seconds"] for u in vp["unfilled_slots"])
        tolerance = 0.05 * max(1, len(vp["shots"]) + len(vp["unfilled_slots"]))
        _check(checks, f"coverage_{p.part_id}", abs(covered - tl["edited_duration_seconds"]) <= tolerance,
               f"{label}: every moment is a shot or an explicit empty slot ({covered:.2f}s of {tl['edited_duration_seconds']:.2f}s)")

    _check(checks, "added_time", total_added >= 0, f"Narration-free time added by the sentence rule: {total_added:.1f}s")
    review = read_optional(paths.sequence_review)
    if review is None:
        _check(checks, "sequence_review", False, "The sequence review has not been run.")
    else:
        c = review["counts"]
        _check(checks, "sequence_review", c["major"] == 0 and c["warn"] == 0, f"Sequence review: {review['verdict']} ({c['major']} major, {c['warn']} warnings, {c['info']} notes). The cut is not changed by this review.", warn=True)
    cursor, offsets_ok = 0.0, True
    for mp, p in zip(master_voice["parts"], parts):
        offsets_ok &= abs(mp["global_start_seconds"] - cursor) < 0.01
        cursor += mp["edited_part_duration_seconds"] + cfg["inter_part_gap_seconds"]
    _check(checks, "global_offsets", offsets_ok and abs(master["total_duration_seconds"] - master_voice["total_duration_seconds"]) < 0.01, "Part offsets are the running total of edited lengths")
    _check(checks, "cross_part_continuity", len(parts) < 2, "Continuity between the last shot of a part and the first of the next is not analysed in this version." if len(parts) >= 2 else "Single part: nothing to bridge.", warn=True)

    failed = [c for c in checks if c["status"] == "fail"]
    stamp = now_iso()
    write_json_atomic(paths.review_report, {
        "schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "failed" if failed else "completed", "review_state": "unreviewed", "revision": 1,
        "summary": {"passed": sum(c["status"] == "pass" for c in checks), "warnings": sum(c["status"] == "warn" for c in checks), "failed": len(failed)}, "checks": checks,
        "totals": master.get("totals", {}),
    })
    if failed:
        raise AppError("validation_failed", f"{len(failed)} validation checks failed.", 422, {"failed": [{"id": c["id"], "detail": c["detail"]} for c in failed]})
    ctx.progress(1.0, "Validation passed", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint({"checks": [[c["id"], c["status"]] for c in checks], "plan": master.get("totals")}),
                        summary={"passed": sum(c["status"] == "pass" for c in checks), "warnings": sum(c["status"] == "warn" for c in checks)})
