"""Stage 6: the non-destructive edited voice timeline and its rendered WAV (skill step 9).

The original voice is decoded once to PCM and cut only at the chosen anchors (which the audio measurement proved
silent). New narration-free time is inserted there, in whole samples, and the result is written as a NEW WAV. The
original file is never touched. Everything is verified afterwards: the length is exactly source + inserted time and
every sample of narration is bit-for-bit identical to the original, in order.

Step 7 renders the BASE voice (the provisional gaps the pacing passes proposed). `render_part` is also what the scheduler calls in the picture
step when a real action gap has to grow: the same code, the same verification.
"""
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Optional

from app.build.pipeline import StageCtx, StageOutcome
from app.build.preflight import probe_voice
from app.build.stages import common
from app.build.store import fingerprint, read_optional
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

RENDER_VERSION = 1
MIN_SEGMENT_SAMPLES = 441  # an anchor closer than 10 ms to another or to an end is not a real cut point
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def own_input(svc, project_id: str) -> dict:
    return {"render": RENDER_VERSION, "inter_part_gap_seconds": common.build_settings(svc, project_id)["inter_part_gap_seconds"], "format": "pcm_s16le"}


def has_output(svc, project_id: str) -> bool:
    paths = svc.paths(project_id)
    return any(paths.voice_timeline(p.part_id).exists() for p in common.parts(svc, project_id))


def output(svc, project_id: str) -> dict:
    paths = svc.paths(project_id)
    return {"master": read_optional(paths.master_voice_timeline), "parts": {p.part_id: read_optional(paths.voice_timeline(p.part_id)) for p in common.parts(svc, project_id)}}


def map_to_edited(anchors: list[dict], source_seconds: float) -> float:
    """Source time -> edited-part time: every pause inserted at or before this moment pushes it later."""
    return source_seconds + sum(a["pause_seconds"] for a in anchors if a["anchor_source_seconds"] <= source_seconds)


def decode_pcm(path: str, rate: int, channels: int) -> bytes:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AppError("ffmpeg_missing", "ffmpeg was not found.", 409)
    proc = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-vn", "-f", "s16le", "-ac", str(channels), "-ar", str(rate), "pipe:1"], capture_output=True, timeout=1800, creationflags=NO_WINDOW)
    if proc.returncode != 0 or not proc.stdout:
        raise AppError("voice_decode_failed", f"Could not decode the voice file: {proc.stderr.decode(errors='replace')[:200]}", 422)
    return proc.stdout


