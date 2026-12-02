import re
import uuid
from pathlib import Path

from send2trash import send2trash

from app.core.config import SCHEMA_VERSION
from app.core.errors import AppError
from app.media.model_io import parse_media
from app.schemas.models import (
    ProjectCreate,
    ProjectDetail,
    ProjectMedia,
    ProjectModel,
    ProjectPatch,
    ProjectSummary,
)
from app.storage.file_storage import read_json, write_json_atomic
from app.workspace.manager import WorkspaceManager, now_iso

PROJECT_SUBDIRS = (
    "ai/conversations",
    "ai/editing_plans",
    "ai/tasks",
    "premiere",
    "cache/thumbnails",
    "cache/waveforms",
    "cache/metadata",
    "logs",
)
ID_RE = re.compile(r"^prj_[0-9a-f]{12}$")


class ProjectManager:
    def __init__(self, workspace: WorkspaceManager) -> None:
        self.ws = workspace

    def _root(self) -> Path:
        return self.ws.require_path() / "projects"

    def _dir(self, project_id: str) -> Path:
        if not ID_RE.match(project_id):  # also blocks path traversal
            raise AppError("invalid_project_id", "Invalid project id.", 400)
        d = self._root() / project_id
        if not (d / "project.json").exists():
            raise AppError("project_not_found", "Project not found.", 404)
        return d

    def project_dir(self, project_id: str) -> Path:
        return self._dir(project_id)

    def touch(self, project_id: str) -> None:
        d = self._dir(project_id)
        project = self._read(d).model_copy(update={"updated_at": now_iso()})
        write_json_atomic(d / "project.json", project.model_dump())

    def _read(self, d: Path) -> ProjectModel:
        return ProjectModel(**read_json(d / "project.json"))

    # ---- queries ----
    def list(self) -> list[ProjectSummary]:
        root = self._root()
        out: list[ProjectSummary] = []
        for d in sorted(p for p in root.iterdir() if p.is_dir()):
            if not (d / "project.json").exists():
                continue
            try:
                m = self._read(d)
                out.append(ProjectSummary(**m.model_dump(include={"project_id", "name", "created_at", "updated_at", "status"})))
            except Exception as e:
                out.append(ProjectSummary(project_id=d.name, name=d.name, created_at="", updated_at="", status="corrupt", error=str(e)))
        out.sort(key=lambda s: s.updated_at, reverse=True)
        return out

    def get(self, project_id: str) -> ProjectDetail:
        d = self._dir(project_id)
        try:
            media = parse_media(read_json(d / "media.json"))[0]  # in-memory upgrade only; MediaManager persists it
        except FileNotFoundError:
            media = ProjectMedia()
        return ProjectDetail(project=self._read(d), media=media)

    # ---- commands ----
    def create(self, body: ProjectCreate) -> ProjectDetail:
        root = self._root()
        project_id = f"prj_{uuid.uuid4().hex[:12]}"
        d = root / project_id
        d.mkdir()
        for sub in PROJECT_SUBDIRS:
            (d / sub).mkdir(parents=True, exist_ok=True)
        ts = now_iso()
        project = ProjectModel(project_id=project_id, name=body.name.strip(), created_at=ts, updated_at=ts)
        media = ProjectMedia()
        write_json_atomic(d / "media.json", media.model_dump())
        write_json_atomic(d / "settings.json", {"schema_version": SCHEMA_VERSION})
        write_json_atomic(d / "premiere" / "integration.json", {"schema_version": SCHEMA_VERSION})
        write_json_atomic(d / "project.json", project.model_dump())  # written last: marks project as valid
        return ProjectDetail(project=project, media=media)

    def update(self, project_id: str, patch: ProjectPatch) -> ProjectDetail:
        d = self._dir(project_id)
        project = self._read(d)
        changes = patch.model_dump(exclude_none=True)
        if "name" in changes:
            changes["name"] = changes["name"].strip()
            if not changes["name"]:
                raise AppError("invalid_name", "Project name cannot be empty.")
        project = project.model_copy(update={**changes, "updated_at": now_iso()})
        write_json_atomic(d / "project.json", project.model_dump())
        return self.get(project_id)

    def delete(self, project_id: str) -> None:
        d = self._dir(project_id)
        send2trash(str(d))  # recoverable: goes to the Recycle Bin
