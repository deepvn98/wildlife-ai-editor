"""Safe JSON persistence: atomic writes, .bak recovery, per-process write lock."""
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from app.core.errors import AppError

_lock = threading.RLock()

# Windows (or antivirus scanning a freshly written file) can briefly refuse to open/replace a file another
# handle still holds. That is transient, so retry a few times before reporting a real problem.
_RETRIES = 6
_BACKOFF = 0.03


def _retry(action, what: str):
    for attempt in range(_RETRIES):
        try:
            return action()
        except PermissionError as e:
            if attempt == _RETRIES - 1:
                raise AppError("not_writable", f"Cannot write {what}: {e}", 500) from e
            time.sleep(_BACKOFF * (2 ** attempt))


def _write_tmp(tmp: Path, payload: str, newline=None) -> None:
    with open(tmp, "w", encoding="utf-8", newline=newline) as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())


def write_json_atomic(path: Path, data: Any) -> None:
    """Write to a temp file, fsync, keep the previous version as .bak, then replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with _lock:
        _retry(lambda: _write_tmp(tmp, payload), path.name)
        if path.exists():
            try:
                # Only promote the current file to .bak if it is itself valid JSON,
                # so a corrupt file never overwrites a good backup.
                json.loads(path.read_text(encoding="utf-8"))
                shutil.copy2(path, path.with_name(path.name + ".bak"))
            except (OSError, ValueError):
                pass
        _retry(lambda: os.replace(tmp, path), path.name)


def write_text_atomic(path: Path, text: str) -> None:
    """Same temp-file-then-replace discipline as write_json_atomic, for plain text artifacts."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with _lock:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)


def read_json(path: Path) -> Any:
    """Read JSON; on corruption fall back to .bak. Never deletes or rewrites the bad file."""
    path = Path(path)
    with _lock:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise
        except (OSError, ValueError) as primary:
            bak = path.with_name(path.name + ".bak")
            if bak.exists():
                try:
                    return json.loads(bak.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
            raise AppError("corrupt_file", f"Cannot read {path.name}: {primary}", 500) from primary