def render_part(svc, pid: str, paths, part, pauses: list[dict], al: dict, *, render_status: str = "preview_rendered", revision: int = 1, stamp: Optional[str] = None,
                note: str = "Cuts are made inside measured silence and pauses are digital silence (no room tone is added).") -> dict:
    """Renders ONE part's edited voice with the given pauses (each {pause_id, anchor_source_seconds, additional_pause_seconds, optional gap_id / role}) and
    writes voice_timeline.json. The narration is cut only at the pause anchors and verified bit-for-bit afterwards."""
    stamp = stamp or now_iso()
    if not part.voice_path or not Path(part.voice_path).is_file():
        raise AppError("voice_missing", f"The voice file of part {part.index + 1} is missing.", 422)
    probe = probe_voice(part.voice_path)
    if probe.error or not probe.sample_rate or not probe.channels:
        raise AppError("voice_unreadable", f"The voice file of part {part.index + 1} cannot be read.", 422)
    rate, channels = probe.sample_rate, probe.channels
    frame = 2 * channels

    src = decode_pcm(part.voice_path, rate, channels)
    n_src = len(src) // frame

    cuts = sorted((round(p["anchor_source_seconds"] * rate), round(p["additional_pause_seconds"] * rate), p) for p in pauses)
    edges = [0] + [c[0] for c in cuts] + [n_src]
    for a, b in zip(edges, edges[1:]):
        if b - a < MIN_SEGMENT_SAMPLES:
            raise AppError("unsafe_anchor", f"Part {part.index + 1}: two cut points are closer than 10 ms or one is at the very start or end.", 422)

    anchors, e_cursor = [], 0
    out_path = paths.edited_voice(part.part_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    silence_cache: dict[int, bytes] = {}
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        for i in range(len(edges) - 1):
            a, b = edges[i], edges[i + 1]
            w.writeframes(src[a * frame: b * frame])
            e_cursor += b - a
            if i < len(cuts):
                anchor_samples, pause_samples, p = cuts[i]
                if pause_samples > 0:
                    w.writeframes(silence_cache.setdefault(pause_samples, b"\x00" * (pause_samples * frame)))
                anchors.append({"pause_id": p["pause_id"], "gap_id": p.get("gap_id"), "role": p.get("role"), "anchor_sample": anchor_samples, "pause_samples": pause_samples,
                                "anchor_source_seconds": anchor_samples / rate, "pause_seconds": pause_samples / rate, "edited_start_seconds": e_cursor / rate,
                                "edited_end_seconds": (e_cursor + pause_samples) / rate, "narration_free": True})
                e_cursor += pause_samples
    tmp.replace(out_path)

    # ---- verify what was written, from disk, not from what we meant to write
    with wave.open(str(out_path), "rb") as r:
        written = r.readframes(r.getnframes())
        written_frames = r.getnframes()
    expected_total = n_src + sum(c[1] for c in cuts)
    exact, e_pos = True, 0
    for i in range(len(edges) - 1):
        a, b = edges[i], edges[i + 1]
        if written[e_pos * frame: (e_pos + b - a) * frame] != src[a * frame: b * frame]:
            exact = False
            break
        e_pos += (b - a) + (cuts[i][1] if i < len(cuts) else 0)
    if written_frames != expected_total or not exact:
        raise AppError("voice_render_mismatch", f"Part {part.index + 1}: the rendered voice does not match the plan (length ok: {written_frames == expected_total}, narration unchanged: {exact}).", 500)

    for s in al["speech_intervals"]:
        for an in anchors:
            if s["start_seconds"] + 0.005 < an["anchor_source_seconds"] < s["end_seconds"] - 0.005:
                raise AppError("unsafe_anchor", f"Part {part.index + 1}: a pause at {an['anchor_source_seconds']:.2f}s would fall inside speech.", 422)

    mappings = [{"source_start_seconds": s["start_seconds"], "source_end_seconds": s["end_seconds"],
                 "edited_start_seconds": round(map_to_edited(anchors, s["start_seconds"]), 3), "edited_end_seconds": round(map_to_edited(anchors, s["end_seconds"]), 3)} for s in al["speech_intervals"]]
    timeline = {
        "schema_version": 1, "project_id": pid, "part_id": part.part_id, "order_index": part.index, "created_at": stamp, "updated_at": now_iso(), "status": "completed",
        "review_state": "unreviewed", "revision": revision, "source_voice": part.voice_path, "source_sample_rate": rate, "channels": channels,
        "source_duration_seconds": n_src / rate, "edited_duration_seconds": expected_total / rate, "added_seconds": sum(c[1] for c in cuts) / rate,
        "speech_mappings": mappings, "insertions": [{k: a[k] for k in ("pause_id", "edited_start_seconds", "edited_end_seconds", "narration_free", "anchor_source_seconds")} for a in anchors],
        "anchors": anchors, "render_status": render_status, "rendered_file": str(out_path), "render_notes": note,
        "verification": {"duration_matches": True, "narration_bit_exact": True, "expected_frames": expected_total, "written_frames": written_frames},
    }
    write_json_atomic(paths.voice_timeline(part.part_id), timeline)
    return timeline


def write_master(svc, pid: str, paths, timelines: list[dict], cfg: dict, stamp: Optional[str] = None) -> dict:
    """The part offsets on the project timeline: the running total of the edited part lengths (plus the inter-part gap)."""
    stamp = stamp or now_iso()
    gap, cursor, master_parts = cfg["inter_part_gap_seconds"], 0.0, []
    for i, t in enumerate(timelines):
        master_parts.append({"part_id": t["part_id"], "order_index": t["order_index"], "global_start_seconds": round(cursor, 3), "global_end_seconds": round(cursor + t["edited_duration_seconds"], 3),
                             "edited_part_duration_seconds": round(t["edited_duration_seconds"], 3), "voice_timeline_ref": str(paths.voice_timeline(t["part_id"]))})
        cursor += t["edited_duration_seconds"] + (gap if i < len(timelines) - 1 else 0.0)
    master = {
        "schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": now_iso(), "status": "completed", "review_state": "unreviewed", "revision": 1,
        "parts": master_parts, "interpart_intervals": [{"after_part_id": master_parts[i]["part_id"], "seconds": gap} for i in range(len(master_parts) - 1)] if gap else [],
        "total_duration_seconds": round(cursor, 3),
    }
    write_json_atomic(paths.master_voice_timeline, master)
    return master


def run(ctx: StageCtx) -> StageOutcome:
    """Step 7: the BASE voice. It renders the provisional gaps the pacing passes proposed (the user's rule and Claude's supporting-sentence exceptions) so the
    later steps have a timeline to work on. Final gaps (a real action gap may grow) are decided by the scheduler in the picture step."""
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    cfg = common.build_settings(svc, pid)
    stamp = now_iso()
    timelines, fp_parts = [], []
    for k, part in enumerate(parts):
        ctx.check_cancel()
        ctx.progress(k / len(parts), f"Part {part.index + 1}: rendering the edited voice", "voice_render", {"n": part.index + 1, "total": len(parts)})
        plan = common.require_json(paths.pacing_plan(part.part_id), "pacing plan")
        al = common.alignment(paths, part.part_id)
        timeline = render_part(svc, pid, paths, part, plan["pauses"], al, stamp=stamp)
        timelines.append(timeline)
        fp_parts.append([part.part_id, round(timeline["source_duration_seconds"] * timeline["source_sample_rate"]), [[a["anchor_sample"], a["pause_samples"]] for a in timeline["anchors"]]])

    master = write_master(svc, pid, paths, timelines, cfg, stamp)
    ctx.progress(1.0, "Edited voice saved", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint({"parts": fp_parts, "gap": cfg["inter_part_gap_seconds"]}),
                        summary={"edited_seconds": round(master["total_duration_seconds"], 2), "added_seconds": round(sum(t["added_seconds"] for t in timelines), 2)})
