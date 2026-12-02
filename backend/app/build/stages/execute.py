"""Stage 10: build the timeline in Premiere Pro (skill step 13, after approval).

The panel inside Premiere does the work through ExtendScript. A new sequence is created every time (named with the
date), so nothing the user already edited is overwritten. Premiere's own answer is checked against the plan: if it
placed fewer clips than planned, the stage fails instead of claiming success.
"""
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from app.build import scheduler, voice_check
from app.build.pipeline import StageCtx, StageOutcome
from app.build.stages import common
from app.build.store import fingerprint, read_optional
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

EXECUTE_VERSION = 1
DEFAULT_FPS = 24.0
BIN_NAME = "ANM Auto Edit"
MARKER_PAUSE, MARKER_EMPTY = 4, 1  # Premiere marker colour indexes (4 = blue-ish, 1 = red)


def own_input(svc, project_id: str) -> dict:
    return {"execute": EXECUTE_VERSION}


def has_output(svc, project_id: str) -> bool:
    return svc.paths(project_id).execution.exists()


def output(svc, project_id: str) -> dict:
    return {"execution": read_optional(svc.paths(project_id).execution)}


def build_payload(svc, project_id: str) -> dict[str, Any]:
    paths = svc.paths(project_id)
    plan = common.require_json(paths.approved / "master_editing_plan.json", "approved plan")
    master = common.require_json(paths.approved / "master_voice_timeline.json", "approved voice timeline")
    project_name = svc.projects.get(project_id).project.name
    voices = [{"part_id": mp["part_id"], "path": str(paths.edited_voice(mp["part_id"])), "global_start_seconds": mp["global_start_seconds"],
               "duration_seconds": mp["edited_part_duration_seconds"]} for mp in master["parts"]]
    shots = [{"shot_id": s["shot_id"], "path": s["media_path"], "source_in_seconds": s["verified_source_in_seconds"], "source_out_seconds": s["verified_source_out_seconds"],
              "start_seconds": s["project_start_seconds"], "end_seconds": s["project_end_seconds"]} for s in sorted(plan["shots"], key=lambda x: x["project_start_seconds"])]
    markers = []
    for u in plan["unfilled_slots"]:
        spec = u.get("missing_spec")
        if spec:  # milestone 2: say what footage to look for
            what = "; ".join(f"{k}: {spec[k]}" for k in ("subject", "scene_type", "action", "setting") if spec.get(k))
            markers.append({"time_seconds": u["project_start_seconds"], "duration_seconds": u["duration_seconds"], "name": "MISSING_FOOTAGE", "color": MARKER_EMPTY,
                            "comment": f"{what or u['desired_visual']}; needed: {spec.get('needed_seconds', u['duration_seconds'])} s (beat {u['beat_id']})"})
        else:
            markers.append({"time_seconds": u["project_start_seconds"], "duration_seconds": u["duration_seconds"], "name": "EMPTY - add footage", "color": MARKER_EMPTY,
                            "comment": f"{u['desired_visual']} (beat {u['beat_id']})"})
    markers += [{"time_seconds": s["project_start_seconds"], "duration_seconds": round(s["project_end_seconds"] - s["project_start_seconds"], 3), "name": "REVIEW - approximate Stock", "color": MARKER_PAUSE,
                 "comment": s.get("continuity_notes", "")} for s in plan["shots"] if s.get("fit") == "approximate_needs_review"]
    markers += [{"time_seconds": x["project_start_seconds"], "duration_seconds": round(x["project_end_seconds"] - x["project_start_seconds"], 3), "name": "Narration pause",
                 "color": MARKER_PAUSE, "comment": x["pause_id"]} for x in plan["pauses"]]
    return {
        "sequence_name": f"{project_name} - {datetime.now().strftime('%Y%m%d-%H%M')}", "bin": BIN_NAME, "voices": voices, "shots": shots,
        "markers": sorted(markers, key=lambda m: m["time_seconds"]), "keep_clip_audio": False,
    }


def _norm(p: str) -> str:
    return str(p).replace("\\", "/").lower()


def _file_fp(path: str) -> dict | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def changed_media(paths, media: list[str]) -> list[str]:
    """Media files that changed on disk since the last successful build (known before, different now). A file the registry has never seen is NOT listed:
    Premiere may already hold it from an earlier session, and only a known change justifies refreshing or importing it again."""
    known = (read_optional(paths.media_registry) or {}).get("files", {})
    return [m for m in media if _norm(m) in known and known[_norm(m)] != _file_fp(m)]


def remember_media(paths, media: list[str]) -> None:
    reg = read_optional(paths.media_registry) or {"schema_version": 1, "files": {}}
    for m in media:
        if (fp := _file_fp(m)) is not None:
            reg["files"][_norm(m)] = fp
    reg["updated_at"] = now_iso()
    write_json_atomic(paths.media_registry, reg)


