"""App-wide constants and the location of the tiny bootstrap file.

The bootstrap file lives in %APPDATA% and stores ONLY the workspace path.
All business data lives inside the user-selected workspace.
"""
import os
from pathlib import Path

APP_NAME = "WildlifeAIEditor"
APP_VERSION = "0.1.0"
SCHEMA_VERSION = 1
BOOTSTRAP_FILENAME = "bootstrap.json"

# Optional shared secret supplied by Electron; when set, every request must carry it.
APP_TOKEN = os.environ.get("WAE_TOKEN") or None


def bootstrap_dir() -> Path:
    base = os.environ.get("WAE_BOOTSTRAP_DIR") or os.environ.get("APPDATA") or str(Path.home() / ".config")
    path = Path(base)
    return path if os.environ.get("WAE_BOOTSTRAP_DIR") else path / APP_NAME
