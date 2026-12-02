"""'Save project' flow: persist the project, make sure Premiere is up, then create/open its .prproj."""
import asyncio
import re
import unicodedata
from pathlib import Path
from typing import Any, Optional

from app.core.config import SCHEMA_VERSION
from app.core.errors import AppError
from app.media.manager import ProjectMediaManager
from app.premiere import launcher
from app.premiere.bridge import PremiereBridge
from app.projects.manager import ProjectManager
from app.storage.file_storage import read_json, write_json_atomic
from app.workspace.manager import now_iso

LAUNCH_TIMEOUT = 150.0  # Premiere can take a while to start, and its panel has to open and connect
PANEL_RETURN_TIMEOUT = 90.0  # after a project is opened Premiere may close the panel; the helper in Premiere opens it again


def slugify(name: str) -> str:
    s = name.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")
    return s[:40] or "project"


class PremiereLinker:
    def __init__(self, projects: ProjectManager, media: ProjectMediaManager, bridge: PremiereBridge) -> None:
        self.projects = projects
        self.media = media
        self.bridge = bridge
        self._lock = asyncio.Lock()  # one save/open at a time

    # ---- requirements ----
    def check_media(self, project_id: str) -> None:
        """Needs at least one part, and every part needs both its footage folder and its voice-over on disk."""
        segments = self.media.status(project_id).segments
        incomplete = []
        for i, seg in enumerate(segments, start=1):
            problems = []
            if not seg.footage_folder.exists:
                problems.append("footage")
            if not (seg.voice_over and seg.voice_over.exists):
                problems.append("voice_over")
            if problems:
                incomplete.append({"index": i, "name": seg.name, "problems": problems})
        if not segments or incomplete:
            raise AppError(
                "missing_media",
                "The project has no parts yet." if not segments else "Some parts are missing a footage folder or voice-over.",
                422,
                {"no_segments": not segments, "incomplete": incomplete},
            )

    # ---- integration.json ----
    def _integration_file(self, project_id: str) -> Path:
        return self.projects.project_dir(project_id) / "premiere" / "integration.json"

    def _read_integration(self, project_id: str) -> dict[str, Any]:
        try:
            return read_json(self._integration_file(project_id))
        except FileNotFoundError:
            return {"schema_version": SCHEMA_VERSION}

    def prproj_path(self, project_id: str) -> Path:
        info = self._read_integration(project_id)
        if info.get("prproj_path"):
            return Path(info["prproj_path"])
        name = self.projects.get(project_id).project.name
        return self.projects.project_dir(project_id) / "premiere" / f"{slugify(name)}_{project_id}.prproj"

    # ---- save ----
    def save_project(self, project_id: str) -> dict[str, Any]:
        """'Save project': validate the inputs and stamp the save time. Never touches Premiere."""
        self.check_media(project_id)
        self.projects.touch(project_id)  # every edit is already on disk; this records the explicit save
        return {"saved": True, "parts": len(self.media.status(project_id).segments), "saved_at": now_iso()}

    # ---- create/open the .prproj in Premiere (used by the build flow once a plan is approved) ----
    async def save_and_open(self, project_id: str) -> dict[str, Any]:
        self.check_media(project_id)

        async with self._lock:
            self.projects.touch(project_id)  # data is already on disk; this stamps the save time
            path = self.prproj_path(project_id)
            await self._ensure_premiere(path if path.exists() else None)
            result = await self._request_with_reconnect("openOrCreateProject", {"path": str(path), "create": not path.exists()}, timeout=90.0)
            state = result.get("state")
            if state == "blocked":
                if result.get("reason") == "untitled":
                    raise AppError("premiere_untitled_project_open", "Premiere has an unsaved project that was never saved to a file. Save it (or close it) in Premiere first.", 409)
                raise AppError(
                    "premiere_other_project_open",
                    "Premiere has another project open and it could not be saved. Save or close it in Premiere first.",
                    409,
                    {"open_project": result.get("openProject")},
                )
            if state in ("opened", "created"):
                await self._wait_panel_back(path)  # opening a project can close the panel; make sure it is back and the right project is open

            info = self._read_integration(project_id)
            info.update({"schema_version": SCHEMA_VERSION, "prproj_path": str(path), "state": "linked", "linked_at": now_iso()})
            write_json_atomic(self._integration_file(project_id), info)
            return {"state": state, "prproj_path": str(path)}

    async def _request_with_reconnect(self, cmd: str, args: dict, timeout: float, tries: int = 4) -> Any:
        """Premiere closes and reopens the panel while it opens a project, which drops the connection. Wait for the panel and ask again."""
        for attempt in range(tries):
            try:
                return await self.bridge.request(cmd, args, timeout=timeout)
            except AppError as e:
                if e.code not in ("premiere_disconnected", "premiere_not_connected") or attempt == tries - 1:
                    raise
                await self._ensure_premiere()

    async def _ensure_premiere(self, project: Optional[Path] = None) -> None:
        """Premiere running with the panel connected: nothing to do. Not running: start it. Running without the panel: wait for the panel
        (the helper installed in Premiere opens it) and, if it never comes, say how to open it by hand."""
        if self.bridge.connected:
            return
        if not launcher.is_running():
            exe = launcher.find_exe()
            if not exe:
                raise AppError("premiere_not_found", "Adobe Premiere Pro was not found on this computer.", 404)
            launcher.launch(exe, str(project) if project else None)
        deadline = asyncio.get_running_loop().time() + LAUNCH_TIMEOUT
        while not self.bridge.connected:
            if asyncio.get_running_loop().time() > deadline:
                if launcher.is_running():
                    raise AppError(
                        "premiere_panel_not_connected",
                        "Premiere is running but the ANM Video Assistant panel is not connected. In Premiere open Window > Extensions > ANM Video Assistant, then run this step again.",
                        504,
                    )
                raise AppError("premiere_connect_timeout", "Premiere did not start in time. Check for a sign-in or dialog window, then try again.", 504)
            await asyncio.sleep(0.5)

    async def _wait_panel_back(self, path: Path) -> None:
        """After a project was opened: wait until the panel answers again and reports that this very project is the open one."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + PANEL_RETURN_TIMEOUT
        last = None
        while True:
            try:
                info = await self.bridge.request("ping", timeout=8.0)
                last = info.get("project")
                if str(last or "").lower() == path.name.lower():
                    return
            except AppError:
                pass  # the panel is closed or reloading for the moment
            if loop.time() > deadline:
                raise AppError(
                    "premiere_panel_lost",
                    "The project was opened but the ANM Video Assistant panel did not come back. In Premiere open Window > Extensions > ANM Video Assistant, then run this step again.",
                    504,
                    {"open_project": last},
                )
            await asyncio.sleep(1.0)