def log_build(paths, entry: dict) -> None:
    """One JSON line per build attempt (success or failure), never rewritten."""
    paths.build_log.parent.mkdir(parents=True, exist_ok=True)
    n = 1 + (sum(1 for _ in open(paths.build_log, encoding="utf8")) if paths.build_log.exists() else 0)
    with open(paths.build_log, "a", encoding="utf8") as f:
        f.write(json.dumps({"attempt": n, **entry}, ensure_ascii=False) + "\n")


def pre_build_checks(svc, pid: str, paths, payload: dict) -> dict:
    """The mandatory checks before anything is built: the approved voice still carries the whole narration (every sample compared with the source), the
    voice lengths in the payload are the rendered ones, and the sequence positions are the plan's. Any failure stops the build."""
    plan = common.require_json(paths.approved / "master_editing_plan.json", "approved plan")
    master = common.require_json(paths.approved / "master_voice_timeline.json", "approved voice timeline")
    cfg = common.build_settings(svc, pid)
    reports, problems = {}, []
    for mp in master["parts"]:
        tl = common.require_json(paths.voice_timeline(mp["part_id"]), "voice timeline")
        fps = plan_fps(paths, plan, mp["part_id"])
        rep = voice_check.check_rendered_voice(tl, common.alignment(paths, mp["part_id"])["speech_intervals"], fps, cfg["frame_tolerance"], deep=True)
        reports[mp["part_id"]] = {"verdict": rep["verdict"], "speech_stretches": rep["speech_stretches"]}
        if rep["verdict"] != "pass":
            problems += [f"part {mp['part_id']}: {f['detail']}" for f in rep["findings"]]
        if abs(tl["edited_duration_seconds"] - mp["edited_part_duration_seconds"]) > 1.0 / fps:
            problems.append(f"part {mp['part_id']}: the rendered voice is {tl['edited_duration_seconds']:.3f} s but the approved plan says {mp['edited_part_duration_seconds']:.3f} s")
    for v in payload["voices"]:
        if not Path(v["path"]).is_file():
            problems.append(f"the voice file is missing: {v['path']}")
    if problems:
        raise AppError("voice_check_failed", "The build was stopped: " + "; ".join(problems[:3]), 422, {"problems": problems, "reports": reports})
    return reports


def plan_fps(paths, plan: dict, part_id: str) -> float:
    """The frame rate of a part's sequence: from the plan when it has one (plans made by the scheduler), otherwise from the part's footage (the most common
    clip rate, which is what Premiere gives a sequence made from the first clip), otherwise the default. Old projects have no `fps` in their plan."""
    fps = (plan.get("fps") or {}).get(part_id)
    if fps:
        return float(fps)
    fa = read_optional(paths.footage_analysis(part_id)) or {"clips": []}
    rates = [round(float(c["fps"]), 3) for c in fa["clips"] if c.get("fps") and c.get("status") == "analyzed"]
    return max(set(rates), key=rates.count) if rates else DEFAULT_FPS


def verify_positions(payload: dict, result: dict, fps: float, tolerance: float) -> dict | None:
    """What Premiere placed against what the plan says, in frames. None when this panel version does not report positions."""
    if "video_positions" not in result or "audio_positions" not in result:
        return None
    shots = sorted(payload["shots"], key=lambda s: s["start_seconds"])
    planned = [(f"{s['shot_id']} start", s["start_seconds"]) for s in shots] + [(f"{s['shot_id']} end", s["end_seconds"]) for s in shots]
    vid = sorted(result["video_positions"], key=lambda x: x["start"])
    actual = [x["start"] for x in vid] + [x["end"] for x in vid]
    voices = sorted(payload["voices"], key=lambda v: v["global_start_seconds"])
    planned += [(f"voice {v['part_id']} start", v["global_start_seconds"]) for v in voices]
    actual += [x["start"] for x in sorted(result["audio_positions"], key=lambda x: x["start"])]
    return scheduler.compare_timestamps(planned, actual, fps, tolerance)


def run(ctx: StageCtx) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    entry: dict[str, Any] = {"started_at": now_iso(), "ok": False, "project_id": pid}
    try:
        return _run(ctx, entry)
    except Exception as e:  # logged with the error text exactly as raised, then raised again
        entry.update({"ok": False, "finished_at": now_iso(), "error": {"type": type(e).__name__, "code": getattr(e, "code", None), "message": getattr(e, "message", None) or str(e),
                                                                           "details": getattr(e, "details", None)}})
        log_build(paths, entry)
        raise


