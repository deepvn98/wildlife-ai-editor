"""Stage 4: analyse the REAL footage (skill step 7).

Per clip: ffprobe facts, scene cuts, a contact sheet of sampled frames (denser than before, so motion can be read from
neighbouring cells), and a TEMPORAL description written by Claude after it looked at that sheet: an ordered list of moments,
each with what happens, the phase of the event, the screen direction, and the energy (skill: wildlife-visual-sequence-planner).
The evidence level is recorded honestly as `sampled_frames` (still frames, not the whole video).
Every clip is cached in its own file as soon as it is analysed, so a failure on clip 17 resumes at clip 17.
"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from app.build.pipeline import StageCtx, StageOutcome
from app.build.preflight import VIDEO_EXTENSIONS
from app.build.stages import common
from app.build.stages.phases import DIRECTIONS, ENERGY, PHASES
from app.build.store import fingerprint, read_optional
from app.core.errors import AppError
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "footage-3"
MAX_FRAMES = 16
BATCH_SIZE = 4
SHEET_COLUMNS = 4
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SHOT_TYPES = ["wide", "medium", "close", "detail", "aerial", "unknown"]

SCHEMA = {
    "type": "object", "required": ["clips"],
    "properties": {"clips": {"type": "array", "items": {
        "type": "object", "required": ["clip_id", "subject", "action", "environment", "shot_type", "moments", "start_state", "end_state"],
        "properties": {
            "clip_id": {"type": "string"}, "subject": {"type": "string"}, "species_guess": {"type": "string"}, "action": {"type": "string"},
            "environment": {"type": "string"}, "shot_type": {"type": "string", "enum": SHOT_TYPES}, "camera_motion": {"type": "string"},
            "lighting": {"type": "string"}, "continuity_cues": {"type": "string"}, "notes": {"type": "string"},
            "start_state": {"type": "string"}, "end_state": {"type": "string"},
            "moments": {"type": "array", "items": {
                "type": "object", "required": ["start_seconds", "end_seconds", "what_happens", "phase", "screen_direction", "energy", "usable", "confidence"],
                "properties": {
                    "start_seconds": {"type": "number"}, "end_seconds": {"type": "number"}, "what_happens": {"type": "string"},
                    "phase": {"type": "string", "enum": PHASES}, "screen_direction": {"type": "string", "enum": DIRECTIONS}, "energy": {"type": "string", "enum": ENERGY},
                    "event_cues": {"type": "string"}, "usable": {"type": "boolean"}, "confidence": {"type": "number"},
                },
            }},
        },
    }}},
}

TASK = """Look at the contact sheet of each clip (open the image file with the Read tool) and describe what happens OVER TIME.
- Each sheet is a grid read left-to-right, top-to-bottom; its cells correspond, in order, to `frame_times_seconds`. Read motion from neighbouring cells.
- Evidence is only these sampled frames. Do not claim an action, a chase or an outcome you cannot see in them. Use generic labels
  ('a lioness', 'an elephant') and never assert an individual's identity.
- Split every clip into MOMENTS (ordered, not overlapping, inside [0, duration_seconds]): a new moment starts when the action changes phase,
  the subject or direction changes, the camera changes character, a scene cut occurs (`scene_cuts_seconds`), or the clip becomes unusable.
  Never give a whole file one label. Each moment: what_happens (observable, present tense), phase, screen_direction (from consecutive cells),
  energy, event_cues (visible markings / terrain / light / group arrangement that would tie it to the same event as another clip; empty if none),
  usable (false for blur, obstruction, black frames, shaky or badly framed), confidence 0-1.
- The FIRST cell is the very first frame and the LAST cell is the very last frame of the clip. From them write `start_state` and `end_state`: one or two
  observable sentences each, saying what is in frame at that instant (which animals, where in the frame, shot size), which way they are moving, the
  light and the place. A later stage uses them to decide which clip can follow which, so be concrete and honest (say 'unclear' if you cannot tell).
