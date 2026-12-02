"""Skill steps 2 and 5: real speech-to-text for each part's voice, plus measured speech/silence structure.

For every part this writes, under projects/<project>/parts/<part_id>/transcription/:
  transcript.json       words + segments with source-audio timing, provenance and fingerprints
  script.txt            the recognised text (one segment per line, wording untouched)
  audio_alignment.json  silence measured by ffmpeg, the gaps between words and which gaps are acoustically safe

Nothing is invented: if the engine or the audio is unusable the part fails with a clear code. Timing here is
the *source* clock (seconds into the unchanged voice file). Semantic pause design comes later and never
overwrites these measurements.
"""
import hashlib
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from app.build import asr
from app.build.jobs import Job, JobContext, JobManager
from app.build.preflight import probe_voice
from app.core.config import SCHEMA_VERSION
from app.core.errors import AppError
from app.media.manager import ProjectMediaManager
from app.projects.manager import ProjectManager
from app.schemas.models import PartTranscriptStatus, SegmentStatus
from app.storage.file_storage import read_json, write_json_atomic, write_text_atomic
from app.workspace.manager import now_iso

log = logging.getLogger("wae.transcribe")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

SILENCE_NOISE_DB = -38
MIN_SILENCE_SECONDS = 0.1
MIN_SAFE_GAP_SECONDS = 0.08  # shorter gaps are breaths/co-articulation, never insertion points
SILENCE_COVERAGE = 0.6  # share of a gap that must be real silence to call it confirmed
LOW_CONFIDENCE = 0.5
SENTENCE_END = (".", "!", "?", "…")


