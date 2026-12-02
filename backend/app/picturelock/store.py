"""Versioned, immutable storage of Picture Lock snapshots inside the project folder: <project>/premiere/picture_lock/

    lock_v0001.json, lock_v0002.json ...   one file per lock version; written once (exclusive), then made read-only; never rewritten
    current.json                           the pointer to the version in force (atomic replace) with the file's sha256
    attempts.jsonl                         every lock / re-lock attempt that failed, with its reason
    last_check.json                        the most recent Check Timeline result

A new version is created only by a complete, verified reading. If anything fails while it is being written, the previous version stays current.
"""
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any, Optional

from app.picturelock import fingerprint as fp
from app.picturelock.readback import PictureLockError
from app.storage.file_storage import write_json_atomic


class LockStore:
    def __init__(self, project_dir: Path):
        self.dir = Path(project_dir) / "premiere" / "picture_lock"

    # ---- paths
    def file(self, version: int) -> Path:
        return self.dir / f"lock_v{version:04d}.json"

    @property
    def current_file(self) -> Path:
        return self.dir / "current.json"

    # ---- reading
    def versions(self) -> list[int]:
        out = []
        for p in self.dir.glob("lock_v*.json"):
            try:
                out.append(int(p.stem.split("_v")[1]))
            except (IndexError, ValueError):
                pass
        return sorted(out)

    def current(self) -> Optional[dict]:
        try:
            return json.loads(self.current_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            raise PictureLockError("lock_pointer_corrupt", "The Picture Lock pointer file (current.json) cannot be read.") from None

    def load(self, version: Optional[int] = None) -> dict:
        """A lock version, checked for integrity: the stored fingerprint must be reproducible from the stored clips."""
        if version is None:
            cur = self.current()
            if cur is None:
                raise PictureLockError("not_locked", "No Picture Lock exists for this project.")
            version = int(cur["version"])
        p = self.file(version)
        try:
            raw = p.read_bytes()
            doc = json.loads(raw.decode("utf-8"))
        except FileNotFoundError:
            raise PictureLockError("lock_missing", f"Lock version {version} is listed but its file is missing.") from None
        except (OSError, ValueError):
            raise PictureLockError("lock_corrupt", f"Lock version {version} cannot be read.") from None
        cur = self.current()
        if cur and int(cur["version"]) == version and cur.get("sha256") and cur["sha256"] != hashlib.sha256(raw).hexdigest():
            raise PictureLockError("lock_corrupt", f"Lock version {version} was modified after it was written (sha256 differs).")
        try:
            sq = doc["sequence"]
            again = fp.compute(doc["clips"], {int(k): bool(v) for k, v in doc["video_track_output"].items()}, sq["timebase_ticks"], sq["width"], sq["height"], schema=doc["fingerprint"]["schema"])
        except Exception:
            raise PictureLockError("lock_corrupt", f"Lock version {version} has an unusable structure.") from None
        if again["value"] != doc["fingerprint"]["value"]:
            raise PictureLockError("lock_corrupt", f"Lock version {version}: the stored fingerprint does not match its stored clips.")
        return doc

    # ---- writing
    def next_version(self) -> int:
        v = self.versions()
        return (v[-1] + 1) if v else 1

    def write_new(self, doc: dict) -> int:
        """Creates the next version. The version file is written once and made read-only; current.json is replaced atomically afterwards.
        If the pointer cannot be updated the new file is removed again: the previous version stays in force."""
        self.dir.mkdir(parents=True, exist_ok=True)
        version = self.next_version()
        doc = {**doc, "lock_version": version}
        data = (json.dumps(doc, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        target = self.file(version)
        if target.exists():
            raise PictureLockError("lock_version_exists", f"Lock version {version} already exists; snapshots are never overwritten.")
        tmp = target.with_suffix(".tmp")
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
            os.chmod(target, stat.S_IREAD)
            self._set_current({"version": version, "file": target.name, "fingerprint": doc["fingerprint"]["value"], "sha256": hashlib.sha256(data).hexdigest(), "locked_at": doc["locked_at"]})
        except BaseException:
            for p in (tmp, target):
                try:
                    if p.exists():
                        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
                        p.unlink()
                except OSError:
                    pass
            raise
        return version

    def _set_current(self, pointer: dict) -> None:
        write_json_atomic(self.current_file, pointer)

    def log_attempt(self, entry: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / "attempts.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def last_attempt(self) -> Optional[dict]:
        try:
            lines = (self.dir / "attempts.jsonl").read_text(encoding="utf-8").strip().splitlines()
            return json.loads(lines[-1]) if lines else None
        except (OSError, ValueError):
            return None

    def save_check(self, result: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.dir / "last_check.json", result)

    def last_check(self) -> Optional[dict]:
        try:
            return json.loads((self.dir / "last_check.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
