"""Parsing of media.json, including the one-way upgrade from schema v1.

v1: {"voice_over": {"path"}, "media_sources": {"footage": [...], "music": [...], "sfx": [...]}}
v3 adds "mode", per-part "sources" (Own / Stock folders) and "climax"; a v1/v2 file is read as mode "legacy".
v2: {"schema_version": 2, "segments": [{"segment_id", "footage_folder", "voice_over"}]}
Music/SFX folders from v1 become shared (workspace-level) and are returned separately.
"""
import uuid
from typing import Any

from app.schemas.models import ProjectMedia, Segment


def new_segment_id() -> str:
    return f"seg_{uuid.uuid4().hex[:8]}"


def parse_media(raw: dict[str, Any]) -> tuple[ProjectMedia, list[str], list[str], bool]:
    """Returns (media, legacy_music, legacy_sfx, was_legacy)."""
    if raw.get("schema_version", 1) >= 2 and "media_sources" not in raw:
        if raw.get("schema_version", 2) < 3:
            raw = {**raw, "mode": raw.get("mode", "legacy"), "schema_version": 3}  # a part list saved before milestone 2 keeps its behaviour until the user switches it
        return ProjectMedia(**raw), [], [], False

    sources = raw.get("media_sources") or {}
    footage: list[str] = list(sources.get("footage") or [])
    voice = (raw.get("voice_over") or {}).get("path")
    segments = [
        Segment(segment_id=new_segment_id(), footage_folder=f, voice_over=voice if i == 0 else None)
        for i, f in enumerate(footage)
    ]
    return (
        ProjectMedia(mode="legacy", segments=segments),
        list(sources.get("music") or []),
        list(sources.get("sfx") or []),
        True,
    )
