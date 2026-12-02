import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.core.config import BOOTSTRAP_FILENAME, SCHEMA_VERSION, bootstrap_dir
from app.core.errors import AppError
from app.schemas.models import WorkspaceFile, WorkspaceInfo
from app.storage.file_storage import read_json, write_json_atomic

SUBDIRS = ("projects", "settings", "cache", "logs")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class WorkspaceManager:
    def __init__(self) -> None:
        self._path: Optional[Path] = None
        self._load_bootstrap()

    # ---- bootstrap (only holds the workspace path) ----
    def _bootstrap_file(self) -> Path:
        return bootstrap_dir() / BOOTSTRAP_FILENAME

    def _load_bootstrap(self) -> None:
        f = self._bootstrap_file()
        if not f.exists():
            return
        try:
            data = read_json(f)
            p = data.get("workspace_path")
            self._path = Path(p) if p else None
        except Exception:
            self._path = None  # unreadable bootstrap => treat as first run

    def _save_bootstrap(self) -> None:
        write_json_atomic(
            self._bootstrap_file(),
            {"schema_version": SCHEMA_VERSION, "workspace_path": str(self._path)},
        )

    # ---- state ----
    @property
    def path(self) -> Optional[Path]:
        return self._path

    def require_path(self) -> Path:
        info = self.info()
        if not info.configured:
            raise AppError("workspace_not_configured", "No workspace has been selected.", 409)
        if not info.valid:
            raise AppError("workspace_invalid", info.error or "Workspace is not accessible.", 409)
        assert self._path is not None
        return self._path

    def info(self) -> WorkspaceInfo:
        if self._path is None:
            return WorkspaceInfo(configured=False)
        p = self._path
        base = dict(configured=True, path=str(p), onedrive_warning="onedrive" in str(p).lower())
        if not p.is_dir():
            return WorkspaceInfo(**base, valid=False, error="Workspace folder was not found. Select it again.")
        try:
            ws = WorkspaceFile(**read_json(p / "workspace.json"))
        except FileNotFoundError:
            return WorkspaceInfo(**base, valid=False, error="workspace.json is missing in this folder.")
        except Exception as e:  # corrupt / invalid schema
            return WorkspaceInfo(**base, valid=False, error=f"workspace.json is unreadable: {e}")
        projects = p / "projects"
        count = sum(1 for d in projects.iterdir() if d.is_dir()) if projects.is_dir() else 0
        return WorkspaceInfo(**base, name=ws.name, valid=True, project_count=count)

    # ---- select / initialise ----
    def select(self, raw_path: str) -> WorkspaceInfo:
        p = Path(raw_path).expanduser()
        if not p.is_absolute():
            raise AppError("invalid_path", "Workspace path must be absolute.")
        if p.exists() and not p.is_dir():
            raise AppError("invalid_path", "The selected path is a file, not a folder.")
        if not p.exists():
            if not p.parent.is_dir():
                raise AppError("invalid_path", "Parent folder does not exist.")
            try:
                p.mkdir()
            except OSError as e:
                raise AppError("not_writable", f"Cannot create folder: {e}") from e

        # Never overwrite existing data: only create what is missing. There is no separate "is it writable?"
        # probe: if a real write is refused, the error says so.
        try:
            for sub in SUBDIRS:
                (p / sub).mkdir(exist_ok=True)
            wfile = p / "workspace.json"
            if not wfile.exists():
                write_json_atomic(
                    wfile,
                    WorkspaceFile(workspace_id=uuid.uuid4().hex, name=p.name or "Workspace", created_at=now_iso()).model_dump(),
                )
            else:
                WorkspaceFile(**read_json(wfile))  # validate; raises if corrupt without touching it
            settings = p / "settings" / "app-settings.json"
            if not settings.exists():
                write_json_atomic(settings, {"schema_version": SCHEMA_VERSION})
        except PermissionError as e:
            raise AppError("not_writable", f"Cannot write to this folder: {e}") from e

        self._path = p
        self._save_bootstrap()
        return self.info()
