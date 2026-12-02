"""Where every pipeline artifact lives inside a project folder (see the skill's output contract)."""
import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from app.core.errors import AppError
from app.storage.file_storage import read_json


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def fingerprint(obj: Any) -> str:
    """Short stable hash of any JSON-able value; used to decide whether a stored result is still valid."""
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()[:24]


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_optional(path: Path) -> Optional[Any]:
    try:
        return read_json(path)
    except FileNotFoundError:
        return None
    except AppError:
        return None  # an unreadable artifact counts as missing, so its stage simply runs again


class Paths:
    def __init__(self, project_dir: Path) -> None:
        self.root = Path(project_dir)

    # project level
    @property
    def pipeline(self) -> Path: return self.root / "pipeline.json"
    @property
    def ai_calls(self) -> Path: return self.root / "ai" / "calls"
    @property
    def story_map(self) -> Path: return self.root / "analysis" / "master_story_map.json"
    @property
    def draft(self) -> Path: return self.root / "plans" / "draft"
    @property
    def approved(self) -> Path: return self.root / "plans" / "approved"
    @property
    def master_voice_timeline(self) -> Path: return self.draft / "master_voice_timeline.json"
    @property
    def master_editing_plan(self) -> Path: return self.draft / "master_editing_plan.json"
    @property
    def review_report(self) -> Path: return self.draft / "review_report.json"
    @property
    def missing_footage(self) -> Path: return self.draft / "missing_footage.json"
    @property
    def sequence_review(self) -> Path: return self.draft / "sequence_review.json"
    @property
    def approval(self) -> Path: return self.approved / "approval.json"
    @property
    def execution(self) -> Path: return self.root / "premiere" / "execution.json"
    @property
    def build_log(self) -> Path: return self.root / "premiere" / "build_log.jsonl"
    @property
    def media_registry(self) -> Path: return self.root / "premiere" / "media_registry.json"

    # part level
    def part(self, part_id: str) -> Path: return self.root / "parts" / part_id
    def beats(self, part_id: str) -> Path: return self.part(part_id) / "analysis" / "narrative_beats.json"
    def footage_analysis(self, part_id: str) -> Path: return self.part(part_id) / "analysis" / "footage_analysis.json"
    def clips_dir(self, part_id: str) -> Path: return self.part(part_id) / "analysis" / "clips"
    def frames_dir(self, part_id: str) -> Path: return self.part(part_id) / "cache" / "frames"
    def pacing_plan(self, part_id: str) -> Path: return self.part(part_id) / "plans" / "voice_pacing_plan.json"
    def pacing_pass_a(self, part_id: str) -> Path: return self.part(part_id) / "plans" / "pacing_pass_a.json"
    def voice_timeline(self, part_id: str) -> Path: return self.part(part_id) / "plans" / "voice_timeline.json"
    def action_sequences(self, part_id: str) -> Path: return self.part(part_id) / "plans" / "action_sequences.json"
    def visual_plan(self, part_id: str) -> Path: return self.part(part_id) / "plans" / "visual_plan.json"
    def gap_schedule(self, part_id: str) -> Path: return self.part(part_id) / "plans" / "gap_schedule.json"
    def edited_voice(self, part_id: str) -> Path: return self.part(part_id) / "audio" / "edited_voice.wav"
    def transcript(self, part_id: str) -> Path: return self.part(part_id) / "transcription" / "transcript.json"
    def alignment(self, part_id: str) -> Path: return self.part(part_id) / "transcription" / "audio_alignment.json"
