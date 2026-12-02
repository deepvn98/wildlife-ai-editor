"""Stage 10: build the timeline in Premiere Pro (skill step 13, after approval).

The panel inside Premiere does the work through ExtendScript. A new sequence is created every time (named with the
date), so nothing the user already edited is overwritten. Premiere's own answer is checked against the plan: if it
placed fewer clips than planned, the stage fails instead of claiming success.
"""
import json
import math
import os
import re
import shutil
import subprocess
from collections import Counter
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

EXECUTE_VERSION = 2
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DEFAULT_FPS = 24.0
BIN_NAME = "ANM Auto Edit"
MARKER_PAUSE, MARKER_EMPTY = 4, 1  # Premiere marker colour indexes (4 = blue-ish, 1 = red)


def own_input(svc, project_id: str) -> dict:
    return {"execute": EXECUTE_VERSION}


def has_output(svc, project_id: str) -> bool:
    return svc.paths(project_id).execution.exists()


def output(svc, project_id: str) -> dict:
    return {"execution": read_optional(svc.paths(project_id).execution)}


def source_out_on_grid(out: float, src_fps: float | None, duration: float | None) -> float:
    """Premiere cuts a clip's Out point on the frame grid of the SOURCE file and rounds it down. An Out point in the middle of a source frame (a 23.976 or 25 fps clip
    in a 30 fps sequence, or an Own clip's length rounded to the millisecond) therefore loses one or two sequence frames at the end of the shot. The Out point is given on the
    next source frame, a quarter of a frame past it so the rounding of ticks cannot drop a frame, and never beyond the clip."""
    if not src_fps or src_fps <= 0:
        return out
    grid = (math.ceil(out * src_fps - 1e-3) + 0.25) / src_fps
    if duration:
        grid = min(grid, duration + 0.001)  # the analysed duration is rounded to the millisecond
    return round(max(out, grid), 6)


def fill_percent(cw: int | None, ch: int | None, sw: int | None, sh: int | None) -> float | None:
    """The one scale (percent) that makes a picture of cw x ch cover a frame of sw x sh without distorting it: the excess is cropped by the frame."""
    if not (cw and ch and sw and sh):
        return None
    return round(max(sw / cw, sh / ch) * 100, 3)


def clip_meta(paths, plan: dict) -> dict:
    """(part_id, media_id) -> width, height, fps, duration of the footage file, from the footage analysis."""
    out: dict = {}
    for part in plan.get("parts", []):
        fa = read_optional(paths.footage_analysis(part["part_id"])) or {"clips": []}
        for c in fa["clips"]:
            out[(part["part_id"], c["clip_id"])] = {"width": c.get("width"), "height": c.get("height"), "fps": c.get("fps"), "duration": c.get("duration_seconds")}
    return out


def choose_sequence(shots: list[dict], fps: float) -> dict:
    """The clip the new sequence is made from (Premiere gives the sequence that clip's frame rate and size): the first shot whose clip has the plan's frame rate and the most
    common picture size among those, so the sequence has the rate the plan was timed on."""
    cands = [s for s in shots if s.get("fps") and abs(float(s["fps"]) - fps) < 0.02 and s.get("width") and s.get("height")] or [s for s in shots if s.get("width") and s.get("height")]
    if not cands:
        return {"fps": fps}
    size = Counter((s["width"], s["height"]) for s in cands).most_common(1)[0][0]
    seed = next(s for s in cands if (s["width"], s["height"]) == size)
    return {"fps": fps, "width": size[0], "height": size[1], "seed_path": seed["path"]}


