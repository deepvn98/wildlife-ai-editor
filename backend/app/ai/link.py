"""Connection between the app and Claude, either a local Claude Code or an Anthropic API key.

Status checks cost no tokens: Claude Code is checked with `claude auth status`, the API key by listing
models. Results are cached so the UI can poll cheaply; a stale cache is refreshed in the background.
"""
import threading
import time
from pathlib import Path
from typing import Optional

from app.ai import api_key, claude_cli, machine_settings
from app.core.errors import AppError
from app.schemas.models import ClaudeCandidate, ClaudeInfo, ClaudeTestResult, ComponentStatus

STALE_AFTER = 120.0  # seconds


class ClaudeLink:
    def __init__(self) -> None:
        self._candidates: Optional[list[claude_cli.Candidate]] = None
        self._state: Optional[ComponentStatus] = None
        self._checked_at = 0.0
        self._refreshing = False
        self._lock = threading.Lock()

    # ---- settings ----
    @property
    def settings(self) -> dict:
        return machine_settings.load()["claude"]

    # ---- detection ----
    def candidates(self, rescan: bool = False) -> list[claude_cli.Candidate]:
        if self._candidates is None or rescan:
            self._candidates = claude_cli.find_candidates()
        return self._candidates

    def resolve_cli(self) -> Optional[str]:
        """The chosen claude, or (automatic mode) the best detected one."""
        chosen = self.settings.get("cli_path")
        if chosen and Path(chosen).is_file():
            return chosen
        # No chosen path, or it no longer exists (an editor extension keeps its binary in a versioned folder and deletes the old one when it updates):
        # fall back to the best detected Claude Code instead of reporting "not found".
        found = self.candidates(rescan=bool(chosen))
        return found[0].path if found else None

    # ---- status ----
    def _compute(self) -> ComponentStatus:
        s = self.settings
        mode = s["mode"]
        if mode == "none":
            return ComponentStatus(state="not_configured", code="not_configured", detail="Claude is not linked.")
        if mode == "cli":
            path = self.resolve_cli()
            if not path:
                return ComponentStatus(state="error", code="cli_not_found", detail="Claude Code was not found on this computer.")
            version = claude_cli.version_of(path)
            if not version:
                return ComponentStatus(state="error", code="cli_not_runnable", detail=f"Cannot run {path}")
            st = claude_cli.auth_status(path)
            if st is None:
                return ComponentStatus(state="error", code="cli_status_unreadable", detail="Could not read the Claude Code login status.")
            if not st.get("loggedIn"):
                return ComponentStatus(state="error", code="cli_not_logged_in", detail="Claude Code is not signed in.")
            return ComponentStatus(state="online", code="ok", detail=f"Claude Code {version} ({st.get('authMethod', 'signed in')})")
        # mode == "api"
        key = api_key.get_key()
        if not key:
            return ComponentStatus(state="not_configured", code="api_key_missing", detail="No API key saved.")
        ok, code = api_key.check_key(key)
        if ok:
            return ComponentStatus(state="online", code="ok", detail="Anthropic API key is valid.")
        return ComponentStatus(state="error", code=code, detail="The API key was rejected." if code == "api_key_invalid" else "Could not reach api.anthropic.com.")

    def refresh(self) -> ComponentStatus:
        state = self._compute()
        with self._lock:
            self._state, self._checked_at, self._refreshing = state, time.time(), False
        return state

    def cached(self) -> ComponentStatus:
        """Never blocks: returns the last known status and refreshes it in the background when stale."""
        with self._lock:
            state, age, busy = self._state, time.time() - self._checked_at, self._refreshing
            needs = state is None or age > STALE_AFTER
            if needs and not busy:
                self._refreshing = True
            else:
                needs = False
        if needs:
            threading.Thread(target=self.refresh, daemon=True).start()
        if state is None:
            return ComponentStatus(state="offline", code="checking", detail="Checking…") if self.settings["mode"] != "none" else ComponentStatus(state="not_configured", code="not_configured")
        return state

    # ---- API ----
    def info(self) -> ClaudeInfo:
        s = self.settings
        return ClaudeInfo(
            mode=s["mode"],
            cli_path=s.get("cli_path"),
            model=s.get("model") or "claude-sonnet-5-5",
            effort=s.get("effort") or "medium",
            candidates=[ClaudeCandidate(path=c.path, version=c.version, source=c.source) for c in self.candidates()],
            has_api_key=bool(api_key.get_key()),
            status=self.refresh(),
        )

    def update(self, mode: str, cli_path: Optional[str], model: Optional[str] = None, effort: Optional[str] = None) -> ClaudeInfo:
        if cli_path:
            if not Path(cli_path).is_file():
                raise AppError("file_not_found", "That file does not exist.", 404)
            if not claude_cli.version_of(cli_path):
                raise AppError("not_claude", "That file is not Claude Code (it did not answer to --version).")
        changes = {"mode": mode, "cli_path": cli_path or None}
        if model:
            changes["model"] = model.strip()
        if effort:
            changes["effort"] = effort
        machine_settings.update_claude(**changes)
        return self.info()

    def rescan(self) -> ClaudeInfo:
        self.candidates(rescan=True)
        return self.info()

    def save_key(self, key: str) -> ClaudeInfo:
        api_key.set_key(key)
        return self.info()

    def remove_key(self) -> ClaudeInfo:
        api_key.delete_key()
        return self.info()

    def test(self) -> ClaudeTestResult:
        started = time.monotonic()
        mode = self.settings["mode"]
        if mode == "none":
            return ClaudeTestResult(ok=False, code="not_configured")
        if mode == "api":
            key = api_key.get_key()
            if not key:
                return ClaudeTestResult(ok=False, code="api_key_missing")
            ok, code = api_key.check_key(key)
            self.refresh()
            return ClaudeTestResult(ok=ok, code="ok" if ok else code, elapsed_ms=int((time.monotonic() - started) * 1000))

        status = self.refresh()
        path = self.resolve_cli()
        if status.state != "online" or not path:
            return ClaudeTestResult(ok=False, code=status.code or "cli_not_found", detail=status.detail)
        version = claude_cli.version_of(path)
        result = claude_cli.ping(path)  # the only call that spends (a very small amount of) usage
        return ClaudeTestResult(
            ok=result.ok, code="ok" if result.ok else "ping_failed", detail=result.reply if result.ok else result.error,
            elapsed_ms=result.elapsed_ms, version=version,
        )
