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
    sfx = data.setdefault("sfx", {})
    sfx.setdefault("library_path", None)  # the folder with the sound effects (read only, never changed)
    sfx.setdefault("analysis_python", None)  # python.exe of the local analysis environment (torch, ultralytics, transformers); None = look in the usual places
    sfx.setdefault("voice_gain_db", 10.0)  # the narration is set to this Volume > Level when the SFX are written (null = leave the narration alone); restored when the SFX are removed
    sfx.setdefault("yolo_weights", None)  # yolov8s.pt; None = next to the analysis environment
    return data


def update_claude(**changes: Any) -> dict[str, Any]:
    with _lock:
        data = load()
        data["claude"].update(changes)
        write_json_atomic(_file(), data)
        return data["claude"]


def update_sfx(**changes: Any) -> dict[str, Any]:
    with _lock:
        data = load()
        data["sfx"].update(changes)
        write_json_atomic(_file(), data)
        return data["sfx"]


__all__ = ["load", "update_claude", "update_sfx", "BOOTSTRAP_FILENAME"]