def _run(ctx: StageCtx, entry: dict) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    payload = build_payload(svc, pid)
    entry["sequence_name"] = payload["sequence_name"]
    ctx.check_cancel()
    ctx.progress(0.02, "Checking the voice before building", "voice_check", {})
    entry["voice_check"] = pre_build_checks(svc, pid, paths, payload)  # raises (and nothing is built) when the narration is not intact
    media = sorted({v["path"] for v in payload["voices"]} | {s["path"] for s in payload["shots"]})
    payload["changed"] = changed_media(paths, media)
    ctx.check_cancel()
    ctx.progress(0.05, "Opening the project in Premiere", "premiere_open", {})
    opened = svc.run_async(svc.linker.save_and_open(pid), timeout=240)  # starts Premiere if needed; refuses to touch unsaved work
    ctx.check_cancel()
    ctx.progress(0.35, "Building the sequence in Premiere", "premiere_build", {"clips": len(payload["shots"])})
    result = svc.run_async(svc.bridge.request("buildSequence", payload, timeout=900.0), timeout=960)
    entry["prproj_path"] = opened.get("prproj_path")

    expected_clips, expected_voices = len(payload["shots"]), len(payload["voices"])
    if int(result.get("clips_placed", -1)) != expected_clips or int(result.get("voices_placed", -1)) != expected_voices:
        raise AppError("premiere_incomplete", f"Premiere placed {result.get('clips_placed')}/{expected_clips} clips and {result.get('voices_placed')}/{expected_voices} voice tracks.", 502,
                       {"result": result})
    remember_media(paths, media)  # the files are now in the Premiere project, whatever the checks below say
    plan = common.require_json(paths.approved / "master_editing_plan.json", "approved plan")
    fps = plan_fps(paths, plan, plan["parts"][0]["part_id"])  # the sequence takes the frame rate of the first part's footage
    pos = verify_positions(payload, result, fps, common.build_settings(svc, pid)["frame_tolerance"])
    if pos is None:  # Premiere did not say where it placed things: that is NOT a verified build, so it is never reported as a success
        msg = (f"The sequence \"{payload['sequence_name']}\" was built ({result.get('clips_placed')} clips, {result.get('voices_placed')} voice tracks) but Premiere did not report where it "
               "placed them, so the timestamps could not be verified. Close and reopen Premiere so the ANM panel updates, check the sequence by hand, and run this step again if needed.")
        entry["status"] = "built_unverified"
        write_json_atomic(paths.execution, {"schema_version": 1, "project_id": pid, "executed_at": now_iso(), "status": "built_unverified", "prproj_path": opened.get("prproj_path"),
                                            "sequence_name": payload["sequence_name"], "clips_placed": result.get("clips_placed"), "voices_placed": result.get("voices_placed"),
                                            "markers_added": result.get("markers_added", 0), "warnings": result.get("warnings", []), "media_imported": result.get("imported"),
                                            "media_reused": result.get("reused"), "media_refreshed": result.get("refreshed"), "timestamp_check": {"ok": None, "reason": "premiere_reported_no_positions"}})
        raise AppError("timestamp_unverified", msg, 502, {"sequence_name": payload["sequence_name"], "result_keys": sorted(result)})
    if not pos["ok"]:
        entry["status"] = "built_with_drift"
        raise AppError("timestamp_drift", f"Premiere placed {len(pos['drifts'])} items more than one frame away from the plan (first: {pos['drifts'][0]['label']} by {pos['drifts'][0]['error_frames']} frames).", 502,
                       {"drifts": pos["drifts"][:10], "fps": fps})
    record = {"schema_version": 1, "project_id": pid, "executed_at": now_iso(), "status": "completed", "prproj_path": opened.get("prproj_path"), "sequence_name": payload["sequence_name"],
              "clips_placed": result["clips_placed"], "voices_placed": result["voices_placed"], "markers_added": result.get("markers_added", 0), "warnings": result.get("warnings", []),
              "media_imported": result.get("imported"), "media_reused": result.get("reused"), "media_refreshed": result.get("refreshed"),
              "timestamp_check": {"fps": fps, "ok": pos["ok"], "max_error_frames": pos["max_error_frames"]}}
    write_json_atomic(paths.execution, record)
    entry.update({"ok": True, "finished_at": now_iso(), "clips_placed": record["clips_placed"], "voices_placed": record["voices_placed"], "markers_added": record["markers_added"],
                  "media_imported": record["media_imported"], "media_reused": record["media_reused"], "media_refreshed": record["media_refreshed"], "warnings": record["warnings"],
                  "timestamp_check": record["timestamp_check"]})
    log_build(paths, entry)
    ctx.progress(1.0, "Timeline built in Premiere", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint({"seq": payload["sequence_name"], "clips": expected_clips}), summary={k: record[k] for k in ("sequence_name", "clips_placed", "voices_placed", "markers_added")})
