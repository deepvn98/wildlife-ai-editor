"""Music and SFX folders are shared by every project, so they live in the workspace settings file."""
import os
from pathlib import Path
from typing import Optional

from app.core.config import SCHEMA_VERSION
from app.core.errors import AppError
from app.schemas.models import PathStatus, SharedMediaStatus
from app.storage.file_storage import read_json, write_json_atomic
from app.workspace.manager import WorkspaceManager


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


class SharedMediaManager:
    def __init__(self, workspace: WorkspaceManager) -> None:
        self.ws = workspace

    def _file(self) -> Path:
        return self.ws.require_path() / "settings" / "app-settings.json"

    def _read(self) -> dict:
        try:
            data = read_json(self._file())
        except FileNotFoundError:
            data = {}
        data.setdefault("schema_version", SCHEMA_VERSION)
        data.setdefault("shared_media", {}).setdefault("music", [])
        data["shared_media"].setdefault("sfx", [])
        data.setdefault("last_dirs", {})
        return data

    def _write(self, data: dict) -> None:
        write_json_atomic(self._file(), data)

    # ---- folders ----
    def status(self) -> SharedMediaStatus:
        sm = self._read()["shared_media"]
        ps = lambda p: PathStatus(path=p, exists=Path(p).exists())  # noqa: E731
        return SharedMediaStatus(music=[ps(p) for p in sm["music"]], sfx=[ps(p) for p in sm["sfx"]])

    def add_folder(self, kind: str, raw: str) -> SharedMediaStatus:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            raise AppError("invalid_path", "Path must be absolute.")
        if not p.is_dir():
            raise AppError("folder_not_found", "Folder was not found.", 404)
        data = self._read()
        folders: list[str] = data["shared_media"][kind]
        if any(_norm(f) == _norm(str(p)) for f in folders):
            raise AppError("already_added", "This folder has already been added.", 409)
        folders.append(str(p))
        self._write(data)
        return self.status()

    def merge_folders(self, kind: str, paths: list[str]) -> None:
        """Used by the v1 -> v2 migration: add folders without validation, skipping duplicates."""
        if not paths:
            return
        data = self._read()
        folders: list[str] = data["shared_media"][kind]
        for p in paths:
            if not any(_norm(f) == _norm(p) for f in folders):
                folders.append(p)
        self._write(data)

    def remove_folder(self, kind: str, raw: str) -> SharedMediaStatus:
        data = self._read()
        folders: list[str] = data["shared_media"][kind]
        keep = [f for f in folders if _norm(f) != _norm(raw)]
        if len(keep) == len(folders):
            raise AppError("folder_not_in_list", "Folder is not in the list.", 404)
        data["shared_media"][kind] = keep
        self._write(data)
        return self.status()

    # ---- remembered dialog location ----
    def last_dir(self, kind: str) -> Optional[str]:
        return self._read()["last_dirs"].get(kind)

    def set_last_dir(self, kind: str, path: str) -> None:
        data = self._read()
        data["last_dirs"][kind] = path
        self._write(data)