def build_payload(svc, project_id: str) -> dict[str, Any]:
    paths = svc.paths(project_id)
    plan = common.require_json(paths.approved / "master_editing_plan.json", "approved plan")
    master = common.require_json(paths.approved / "master_voice_timeline.json", "approved voice timeline")
    project_name = svc.projects.get(project_id).project.name
    voices = [{"part_id": mp["part_id"], "path": str(paths.edited_voice(mp["part_id"])), "global_start_seconds": mp["global_start_seconds"],
               "duration_seconds": mp["edited_part_duration_seconds"]} for mp in master["parts"]]
    meta = clip_meta(paths, plan)
    shots = []
    for s in sorted(plan["shots"], key=lambda x: x["project_start_seconds"]):
        m = meta.get((s["part_id"], s["media_id"]), {})
        shots.append({"shot_id": s["shot_id"], "path": s["media_path"], "source_in_seconds": s["verified_source_in_seconds"],
                      "source_out_seconds": source_out_on_grid(s["verified_source_out_seconds"], m.get("fps"), m.get("duration")), "planned_source_out_seconds": s["verified_source_out_seconds"],
                      "start_seconds": s["project_start_seconds"], "end_seconds": s["project_end_seconds"], "width": m.get("width"), "height": m.get("height"), "fps": m.get("fps")})
    sequence = choose_sequence(shots, plan_fps(paths, plan, plan["parts"][0]["part_id"]) if plan.get("parts") else DEFAULT_FPS)
    for sh in shots:
        sh["scale_percent"] = fill_percent(sh["width"], sh["height"], sequence.get("width"), sequence.get("height"))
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
        "markers": sorted(markers, key=lambda m: m["time_seconds"]), "keep_clip_audio": False, "sequence": sequence,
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


def _on_grid(t: float, fps: float) -> float:
    """A planned time is stored rounded to 4 decimals; when it is (to within a hundredth of a frame) a frame boundary, compare against the boundary itself, so the
    rounding of the stored number is not counted as a frame of error. A real difference is never hidden."""
    f = t * fps
    return round(f) / fps if abs(f - round(f)) < 0.01 else t


def explain_drifts(drifts: list[dict], payload: dict, fps: float) -> list[dict]:
    """Which item is off, by how many frames, and the most likely cause, from what the plan says about it."""
    by_id = {s["shot_id"]: s for s in payload["shots"]}
    out = []
    for d in drifts:
        label = d["label"]
        sid, _, edge = label.rpartition(" ")
        shot = by_id.get(sid)
        sign = "early" if d["actual"] < d["planned"] else "late"
        item = {**d, "frames_off": round((d["actual"] - d["planned"]) * fps, 2), "direction": sign, "item": sid or label, "edge": edge}
        if shot and shot.get("fps") and abs(float(shot["fps"]) - fps) > 0.02:
            item["cause"] = (f"The source file runs at {float(shot['fps']):g} fps and the sequence at {fps:g}: Premiere trims the Out point on the source's own frame grid, so the shot ends "
                             f"{sign} by part of a source frame that rounds to {abs(item['frames_off']):.0f} sequence frame(s).")
        elif shot and edge == "end":
            item["cause"] = f"The shot's Out point ({shot['source_out_seconds']} s in the file) was rounded to a frame earlier than planned by Premiere; the planned end is {d['planned']} s."
        else:
            item["cause"] = "Premiere placed this item away from the planned time (frame rate or time base of the sequence differs from the plan)."
        out.append(item)
    return out


