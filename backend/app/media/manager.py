"""Which parts (footage folder + voice-over) a project is made of. Only paths are recorded:
source files are never copied, moved, renamed or modified."""
import os
import re
import unicodedata
from pathlib import Path
from typing import Optional

from app.core.errors import AppError
from app.media.locations import LocationMemory
from app.media.model_io import new_segment_id, parse_media
from app.media import sources as src
from app.media.shared import SharedMediaManager
from app.projects.manager import ProjectManager
from app.schemas.models import (
    ClimaxGuide, FootageSource, KindOverride, PathStatus, ProjectMedia, ProjectMediaStatus, Segment, SegmentStatus, SourceStatus,
)
from app.storage.file_storage import read_json, write_json_atomic

VOICE_EXTENSIONS = {".mp3", ".wav"}


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def _key(name: str) -> str:
    """Loose name key so 'Su-tu Chau Phi' matches 'su_tu chau phi'."""
    s = name.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


class ProjectMediaManager:
    def __init__(self, projects: ProjectManager, shared: SharedMediaManager, memory: LocationMemory) -> None:
        self.projects = projects
        self.shared = shared
        self.memory = memory

    # ---- persistence ----
    def _load(self, project_id: str) -> tuple[Path, ProjectMedia]:
        file = self.projects.project_dir(project_id) / "media.json"
        try:
            raw = read_json(file)
        except FileNotFoundError:
            return file, ProjectMedia()
        media, music, sfx, was_legacy = parse_media(raw)
        if was_legacy:  # upgrade on disk once; the old file is kept as media.json.bak by write_json_atomic
            self.shared.merge_folders("music", music)
            self.shared.merge_folders("sfx", sfx)
            write_json_atomic(file, media.model_dump())
        return file, media

    def _save(self, project_id: str, file: Path, media: ProjectMedia) -> ProjectMediaStatus:
        write_json_atomic(file, media.model_dump())
        self.projects.touch(project_id)
        return self._status(media)

    @staticmethod
    def _ps(p: str) -> PathStatus:
        return PathStatus(path=p, exists=Path(p).exists())

    def _status(self, media: ProjectMedia) -> ProjectMediaStatus:
        return ProjectMediaStatus(
            mode=media.mode,
            segments=[
                SegmentStatus(
                    segment_id=s.segment_id,
                    name=Path(s.footage_folder).name or s.footage_folder,
                    footage_folder=self._ps(s.footage_folder),
                    voice_over=self._ps(s.voice_over) if s.voice_over else None,
                    sources=[SourceStatus(source_id=x.source_id, path=self._ps(x.path), kind=x.kind, overrides=x.overrides) for x in s.sources],
                    climax=s.climax,
                    climax_provided=src.guide_provided(s),
                    climax_ready=src.climax_ready(s),
                )
                for s in media.segments
            ],
        )

    # ---- validation ----
    @staticmethod
    def _abs(raw: str) -> Path:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            raise AppError("invalid_path", "Path must be absolute.")
        return p

    def _check_voice(self, raw: str) -> Path:
        p = self._abs(raw)
        if not p.is_file():
            raise AppError("file_not_found", "Voice-over file was not found.", 404)
        if p.suffix.lower() not in VOICE_EXTENSIONS:
            raise AppError("unsupported_file", "Voice-over must be an MP3 or WAV file.")
        return p

    @staticmethod
    def _find(media: ProjectMedia, segment_id: str) -> Segment:
        for s in media.segments:
            if s.segment_id == segment_id:
                return s
        raise AppError("segment_not_found", "Part not found.", 404)

    # ---- queries ----
    def status(self, project_id: str) -> ProjectMediaStatus:
        return self._status(self._load(project_id)[1])

    # ---- commands ----
    def add_segment(self, project_id: str, folder: str, voice: Optional[str], kind: str = "own") -> ProjectMediaStatus:
        f = self._abs(folder)
        if not f.is_dir():
            raise AppError("folder_not_found", "Footage folder was not found.", 404)
        v = self._check_voice(voice) if voice else None
        file, media = self._load(project_id)
        if any(_norm(s.footage_folder) == _norm(str(f)) for s in media.segments):
            raise AppError("already_added", "This footage folder is already a part of the project.", 409)
        media.segments.append(Segment(segment_id=new_segment_id(), footage_folder=str(f), voice_over=str(v) if v else None,
                                      sources=[FootageSource(source_id="src_main", path=str(f), kind=kind)]))
        status = self._save(project_id, file, media)
        self.memory.record("footage", str(f), project_id)
        if v:
            self.memory.record("voice", str(v), project_id)
        return status

    def set_voice(self, project_id: str, segment_id: str, raw: str) -> ProjectMediaStatus:
        v = self._check_voice(raw)
        file, media = self._load(project_id)
        self._find(media, segment_id).voice_over = str(v)
        status = self._save(project_id, file, media)
        self.memory.record("voice", str(v), project_id)
        return status

    def clear_voice(self, project_id: str, segment_id: str) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        self._find(media, segment_id).voice_over = None
        return self._save(project_id, file, media)

    def remove_segment(self, project_id: str, segment_id: str) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        self._find(media, segment_id)
        media.segments = [s for s in media.segments if s.segment_id != segment_id]
        return self._save(project_id, file, media)

    def reorder(self, project_id: str, ids: list[str]) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        by_id = {s.segment_id: s for s in media.segments}
        if sorted(ids) != sorted(by_id):
            raise AppError("invalid_order", "The new order must list every part exactly once.")
        media.segments = [by_id[i] for i in ids]
        return self._save(project_id, file, media)

    # ---- footage sources (Own / Stock) and the climax guide ----
    @staticmethod
    def _source(seg: Segment, source_id: str) -> FootageSource:
        for s in seg.sources:
            if s.source_id == source_id:
                return s
        raise AppError("source_not_found", "Footage source not found.", 404)

    @staticmethod
    def _sync_primary(seg: Segment) -> None:
        seg.footage_folder = seg.sources[0].path  # older code and files read the first folder

    def add_source(self, project_id: str, segment_id: str, folder: str, kind: str = "own") -> ProjectMediaStatus:
        f = self._abs(folder)
        if not f.is_dir():
            raise AppError("folder_not_found", "Footage folder was not found.", 404)
        file, media = self._load(project_id)
        seg = self._find(media, segment_id)
        src.check_new_source(seg, str(f))
        seg.sources.append(FootageSource(source_id=src.new_source_id(seg.sources), path=str(f), kind=kind))
        status = self._save(project_id, file, media)
        self.memory.record("footage", str(f), project_id)
        return status

    def set_source_kind(self, project_id: str, segment_id: str, source_id: str, kind: str) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        self._source(self._find(media, segment_id), source_id).kind = kind
        return self._save(project_id, file, media)

    def remove_source(self, project_id: str, segment_id: str, source_id: str) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        seg = self._find(media, segment_id)
        self._source(seg, source_id)
        if len(seg.sources) == 1:
            raise AppError("last_source", "A part needs at least one footage folder. Remove the whole part instead.", 409)
        seg.sources = [s for s in seg.sources if s.source_id != source_id]
        self._sync_primary(seg)
        return self._save(project_id, file, media)

    def set_override(self, project_id: str, segment_id: str, source_id: str, path: str, kind: Optional[str]) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        s = self._source(self._find(media, segment_id), source_id)
        src.check_override(s, path)
        s.overrides = [o for o in s.overrides if src.norm(o.path) != src.norm(path)]
        if kind is not None:
            s.overrides.append(KindOverride(path=str(Path(path)), kind=kind))  # an explicit label for this sub-folder; None removed it above and the folder inherits again
        return self._save(project_id, file, media)

    def set_climax(self, project_id: str, segment_id: str, description: str, from_sentence: Optional[int], to_sentence: Optional[int], sentence_count: Optional[int] = None,
                   from_text: str = "", to_text: str = "", no_climax: bool = False) -> ProjectMediaStatus:
        if no_climax:  # a rest section: no description, no range; the build does not ask for one
            file, media = self._load(project_id)
            self._find(media, segment_id).climax = ClimaxGuide(no_climax=True)
            return self._save(project_id, file, media)
        ft, tt = from_text.strip(), to_text.strip()
        if bool(ft) != bool(tt):
            raise AppError("climax_text_incomplete", "Give both the first and the last sentence of the climax, or neither.", 422)
        if ft:  # the two sentences decide the range once the voice is transcribed; numbers sent with them are not used
            from_sentence = to_sentence = None
        if (from_sentence is None) != (to_sentence is None):
            raise AppError("climax_range_incomplete", "Give both the first and the last sentence of the climax, or neither.", 422)
        if from_sentence is not None and to_sentence is not None:
            if from_sentence > to_sentence:
                raise AppError("climax_range_invalid", "The climax cannot end before it starts.", 422, {"from": from_sentence, "to": to_sentence})
            if sentence_count is not None and to_sentence > sentence_count:
                raise AppError("climax_range_invalid", f"The voice has only {sentence_count} sentences.", 422, {"from": from_sentence, "to": to_sentence, "sentences": sentence_count})
        file, media = self._load(project_id)
        seg = self._find(media, segment_id)
        # the user's own range is the official one (confirmed). A description alone leaves the range to be proposed and confirmed later.
        old = seg.climax
        keep_proposal = (not ft and from_sentence is None and old.range_source == "claude" and old.from_sentence is not None and old.proposal_for == src.description_fingerprint(description))
        if keep_proposal:  # the same description as the proposal was made for: nothing changes, nothing to confirm again
            seg.climax = ClimaxGuide(description=description.strip(), from_sentence=old.from_sentence, to_sentence=old.to_sentence, range_source="claude",
                                     range_confirmed=old.range_confirmed, proposal_for=old.proposal_for, proposal_note=old.proposal_note)
        else:
            seg.climax = ClimaxGuide(description=description.strip(), from_sentence=from_sentence, to_sentence=to_sentence, range_source="user",
                                     range_confirmed=from_sentence is not None or bool(ft), from_text=ft, to_text=tt)
        return self._save(project_id, file, media)

    def propose_climax(self, project_id: str, segment_id: str, from_sentence: int, to_sentence: int, note: str) -> None:
        """Claude's proposal for a part whose guide is a description only. It never replaces the user's own range, and a proposal the user already
        confirmed for the same description is kept (no second confirmation)."""
        file, media = self._load(project_id)
        seg = self._find(media, segment_id)
        c = seg.climax
        fp = src.description_fingerprint(c.description)
        if not c.description.strip() or (c.from_sentence is not None and c.range_source == "user"):
            return
        if c.range_source == "claude" and c.range_confirmed and c.proposal_for == fp and c.from_sentence is not None:
            return
        seg.climax = ClimaxGuide(description=c.description, from_sentence=from_sentence, to_sentence=to_sentence, range_source="claude", range_confirmed=False,
                                 proposal_for=fp, proposal_note=note)
        self._save(project_id, file, media)

    def confirm_climax(self, project_id: str, segment_id: str) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        seg = self._find(media, segment_id)
        c = seg.climax
        if c.from_sentence is None or c.to_sentence is None:
            raise AppError("climax_nothing_to_confirm", "There is no sentence range to confirm yet.", 409)
        if c.range_source == "claude" and c.proposal_for != src.description_fingerprint(c.description):
            raise AppError("climax_proposal_stale", "The description changed after Claude proposed this range. Run the story step again.", 409)
        c.range_confirmed = True
        return self._save(project_id, file, media)

    def confirm_own_order(self, project_id: str, segment_id: str) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        seg = self._find(media, segment_id)
        seg.own_order_confirmed_for = src.own_order(seg)["fingerprint"]
        return self._save(project_id, file, media)

    def own_order(self, project_id: str, segment_id: str) -> dict:
        return src.own_order(self._find(self._load(project_id)[1], segment_id))

    def set_mode(self, project_id: str, mode: str) -> ProjectMediaStatus:
        file, media = self._load(project_id)
        if media.mode == mode:
            return self._status(media)
        if mode == "legacy":
            raise AppError("mode_downgrade_refused", "A project that uses milestone 2 does not go back to the old behaviour.", 409)
        media.mode = "milestone2"
        return self._save(project_id, file, media)

    def library(self, project_id: str, segment_id: str) -> dict:
        return src.library(self._find(self._load(project_id)[1], segment_id))

    def segment(self, project_id: str, segment_id: str) -> Segment:
        return self._find(self._load(project_id)[1], segment_id)

    # ---- helpers for the UI ----
    def suggest_voice(self, project_id: str, folder: str) -> Optional[str]:
        """Find an MP3/WAV named like the footage folder: inside it, next to it, or in the last voice folder."""
        _, media = self._load(project_id)
        used = {_norm(s.voice_over) for s in media.segments if s.voice_over}
        wanted = _key(Path(folder).name)
        if not wanted:
            return None
        dirs = [Path(folder), Path(folder).parent]
        last = self.memory.get("voice", project_id)
        if last:
            dirs.append(Path(last))
        seen: set[str] = set()
        for d in dirs:
            if _norm(str(d)) in seen:
                continue
            seen.add(_norm(str(d)))
            try:
                for entry in sorted(os.scandir(d), key=lambda e: e.name.lower()):
                    p = Path(entry.path)
                    if entry.is_file() and p.suffix.lower() in VOICE_EXTENSIONS and _key(p.stem) == wanted and _norm(str(p)) not in used:
                        return str(p)
            except OSError:
                continue
        return None
