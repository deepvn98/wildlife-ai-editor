"""Remembers where the user last picked media so the next file dialog opens next to it.

Rule: after choosing `a/b/c` the next dialog opens in `a/b` (the parent), so sibling folders
are one click away. For a file `a/b/vo.wav` it opens in `a/b`.
Footage/voice are remembered per project; music/sfx are shared across projects.
"""
import os
from pathlib import Path
from typing import Optional

from app.core.config import SCHEMA_VERSION
from app.media.shared import SharedMediaManager
from app.projects.manager import ProjectManager
from app.storage.file_storage import read_json, write_json_atomic

PROJECT_KINDS = ("footage", "voice")
SHARED_KINDS = ("music", "sfx")


def resolve_existing(path: Optional[str]) -> Optional[str]:
    """The path itself if it is an existing folder, else its nearest existing ancestor."""
    if not path:
        return None
    p = Path(path)
    for candidate in (p, *p.parents):
        try:
            if candidate.is_dir():
                return str(candidate)
        except OSError:
            continue
    return None


class LocationMemory:
    def __init__(self, projects: ProjectManager, shared: SharedMediaManager) -> None:
        self.projects = projects
        self.shared = shared

    def _settings_file(self, project_id: str) -> Path:
        return self.projects.project_dir(project_id) / "settings.json"

    def _read_project(self, project_id: str) -> dict:
        try:
            data = read_json(self._settings_file(project_id))
        except FileNotFoundError:
            data = {}
        data.setdefault("schema_version", SCHEMA_VERSION)
        data.setdefault("last_dirs", {})
        return data

    def record(self, kind: str, chosen: str, project_id: Optional[str] = None) -> None:
        parent = os.path.dirname(os.path.normpath(chosen))
        if not parent:
            return
        if kind in SHARED_KINDS:
            self.shared.set_last_dir(kind, parent)
        elif project_id:
            data = self._read_project(project_id)
            data["last_dirs"][kind] = parent
            data["last_dirs"]["any"] = parent
            write_json_atomic(self._settings_file(project_id), data)

    def get(self, kind: str, project_id: Optional[str] = None) -> Optional[str]:
        project = self._read_project(project_id)["last_dirs"] if project_id else {}
        if kind in SHARED_KINDS:
            other = "sfx" if kind == "music" else "music"
            order = [self.shared.last_dir(kind), self.shared.last_dir(other), project.get("any")]
        else:
            order = [project.get(kind), project.get("any"), self.shared.last_dir("music"), self.shared.last_dir("sfx")]
        for candidate in order:
            found = resolve_existing(candidate)
            if found:
                return found
        return None