# ---------------------------------------------------------------- measurements (pure functions, unit-testable)
def measure_silence(path: str, duration: float) -> list[tuple[float, float]]:
    """Silent intervals measured from the audio itself with ffmpeg's silencedetect (independent of the ASR)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AppError("ffmpeg_missing", "ffmpeg was not found, so speech and silence cannot be measured.", 409)
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-i", path, "-af", f"silencedetect=noise={SILENCE_NOISE_DB}dB:d={MIN_SILENCE_SECONDS}", "-f", "null", "-"],
            capture_output=True, text=True, timeout=900, creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise AppError("silence_measure_failed", f"Could not measure silence: {e}", 500) from e
    starts = [max(0.0, float(x)) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", proc.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", proc.stderr)]
    out: list[tuple[float, float]] = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else duration  # silence running to the end of the file has no end marker
        if e > s:
            out.append((round(s, 3), round(min(e, duration), 3)))
    return out


def speech_intervals(silences: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    out, cursor = [], 0.0
    for s, e in silences:
        if s > cursor:
            out.append((round(cursor, 3), round(s, 3)))
        cursor = max(cursor, e)
    if cursor < duration:
        out.append((round(cursor, 3), round(duration, 3)))
    return out


def analyze_alignment(words: list[dict], silences: list[tuple[float, float]], duration: float) -> dict[str, Any]:
    """Checks word timing for anomalies and classifies every gap between words."""
    anomalies: list[dict] = []
    prev_end = 0.0
    for w in words:
        if w["end"] <= w["start"]:
            anomalies.append({"type": "non_positive_duration", "word_id": w["word_id"], "detail": f"{w['start']}–{w['end']}"})
        if w["start"] < prev_end - 0.05:
            anomalies.append({"type": "overlap", "word_id": w["word_id"], "detail": f"starts {prev_end - w['start']:.2f}s before the previous word ends"})
        if w["end"] > duration + 0.5:
            anomalies.append({"type": "beyond_audio", "word_id": w["word_id"], "detail": f"ends at {w['end']}s but the audio is {duration}s"})
        prev_end = max(prev_end, w["end"])
    timing_problems = len(anomalies)
    for w in words:
        if w["probability"] < LOW_CONFIDENCE:
            anomalies.append({"type": "low_confidence", "word_id": w["word_id"], "detail": f"probability {w['probability']:.2f}"})

    gaps: list[dict] = []
    for i in range(len(words) - 1):
        a, b = words[i], words[i + 1]
        start, end = a["end"], b["start"]
        length = max(0.0, end - start)
        covered, best = 0.0, (0.0, None)
        for s, e in silences:
            o = min(end, e) - max(start, s)
            if o > 0:
                covered += o
                if o > best[0]:
                    best = (o, (max(start, s) + min(end, e)) / 2)
        confirmed = length >= MIN_SAFE_GAP_SECONDS and covered / length >= SILENCE_COVERAGE
        gaps.append({
            "gap_id": f"g{i + 1:04d}", "after_word_id": a["word_id"], "before_word_id": b["word_id"],
            "start_seconds": round(start, 3), "end_seconds": round(end, 3), "existing_gap_seconds": round(length, 3),
            "silence_confirmed": confirmed,
            # The middle of the measured silence is the safest place to cut or insert; otherwise the middle of the gap.
            "safe_anchor_seconds": round(best[1] if best[1] is not None else (start + end) / 2, 3),
            "acoustic_safety": "safe" if confirmed else "needs_review",
            "sentence_end": a["text"].strip().endswith(SENTENCE_END),
        })
    quality = "good" if not words or timing_problems / len(words) < 0.01 else "needs_review"
    return {"anomalies": anomalies, "gaps": gaps, "alignment_quality": quality, "timing_problem_count": timing_problems}


def fingerprint(path: str) -> dict[str, Any]:
    p = Path(path)
    st = p.stat()
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return {"path": str(p), "size_bytes": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": h.hexdigest()}


# ---------------------------------------------------------------- service
class TranscriptionService:
    def __init__(self, projects: ProjectManager, media: ProjectMediaManager, jobs: JobManager) -> None:
        self.projects = projects
        self.media = media
        self.jobs = jobs

    def part_dir(self, project_id: str, part_id: str) -> Path:
        return self.projects.project_dir(project_id) / "parts" / part_id / "transcription"

    # ---- state derived from files ----
    def _is_fresh(self, transcript: dict, voice_path: Optional[str]) -> bool:
        """A transcript is valid only while the voice file is unchanged (size + mtime, else content hash)."""
        saved = (transcript.get("source_fingerprints") or {}).get("voice") or {}
        if not voice_path or not Path(voice_path).is_file():
            return False
        st = Path(voice_path).stat()
        if saved.get("size_bytes") == st.st_size and saved.get("mtime_ns") == st.st_mtime_ns:
            return True
        return saved.get("sha256") == fingerprint(voice_path)["sha256"] and saved.get("size_bytes") == st.st_size

    def _part_status(self, project_id: str, index: int, seg: SegmentStatus) -> PartTranscriptStatus:
        base = dict(part_id=seg.segment_id, order_index=index, name=seg.name)
        d = self.part_dir(project_id, seg.segment_id)
        try:
            transcript = read_json(d / "transcript.json")
        except FileNotFoundError:
            return PartTranscriptStatus(**base, state="missing")
        except AppError:
            return PartTranscriptStatus(**base, state="stale")  # unreadable artifact: treat as needing a redo
        fresh = self._is_fresh(transcript, seg.voice_over.path if seg.voice_over else None)
        try:
            alignment = read_json(d / "audio_alignment.json")
        except (FileNotFoundError, AppError):
            alignment = {}
        words = transcript.get("words", [])
        prov = transcript.get("analysis_provenance", {})
        script = ""
        try:
            script = (d / "script.txt").read_text(encoding="utf-8")
        except OSError:
            pass
        return PartTranscriptStatus(
            **base, state="done" if fresh else "stale", language=transcript.get("language"),
            duration_seconds=transcript.get("duration_seconds"), word_count=len(words), engine=prov.get("engine"), model=prov.get("model"),
            alignment_quality=alignment.get("alignment_quality"),
            low_confidence_words=sum(1 for a in alignment.get("anomalies", []) if a.get("type") == "low_confidence"),
            safe_gap_count=sum(1 for g in alignment.get("gaps", []) if g.get("silence_confirmed")),
            script_preview=(script[:280] + "…") if len(script) > 280 else script or None,
        )

    def statuses(self, project_id: str) -> list[PartTranscriptStatus]:
        return [self._part_status(project_id, i, s) for i, s in enumerate(self.media.status(project_id).segments)]

    def all_done(self, project_id: str) -> bool:
        st = self.statuses(project_id)
        return bool(st) and all(s.state == "done" for s in st)

    def read_part(self, project_id: str, part_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"seg_[0-9a-f]{8}", part_id):
            raise AppError("invalid_part_id", "Invalid part id.", 400)
        d = self.part_dir(project_id, part_id)
        try:
            return {
                "transcript": read_json(d / "transcript.json"),
                "alignment": read_json(d / "audio_alignment.json"),
                "script": (d / "script.txt").read_text(encoding="utf-8"),
            }
        except (FileNotFoundError, OSError):
            raise AppError("transcript_not_found", "This part has no transcript yet.", 404) from None

    # ---- starting the job ----
    def start(self, project_id: str, force: bool = False) -> Job:
        if not asr.engine_installed():
            raise AppError("asr_unavailable", "No speech-to-text engine is installed (faster-whisper).", 409)
        if not self.media.status(project_id).segments:
            raise AppError("no_parts", "The project has no parts to transcribe.", 422)
        return self.jobs.start("transcribe", project_id, lambda ctx: self._run(ctx, project_id, force))

    def _run(self, ctx: JobContext, project_id: str, force: bool) -> dict[str, Any]:
        segments = self.media.status(project_id).segments
        durations = [probe_voice(s.voice_over.path).duration_seconds or 0.0 if s.voice_over else 0.0 for s in segments]
        total = sum(durations)
        weights = [d / total for d in durations] if total else [1.0 / len(segments)] * len(segments)  # progress share per part

        engine = None
        results: list[dict] = []
        done_share = 0.0
        for i, seg in enumerate(segments):
            ctx.check_cancel()
            label = f"Part {i + 1} of {len(segments)} ({seg.name})"
            meta = {"n": i + 1, "total": len(segments), "name": seg.name}
            try:
                if not seg.voice_over or not seg.voice_over.exists:
                    raise AppError("voice_missing", "This part has no readable voice file.", 422)
                d = self.part_dir(project_id, seg.segment_id)
                current = fingerprint(seg.voice_over.path)
                if not force and (d / "transcript.json").exists() and self._is_fresh(read_json(d / "transcript.json"), seg.voice_over.path):
                    results.append({"part_id": seg.segment_id, "state": "skipped"})
                    ctx.progress(done_share + weights[i], f"{label}: already transcribed", "part_up_to_date", meta)
                else:
                    if engine is None:
                        ctx.progress(done_share, "Preparing the speech model…", "preparing_model", {})
                        engine = asr.get_engine(lambda f, m, code=None, params=None: ctx.progress(0.0, m, code, params))
                    self._transcribe_part(ctx, engine, project_id, i, seg, current, durations[i], done_share, weights[i], label, meta)
                    results.append({"part_id": seg.segment_id, "state": "done"})
            except AppError as e:
                log.warning("Part %s failed: %s", seg.segment_id, e.message)
                results.append({"part_id": seg.segment_id, "state": "failed", "error": {"code": e.code, "message": e.message}})
            done_share += weights[i]
        if all(r["state"] == "failed" for r in results):
            raise AppError("transcription_failed", "No part could be transcribed.", 422)
        return {"parts": results}

    def _transcribe_part(self, ctx, engine, project_id, index, seg, current, probed_duration, base, span, label, meta) -> None:
        segments_iter, info = engine.transcribe(seg.voice_over.path, language="en")
        duration = float(getattr(info, "duration", 0) or probed_duration or 0.0)
        words: list[dict] = []
        segs: list[dict] = []
        for s in segments_iter:
            ctx.check_cancel()
            sid = f"s{len(segs) + 1:03d}"
            segs.append({
                "segment_id": sid, "start_seconds": round(float(s.start), 3), "end_seconds": round(float(s.end), 3), "text": s.text.strip(),
                "avg_logprob": round(float(getattr(s, "avg_logprob", 0.0)), 3), "no_speech_prob": round(float(getattr(s, "no_speech_prob", 0.0)), 3),
            })
            for w in getattr(s, "words", None) or []:
                words.append({
                    "word_id": f"w{len(words) + 1:05d}", "segment_id": sid, "start_seconds": round(float(w.start), 3),
                    "end_seconds": round(float(w.end), 3), "text": w.word.strip(), "probability": round(float(w.probability), 3),
                })
            if duration:
                ctx.progress(base + span * min(0.95, float(s.end) / duration), f"{label}: transcribed {float(s.end):.0f} of {duration:.0f} s", "transcribing", {**meta, "done": int(float(s.end)), "duration": int(duration)})
        if not words:
            raise AppError("no_speech", "No speech with word timing was recognised in this voice file.", 422)

        ctx.progress(base + span * 0.96, f"{label}: measuring silence", "measuring_silence", meta)
        silences = measure_silence(seg.voice_over.path, duration)
        # analyze_alignment works on {start,end}; keep the stored names explicit (…_seconds) and adapt here.
        flat = [{"word_id": w["word_id"], "start": w["start_seconds"], "end": w["end_seconds"], "text": w["text"], "probability": w["probability"]} for w in words]
        alignment = analyze_alignment(flat, silences, duration)

        d = self.part_dir(project_id, seg.segment_id)
        try:
            revision = int(read_json(d / "transcript.json").get("revision", 0)) + 1
        except (FileNotFoundError, AppError):
            revision = 1
        stamp = now_iso()
        common = {"schema_version": SCHEMA_VERSION, "project_id": project_id, "part_id": seg.segment_id, "order_index": index,
                  "updated_at": stamp, "revision": revision, "review_state": "unreviewed", "analysis_status": "completed"}
        write_json_atomic(d / "transcript.json", {
            **common, "created_at": stamp, "status": "completed", "language": getattr(info, "language", "en"),
            "language_probability": round(float(getattr(info, "language_probability", 1.0) or 1.0), 3), "duration_seconds": round(duration, 3),
            "source_fingerprints": {"voice": {**current, "duration_seconds": round(duration, 3)}},
            "analysis_provenance": engine.provenance(), "segments": segs, "words": words,
        })
        write_text_atomic(d / "script.txt", "\n".join(s["text"] for s in segs) + "\n")
        write_json_atomic(d / "audio_alignment.json", {
            **common, "created_at": stamp, "status": "completed", "duration_seconds": round(duration, 3),
            "measurement": {"tool": "ffmpeg silencedetect", "noise_db": SILENCE_NOISE_DB, "min_silence_seconds": MIN_SILENCE_SECONDS},
            "silence_intervals": [{"start_seconds": s, "end_seconds": e} for s, e in silences],
            "speech_intervals": [{"start_seconds": s, "end_seconds": e} for s, e in speech_intervals(silences, duration)],
            "thresholds": {"min_safe_gap_seconds": MIN_SAFE_GAP_SECONDS, "silence_coverage": SILENCE_COVERAGE, "low_confidence_probability": LOW_CONFIDENCE},
            **alignment,
        })
        ctx.progress(base + span, f"{label}: done", "part_done", meta)
        self.projects.touch(project_id)
