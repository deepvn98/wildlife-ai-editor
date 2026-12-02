"""Per-machine settings (not per-workspace).

The path to claude.exe differs between computers, and a workspace can be copied or synced to another
machine, so this lives next to the bootstrap file in %APPDATA%\\WildlifeAIEditor, never in the workspace.
"""
import threading
from typing import Any

from app.core.config import BOOTSTRAP_FILENAME, SCHEMA_VERSION, bootstrap_dir
from app.storage.file_storage import read_json, write_json_atomic

FILENAME = "machine-settings.json"
_lock = threading.Lock()


def _file():
    return bootstrap_dir() / FILENAME


def load() -> dict[str, Any]:
    try:
        data = read_json(_file())
    except FileNotFoundError:
        data = {}
    except Exception:
        data = {}  # unreadable settings must never stop the app from starting
    data.setdefault("schema_version", SCHEMA_VERSION)
    claude = data.setdefault("claude", {})
    claude.setdefault("mode", "none")  # none | cli | api
    claude.setdefault("cli_path", None)  # None = auto-detect
    claude.setdefault("model", "claude-sonnet-5-5")  # model used for the editing analysis
    claude.setdefault("effort", "medium")  # low | medium | high | xhigh | max
    return data


def update_claude(**changes: Any) -> dict[str, Any]:
    with _lock:
        data = load()
        data["claude"].update(changes)
        write_json_atomic(_file(), data)
        return data["claude"]


__all__ = ["load", "update_claude", "BOOTSTRAP_FILENAME"]