- Clip-level fields (subject, action, environment, ...) summarise the whole clip in a short phrase each.
- Return exactly the clips listed, one entry per clip_id. A clip with no usable moment is simply unusable."""


# ------------------------------------------------------------------ ffmpeg helpers
def _run(args: list[str], timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW)


def list_videos(folder: str) -> list[Path]:
    root = Path(folder)
    if not root.is_dir():
        return []
    found = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            if os.path.splitext(f)[1].lower() in VIDEO_EXTENSIONS:
                found.append(Path(dirpath) / f)
    return sorted(found, key=lambda p: str(p).lower())


def clip_id(path: Path, root: Path) -> str:
    st = path.stat()
    return hashlib.sha1(f"{path.relative_to(root).as_posix()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:12]


def part_videos(p) -> list[dict]:
    """Every video of a part with the label it will carry. A legacy part reads its one folder (ids as before, everything Own). A milestone-2 part reads every
    labelled source: the label comes from the user (never from the pictures) and the id from the full path, so same-named files in different folders stay different."""
    out: list[dict] = []
    if p.mode != "milestone2":
        root = Path(p.footage_folder)
        for v in list_videos(p.footage_folder):
            out.append({"path": v, "relpath": v.relative_to(root).as_posix(), "cid": clip_id(v, root), "kind": "own", "source_id": None, "file_key": None})
        return out
    from app.media import sources as src

    for s in p.sources:
        root = Path(s.path)
        for f in src.list_files(s):
            v = Path(f["path"])
            out.append({"path": v, "relpath": v.relative_to(root).as_posix(), "cid": src.clip_id_v2(f["path"]), "kind": f["kind"], "source_id": s.source_id, "file_key": f["file_key"]})
    return out


def probe_clip(path: Path) -> Optional[dict]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise AppError("ffprobe_missing", "ffprobe was not found.", 409)
    proc = _run([ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate", "-of", "json", str(path)], 60)
    try:
        data = json.loads(proc.stdout or "{}")
        video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (ValueError, StopIteration):
        return None
    if not video or duration <= 0:
        return None
    num, _, den = str(video.get("r_frame_rate", "0/1")).partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    return {"duration_seconds": round(duration, 3), "width": video.get("width"), "height": video.get("height"), "fps": round(fps, 3),
            "codec": video.get("codec_name"), "has_audio": any(s.get("codec_type") == "audio" for s in data.get("streams", []))}


def sample_times(duration: float) -> list[float]:
    """The FIRST and the LAST frame of the clip (to see how it starts and ends), and about one frame every 2 s in between (4 to 14 of them),
    so the action can be followed through time and a later stage can judge how one clip connects to the next."""
    n = min(MAX_FRAMES - 2, max(4, math.ceil(duration / 2.0)))
    inner = [round((i + 0.5) * duration / n, 2) for i in range(n)]
    edge = round(min(0.1, duration / 6), 2)
    return [edge] + inner + [round(max(duration - 0.12, edge + 0.02), 2)]


def scene_cuts(path: Path) -> list[float]:
    ffmpeg = shutil.which("ffmpeg")
    proc = _run([ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf", "scale=320:-2,select='gt(scene,0.3)',showinfo", "-f", "null", "-"], 300)
    return [round(float(t), 2) for t in re.findall(r"pts_time:([\d.]+)", proc.stderr)]


def make_sheet(path: Path, times: list[float], sheet: Path, work: Path) -> list[float]:
    """Extracts one frame per time and tiles them into a single JPEG. Returns the times that really produced a frame."""
    ffmpeg = shutil.which("ffmpeg")
    work.mkdir(parents=True, exist_ok=True)
    ok: list[float] = []
    for t in times:
        out = work / f"f{len(ok) + 1:02d}.jpg"
        _run([ffmpeg, "-y", "-v", "error", "-ss", f"{t}", "-i", str(path), "-frames:v", "1", "-vf", "scale=400:-2", "-q:v", "4", str(out)], 120)
        if out.exists() and out.stat().st_size > 0:
            ok.append(t)
    if not ok:
        raise AppError("frame_extraction_failed", f"No frame could be read from {path.name}.", 422)
    cols = min(SHEET_COLUMNS, len(ok))
    rows = math.ceil(len(ok) / cols)
    sheet.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg, "-y", "-v", "error", "-framerate", "1", "-start_number", "1", "-i", str(work / "f%02d.jpg"), "-vf", f"tile={cols}x{rows}", "-frames:v", "1", "-q:v", "4", str(sheet)], 120)
    shutil.rmtree(work, ignore_errors=True)
    if not sheet.exists():
        raise AppError("frame_extraction_failed", f"Could not build the contact sheet for {path.name}.", 422)
    return ok


# ------------------------------------------------------------------ pipeline interface
def own_input(svc, project_id: str) -> dict:
    clips = []
    for p in common.parts(svc, project_id):
        for it in part_videos(p):
            st = it["path"].stat()
            clips.append([p.part_id, it["relpath"], st.st_size, st.st_mtime_ns] if p.mode != "milestone2" else [p.part_id, it["file_key"], st.st_size, st.st_mtime_ns, it["kind"]])
    return {"claude": list(svc.runner.config()), "prompt": PROMPT_VERSION, "clips": clips}


def has_output(svc, project_id: str) -> bool:
    paths = svc.paths(project_id)
    return any(paths.footage_analysis(p.part_id).exists() for p in common.parts(svc, project_id))


def output(svc, project_id: str) -> dict:
    paths = svc.paths(project_id)
    return {"parts": {p.part_id: read_optional(paths.footage_analysis(p.part_id)) for p in common.parts(svc, project_id)}}


def validate_batch(data: dict, batch: list[dict]) -> None:
    expected = {c["clip_id"]: c for c in batch}
    got = [c["clip_id"] for c in data.get("clips", [])]
    if sorted(got) != sorted(expected):
        raise ValueError(f"Return exactly these clip_ids once each: {sorted(expected)}. You returned: {sorted(got)}.")
    for c in data["clips"]:
        d = expected[c["clip_id"]]["duration_seconds"]
        if not str(c.get("start_state", "")).strip() or not str(c.get("end_state", "")).strip():
            raise ValueError(f"Clip {c['clip_id']}: describe start_state (the first frame) and end_state (the last frame).")
        if not c["moments"]:
            raise ValueError(f"Clip {c['clip_id']} has no moments. Describe what happens over time (mark unusable moments usable=false).")
        prev_end = 0.0
        for m in c["moments"]:
            a, z = float(m["start_seconds"]), float(m["end_seconds"])
            if not (0 <= a < z <= d + 0.05):
                raise ValueError(f"Clip {c['clip_id']}: moment {a}-{z} must lie inside 0..{d} seconds with start < end.")
            if a < prev_end - 0.05:
                raise ValueError(f"Clip {c['clip_id']}: moments must be in time order and must not overlap (moment {a}-{z} starts before {prev_end}).")
            prev_end = z
            if not 0.0 <= float(m["confidence"]) <= 1.0:
                raise ValueError(f"Clip {c['clip_id']}: confidence must be between 0 and 1.")
            if m["phase"] not in PHASES or m["screen_direction"] not in DIRECTIONS or m["energy"] not in ENERGY:
                raise ValueError(f"Clip {c['clip_id']}: phase, screen_direction and energy must use the allowed values.")


def usable_segments_of(moments: list[dict]) -> list[dict]:
    """Usable moments, merged when they touch: the ranges a shot may be cut from."""
    out: list[dict] = []
    for m in moments:
        if not m["usable"]:
            continue
        if out and m["start_seconds"] - out[-1]["end_seconds"] <= 0.1:
            out[-1]["end_seconds"] = m["end_seconds"]
            out[-1]["description"] += " / " + m["what_happens"]
            out[-1]["confidence"] = min(out[-1]["confidence"], m["confidence"])
        else:
            out.append({"start_seconds": m["start_seconds"], "end_seconds": m["end_seconds"], "description": m["what_happens"], "confidence": m["confidence"]})
    return out


def run(ctx: StageCtx) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    all_parts = []
    for p in parts:
        videos = part_videos(p)
        clips_dir, frames_dir = paths.clips_dir(p.part_id), paths.frames_dir(p.part_id)
        records: list[dict] = []
        ctx.progress(0.0, f"Part {p.index + 1}: reading {len(videos)} clips", "footage_probe", {"n": p.index + 1, "total": len(parts), "clips": len(videos)})

        # 1) local facts + contact sheets (no Claude involved)
        for it in videos:
            ctx.check_cancel()
            v, cid = it["path"], it["cid"]
            label = {"kind": it["kind"], "source_id": it["source_id"], "file_key": it["file_key"]}  # the user's label is applied on every run, cached analysis or not
            cache = read_optional(clips_dir / f"{cid}.json")
            if cache and cache.get("prompt_version") == PROMPT_VERSION and (frames_dir / f"{cid}.jpg").exists():
                cache.update(label)
                records.append(cache)
                continue
            facts = probe_clip(v)
            if facts is None:
                records.append({"clip_id": cid, "path": str(v), "relpath": it["relpath"], "status": "unreadable", "prompt_version": PROMPT_VERSION, "duration_seconds": 0.0, "analysis": None, **label})
                write_json_atomic(clips_dir / f"{cid}.json", records[-1])
                continue
            times = make_sheet(v, sample_times(facts["duration_seconds"]), frames_dir / f"{cid}.jpg", frames_dir / f"_work_{cid}")
            rec = {"schema_version": 1, "clip_id": cid, "path": str(v), "relpath": it["relpath"], "status": "probed", "prompt_version": PROMPT_VERSION, **label, **facts,
                   "scene_cuts": scene_cuts(v), "frame_times_seconds": times, "sheet_file": str(frames_dir / f"{cid}.jpg"), "analysis": None, "evidence_type": "sampled_frames"}
            write_json_atomic(clips_dir / f"{cid}.json", rec)
            records.append(rec)

        # 2) Claude looks at the sheets, a few clips per request; each answer is saved immediately
        todo = [r for r in records if r["status"] == "probed"]
        batches = [todo[i:i + BATCH_SIZE] for i in range(0, len(todo), BATCH_SIZE)]
        for n, batch in enumerate(batches, start=1):
            ctx.check_cancel()
            ctx.progress((n - 1) / max(1, len(batches)) * 0.9 + 0.05, f"Part {p.index + 1}: Claude is looking at clips {n}/{len(batches)}", "footage_claude",
                         {"n": p.index + 1, "total": len(parts), "batch": n, "batches": len(batches)})
            payload = {"clips": [{"clip_id": r["clip_id"], "file_name": Path(r["path"]).name, "duration_seconds": r["duration_seconds"], "frame_times_seconds": r["frame_times_seconds"],
                                  "sheet_file": r["sheet_file"], "grid_columns": min(SHEET_COLUMNS, len(r["frame_times_seconds"])), "scene_cuts_seconds": r["scene_cuts"]} for r in batch]}
            prompt = common.make_prompt("footage_index", TASK, payload, "references/footage-and-rhythm.md", "visual:references/temporal-footage-understanding.md", visual=True)
            result = svc.runner.call(stage="footage_index", prompt=prompt, schema=SCHEMA, validate=lambda d, b=batch: validate_batch(d, b), images_dir=frames_dir, log_dir=paths.ai_calls)
            prov = common.provenance(svc, "footage_index", PROMPT_VERSION, [result])
            by_id = {r["clip_id"]: r for r in batch}
            for a in result.data["clips"]:
                rec = by_id[a["clip_id"]]
                moments = [{"moment_id": f"{rec['clip_id']}.m{n}", "start_seconds": round(float(m["start_seconds"]), 2), "end_seconds": round(float(m["end_seconds"]), 2),
                            "what_happens": m["what_happens"], "phase": m["phase"], "screen_direction": m["screen_direction"], "energy": m["energy"],
                            "event_cues": m.get("event_cues", ""), "usable": bool(m["usable"]), "confidence": round(float(m["confidence"]), 2)}
                           for n, m in enumerate(a["moments"], start=1)]
                rec["analysis"] = {k: a.get(k, "") for k in ("subject", "species_guess", "action", "environment", "shot_type", "camera_motion", "lighting", "continuity_cues", "notes", "start_state", "end_state")}
                rec["analysis"]["moments"] = moments
                rec["analysis"]["usable_segments"] = usable_segments_of(moments)
                rec["analysis"]["usable"] = bool(rec["analysis"]["usable_segments"])
                rec.update({"status": "analyzed", "analysis_provenance": prov, "analyzed_at": now_iso()})
                write_json_atomic(clips_dir / f"{rec['clip_id']}.json", rec)

        usable = sum(s["end_seconds"] - s["start_seconds"] for r in records if r.get("analysis") for s in r["analysis"]["usable_segments"])
        total = sum(r["duration_seconds"] for r in records)
        stamp = now_iso()
        write_json_atomic(paths.footage_analysis(p.part_id), {
            "schema_version": 1, "project_id": pid, "part_id": p.part_id, "order_index": p.index, "created_at": stamp, "updated_at": stamp, "status": "completed",
            "review_state": "unreviewed", "revision": 2, "footage_folder": p.footage_folder, "evidence_type": "sampled_frames", "prompt_version": PROMPT_VERSION,
            "totals": {"clips": len(records), "analyzed": sum(1 for r in records if r["status"] == "analyzed"), "unreadable": sum(1 for r in records if r["status"] == "unreadable"),
                       "total_seconds": round(total, 2), "usable_seconds": round(usable, 2)},
            "clips": [{k: r.get(k) for k in ("clip_id", "path", "relpath", "duration_seconds", "width", "height", "fps", "codec", "has_audio", "scene_cuts", "frame_times_seconds", "status", "analysis", "kind", "source_id", "file_key")} for r in records if r["status"] != "probed"],
        })
        all_parts.append((p.part_id, records))

    content = {pid_: [[r["clip_id"], r["status"], [[m["start_seconds"], m["end_seconds"], m["phase"], m["screen_direction"], m["usable"]] for m in (r.get("analysis") or {}).get("moments", [])],
                                                                  (r.get("analysis") or {}).get("start_state", ""), (r.get("analysis") or {}).get("end_state", "")] for r in rs] for pid_, rs in all_parts}
    ctx.progress(1.0, "Footage analysis saved", "stage_saved", {})
    return StageOutcome(output_fp=fingerprint(content), summary={"clips": sum(len(r) for _, r in all_parts)})
