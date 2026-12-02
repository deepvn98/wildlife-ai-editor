"""Shim: the implementation lives in backend/app/picturelock/changes.py (shared with the Picture Lock feature)."""
import sys
from pathlib import Path

_BACKEND = str(Path(__file__).resolve().parents[2] / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.picturelock.changes import *  # noqa: E402,F401,F403
from app.picturelock import changes as _impl  # noqa: E402

globals().update({k: v for k, v in vars(_impl).items() if not k.startswith("__")})