def detect_bars(path: str, width: int | None, height: int | None) -> dict | None:
    """Black bars that are PART OF THE PICTURE of the file (a letterboxed export), found with ffmpeg's cropdetect on up to three frames. None when there are none or ffmpeg
    cannot tell. This is reported, never corrected: it is different from a clip that is only small in the frame (which the scale fixes)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not width or not height:
        return None
    try:
        proc = subprocess.run([ffmpeg, "-hide_banner", "-an", "-sn", "-i", path, "-t", "3", "-vf", "fps=1,cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"],
                              capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    crops = [tuple(int(x) for x in m) for m in re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", proc.stderr)]
    if not crops:
        return None
    w = max(c[0] for c in crops)
    h = max(c[1] for c in crops)
    x = min(c[2] for c in crops)
    y = min(c[3] for c in crops)
    left, top, right, bottom = x, y, max(0, width - w - x), max(0, height - h - y)
    if (left + right) < 0.03 * width and (top + bottom) < 0.03 * height:
        return None
    return {"left": left, "right": right, "top": top, "bottom": bottom, "picture": f"{w}x{h}"}


def footage_notes(paths, payload: dict) -> list[dict]:
    """One note per footage file that has black bars inside the picture itself, so they are not mistaken for a scale problem."""
    notes, seen = [], set()
    cache = read_optional(paths.root / "premiere" / "bars_cache.json") or {"files": {}}
    changed = False
    for s in payload["shots"]:
        if s["path"] in seen:
            continue
        seen.add(s["path"])
        fp = _file_fp(s["path"])
        hit = cache["files"].get(_norm(s["path"]))
        if hit is not None and fp is not None and hit.get("fp") == fp:
            bars = hit.get("bars")
        else:
            bars = detect_bars(s["path"], s.get("width"), s.get("height"))
            cache["files"][_norm(s["path"])] = {"fp": fp, "bars": bars}
            changed = True
        if bars:
            notes.append({"type": "black_bars_in_the_source_picture", "file": s["path"], "size": f"{s.get('width')}x{s.get('height')}", **bars,
                          "detail": "The file itself has black bars inside its picture; scaling to fill the frame leaves them visible unless the picture is cropped."})
    if changed:
        write_json_atomic(paths.root / "premiere" / "bars_cache.json", cache)
    return notes


def verify_positions(payload: dict, result: dict, fps: float, tolerance: float) -> dict | None:
    """What Premiere placed against what the plan says, in frames. None when this panel version does not report positions."""
    if "video_positions" not in result or "audio_positions" not in result:
        return None
    shots = sorted(payload["shots"], key=lambda s: s["start_seconds"])
    planned = [(f"{s['shot_id']} start", _on_grid(s["start_seconds"], fps)) for s in shots] + [(f"{s['shot_id']} end", _on_grid(s["end_seconds"], fps)) for s in shots]
    vid = sorted(result["video_positions"], key=lambda x: x["start"])
    actual = [x["start"] for x in vid] + [x["end"] for x in vid]
    voices = sorted(payload["voices"], key=lambda v: v["global_start_seconds"])
    planned += [(f"voice {v['part_id']} start", _on_grid(v["global_start_seconds"], fps)) for v in voices]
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
    entry["footage_notes"] = footage_notes(paths, payload)  # black bars that belong to the footage itself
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
        details = explain_drifts(pos["drifts"], payload, fps)
        entry["drifts"] = details
        raise AppError("timestamp_drift", f"Premiere placed {len(pos['drifts'])} items more than one frame away from the plan (first: {pos['drifts'][0]['label']} by {pos['drifts'][0]['error_frames']} frames). "
                       + details[0]["cause"], 502, {"drifts": details[:10], "fps": fps, "scale": {k: result.get(k) for k in ("scale_applied", "scale_skipped", "ends_trimmed", "ends_trim_failed")}})
    record = {"schema_version": 1, "project_id": pid, "executed_at": now_iso(), "status": "completed", "prproj_path": opened.get("prproj_path"), "sequence_name": payload["sequence_name"],
              "clips_placed": result["clips_placed"], "voices_placed": result["voices_placed"], "markers_added": result.get("markers_added", 0), "warnings": result.get("warnings", []),
              "media_imported": result.get("imported"), "media_reused": result.get("reused"), "media_refreshed": result.get("refreshed"),
              "timestamp_check": {"fps": fps, "ok": pos["ok"], "max_error_frames": pos["max_error_frames"]},
              "sequence_size": result.get("sequence_size"), "scale": {k: result.get(k) for k in ("scale_applied", "scale_native", "scale_skipped", "ends_trimmed", "ends_trim_failed")},
              "footage_notes": entry.get("footage_notes", [])}
    write_json_atomic(paths.execution, record)
    entry.update({"ok": True, "finished_at": now_iso(), "clips_placed": record["clips_placed"], "voices_placed": record["voices_placed"], "markers_added": record["markers_added"],
                  "media_imported": record["media_imported"], "media_reused": record["media_reused"], "media_refreshed": record["media_refreshed"], "warnings": record["warnings"],
                  "timestamp_check": record["timestamp_check"]})
    log_build(paths, entry)
    ctx.progress(1.0, "Timeline built in Premiere", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint({"seq": payload["sequence_name"], "clips": expected_clips}), summary={k: record[k] for k in ("sequence_name", "clips_placed", "voices_placed", "markers_added")})
