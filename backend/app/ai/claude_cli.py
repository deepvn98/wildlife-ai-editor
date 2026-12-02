"""Finding and talking to a locally installed Claude Code (`claude`) in headless mode."""
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_STRIP = re.compile(r"^(CLAUDECODE|CLAUDE_CODE|CLAUDE_AGENT)", re.IGNORECASE)
PING_MODEL = "claude-haiku-5-5"  # the connection test only needs *an* answer, so use the cheapest model
IDE_DIRS = (".vscode", ".vscode-insiders", ".cursor", ".windsurf", ".vscode-oss")


def clean_env() -> dict[str, str]:
    """Environment for the child `claude`: drop variables that mark it as a nested Claude Code session."""
    return {k: v for k, v in os.environ.items() if not _STRIP.match(k)}


def _run(args: list[str], timeout: float, cwd: Optional[str] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        cwd=cwd, env=clean_env(), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
    )


@dataclass
class Candidate:
    path: str
    version: str
    source: str  # path | install | ide:<folder> | manual


def version_of(path: str) -> Optional[str]:
    """Version string if `path` really is Claude Code, else None."""
    try:
        out = _run([path, "--version"], timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\d+\.\d+\.\d+\S*", out)
    return m.group(0) if m and "claude" in out.lower() else None


def _version_key(p: str):
    m = re.search(r"claude-code-(\d+)\.(\d+)\.(\d+)", p)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def _raw_candidates() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    on_path = shutil.which("claude")
    if on_path:
        found.append((on_path, "path"))
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    local, roaming = os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")
    for p in (
        home / ".local" / "bin" / "claude.exe",
        Path(local) / "Programs" / "claude" / "claude.exe" if local else None,
        Path(roaming) / "npm" / "claude.cmd" if roaming else None,
    ):
        if p and p.is_file():
            found.append((str(p), "install"))
    # Extensions bundle their own binary in a versioned folder; take the newest per editor.
    for ide in IDE_DIRS:
        pattern = str(home / ide / "extensions" / "anthropic.claude-code-*" / "resources" / "native-binary" / "claude.exe")
        matches = sorted(glob.glob(pattern), key=_version_key, reverse=True)
        if matches:
            found.append((matches[0], f"ide:{ide}"))
    return found


def find_candidates() -> list[Candidate]:
    seen: set[str] = set()
    out: list[Candidate] = []
    for path, source in _raw_candidates():
        key = os.path.normcase(os.path.realpath(path))
        if key in seen:
            continue
        seen.add(key)
        v = version_of(path)
        if v:
            out.append(Candidate(path=path, version=v, source=source))
    return out


def auth_status(path: str) -> Optional[dict]:
    """`claude auth status` prints JSON and costs no tokens."""
    try:
        proc = _run([path, "auth", "status"], timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    text = proc.stdout.strip()
    try:
        return json.loads(text[text.index("{"):])
    except (ValueError, json.JSONDecodeError):
        return None


@dataclass
class PingResult:
    ok: bool
    reply: str
    error: Optional[str]
    elapsed_ms: int


def ping(path: str) -> PingResult:
    """One tiny real request. Tools are disabled and it runs in an empty temp folder, so it cannot touch any files."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="wae_claude_ping_") as cwd:
        try:
            proc = _run(
                [path, "-p", "Reply with exactly: OK", "--output-format", "json", "--model", PING_MODEL, "--tools", "", "--no-session-persistence"],
                timeout=90, cwd=cwd,
            )
        except subprocess.TimeoutExpired:
            return PingResult(False, "", "Timed out after 90 seconds.", int((time.monotonic() - started) * 1000))
        except (OSError, subprocess.SubprocessError) as e:
            return PingResult(False, "", str(e), int((time.monotonic() - started) * 1000))
    elapsed = int((time.monotonic() - started) * 1000)
    text = proc.stdout.strip()
    try:
        data = json.loads(text[text.index("{"):])
    except (ValueError, json.JSONDecodeError):
        return PingResult(False, "", (proc.stderr.strip() or text or f"Exit code {proc.returncode}")[:300], elapsed)
    reply = str(data.get("result") or "").strip()
    if data.get("is_error") or not reply:
        return PingResult(False, reply, reply or "Claude Code returned an error.", elapsed)
    return PingResult(True, reply, None, elapsed)
