"""Step 1 of the skill: load the saved project, check every input, and report which tools are really available.

Nothing here is simulated: durations come from ffprobe, footage is counted on disk, and each capability is
tested. Anything missing is reported as `blocked` so no later stage can pretend to have run.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

from app.ai.link import ClaudeLink
from app.build import asr
from app.build.skill import skill_info
from app.media.manager import ProjectMediaManager
from app.media.shared import SharedMediaManager
from app.premiere.bridge import PremiereBridge
from app.schemas.models import (
    BuildPreflight, Capability, FootageScan, PipelineStage, PreflightPart, SegmentStatus, VoiceProbe,
)

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".mxf", ".m4v", ".webm", ".mts", ".m2ts", ".wmv"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ---- capability probes (module-level so tests can replace them) ----
def tool_version(name: str) -> Optional[str]:
    exe = shutil.which(name)
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return out.splitlines()[0].strip() if out else exe


def asr_engine() -> Optional[str]:
    """Name of the speech-to-text engine the app can run, or None. (Only faster-whisper is wired in.)"""
    return "faster-whisper" if asr.engine_installed() else None


def probe_voice(path: str) -> VoiceProbe:
    p = Path(path)
    if not p.is_file():
        return VoiceProbe(path=path, exists=False, error="file_not_found")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return VoiceProbe(path=path, exists=True, error="ffprobe_missing")
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries", "format=duration:stream=codec_name,sample_rate,channels",
             "-of", "json", str(p)],
            capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW,
        )
        data = json.loads(proc.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (OSError, subprocess.SubprocessError, ValueError):
        return VoiceProbe(path=path, exists=True, error="unreadable_audio")
    if duration <= 0 or not stream:
        return VoiceProbe(path=path, exists=True, error="unreadable_audio")
    return VoiceProbe(
        path=path, exists=True, duration_seconds=round(duration, 3), codec=stream.get("codec_name"),
        sample_rate=int(stream["sample_rate"]) if stream.get("sample_rate") else None, channels=stream.get("channels"),
    )


def scan_footage(folder: str) -> FootageScan:
    root = Path(folder)
    if not root.is_dir():
        return FootageScan(folder=folder, exists=False)
    count, size = 0, 0
    stack = [str(root)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    elif e.is_file() and os.path.splitext(e.name)[1].lower() in VIDEO_EXTENSIONS:
                        count += 1
                        size += e.stat().st_size
        except OSError:
            continue  # an unreadable sub-folder must not fail the whole scan
    return FootageScan(folder=folder, exists=True, video_files=count, total_megabytes=round(size / 1_048_576, 1))


class PreflightService:
    def __init__(self, media: ProjectMediaManager, shared: SharedMediaManager, bridge: PremiereBridge, claude: ClaudeLink, transcripts=None) -> None:
        self.transcripts = transcripts
        self.pipeline = None  # set in main.py once the pipeline exists
        self._caps_cache: tuple[float, list] = (0.0, [])
        self.media = media
        self.shared = shared
        self.bridge = bridge
        self.claude = claude

    def capability_states(self, ttl: float = 5.0) -> dict[str, str]:
        """Capability id -> state, cached briefly because the pipeline asks on every status poll."""
        at, caps = self._caps_cache
        if not caps or time.time() - at > ttl:
            caps = self.capabilities()
            self._caps_cache = (time.time(), caps)
        return {c.id: c.state for c in caps}

    def capabilities(self) -> list[Capability]:
        caps: list[Capability] = []
        for tool in ("ffmpeg", "ffprobe"):
            v = tool_version(tool)
            caps.append(Capability(id=tool, state="ready" if v else "blocked", detail=v or f"{tool} was not found on PATH."))
        engine = asr_engine()
        if engine:
            model = (f"model {asr.MODEL_NAME} is downloaded." if asr.model_downloaded()
                     else f"model {asr.MODEL_NAME} will be downloaded on first use (~{asr.APPROX_MODEL_BYTES // 1_000_000} MB).")
            detail = f"{engine} is installed; {model}"
        else:
            detail = "No speech-to-text engine is installed (faster-whisper)."
        caps.append(Capability(id="asr", state="ready" if engine else "blocked", detail=detail))
        status = self.claude.cached()
        caps.append(Capability(id="claude", state="ready" if status.state == "online" else "blocked", detail=status.detail))
        caps.append(Capability(
            id="premiere", state="ready" if self.bridge.connected else "optional",
            detail=("Connected." if self.bridge.connected else "Not connected. Needed only to execute an approved plan."),
        ))
        return caps

    def run(self, project_id: str) -> BuildPreflight:
        segments: list[SegmentStatus] = self.media.status(project_id).segments
        parts: list[PreflightPart] = []
        for i, s in enumerate(segments):
            voice = probe_voice(s.voice_over.path) if s.voice_over else VoiceProbe(error="voice_not_selected")
            parts.append(PreflightPart(
                part_id=s.segment_id, order_index=i, name=s.name, voice=voice, footage=scan_footage(s.footage_folder.path),
            ))

        inputs_ok = bool(parts) and all(
            p.voice.error is None and p.voice.exists and p.footage.exists and p.footage.video_files > 0 for p in parts
        )
        caps = self.capabilities()
        self._caps_cache = (time.time(), caps)
        stages = [PipelineStage(id="preflight", state="done", detail="Inputs and tools were checked just now.")]
        if self.pipeline is not None:
            stages += self.pipeline.evaluate(project_id)

        shared = self.shared.status()
        return BuildPreflight(
            project_id=project_id, inputs_ok=inputs_ok, parts=parts,
            total_voice_seconds=round(sum(p.voice.duration_seconds or 0 for p in parts), 3),
            music_folders=len(shared.music), sfx_folders=len(shared.sfx),
            capabilities=caps, skill=skill_info(), stages=stages,
        )
