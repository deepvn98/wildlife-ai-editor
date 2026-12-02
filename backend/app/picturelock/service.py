"""Picture Lock service: Lock, Check Timeline, Re-lock and the status shown in the UI.

It reads Premiere only, through the existing bridge (command `readTimeline`), and writes only inside the project's own folder.
Nothing runs in the background: a reading happens when the user asks, or when a later step calls `verify_current` before relying on the lock.
"""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from app.core.errors import AppError
from app.picturelock import analysis_link, fingerprint as fp
from app.picturelock.readback import PictureLockError, assemble, classify_bridge_error, read_pages
from app.picturelock.snapshot import LIMITS, build_current
from app.picturelock.store import LockStore
from app.picturelock.verify import CHANGED, UNVERIFIABLE, VALID, verify_locked

NOT_LOCKED, READING, LOCKED, TIMELINE_CHANGED, LOCK_FAILED = "Not Locked", "Reading", "Locked", "Timeline Changed", "Lock Failed"
SCHEMA_VERSION = 1


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class PictureLockService:
    def __init__(self, projects: Any, bridge: Any):
        self.projects, self.bridge = projects, bridge
        self._reading: dict[str, dict] = {}
        self._guards: dict[str, asyncio.Lock] = {}

    # ---- helpers
    def _dir(self, pid: str) -> Path:
        return self.projects.project_dir(pid)

    def store(self, pid: str) -> LockStore:
        return LockStore(self._dir(pid))

    def _voice_files(self, pid: str) -> set[str]:
        return {fp.norm_path(str(p)) for p in self._dir(pid).glob("parts/*/audio/*.wav")}

    @contextmanager
    def _busy(self, pid: str, operation: str) -> Iterator[None]:
        if pid in self._reading:
            raise PictureLockError("busy", f"Another Picture Lock operation ({self._reading[pid]['operation']}) is still reading Premiere.")
        self._reading[pid] = {"operation": operation, "since": stamp()}
        try:
            yield
        finally:
            self._reading.pop(pid, None)

    async def _open_project(self) -> dict:
        try:
            return await self.bridge.request("getProjectInfo", timeout=30.0)
        except AppError as e:
            raise classify_bridge_error(e) from None

    async def _read(self, pid: str, allow_project: str, expect_sequence_id: Optional[str]) -> dict:
        pages = await read_pages(self.bridge, allow_project, expect_sequence_id)
        return build_current(assemble(pages), voice_files=self._voice_files(pid))

    # ---- lock / re-lock
    async def lock(self, pid: str) -> dict:
        return await self._lock_or_relock(pid, "lock", False)

    async def relock(self, pid: str, allow_target_change: bool = False) -> dict:
        return await self._lock_or_relock(pid, "relock", allow_target_change)

    async def _lock_or_relock(self, pid: str, operation: str, allow_target_change: bool) -> dict:
        store = self.store(pid)
        try:
            with self._busy(pid, operation):
                previous = None
                try:
                    previous = store.load() if store.current() else None
                except PictureLockError as e:
                    if operation == "lock":
                        raise
                    previous = None
                    store.log_attempt({"at": stamp(), "operation": operation, "ok": False, "note": f"the previous lock is unusable ({e.code}); a new version is being made", "error": e.as_dict()})
                if operation == "lock" and previous is not None:
                    raise PictureLockError("already_locked", "This project already has a Picture Lock. Use Check Timeline, or Re-lock to make a new version.")
                if operation == "relock" and previous is None and not store.versions():
                    raise PictureLockError("not_locked", "There is no earlier lock; use Picture Lock.")
                info = await self._open_project()
                path = info.get("path")
                if not path:
                    raise PictureLockError("no_project", "Premiere has no saved project open (an untitled project cannot be locked).")
                expect = None
                if previous is not None and not allow_target_change:
                    if fp.norm_path(path) != previous["project"]["path_norm"]:
                        raise PictureLockError("wrong_project", f"Premiere has {path} open; the lock is for {previous['project']['path']}. Open that project, or confirm the change of project.",
                                               {"open": path, "locked": previous["project"]["path"], "can_confirm_target_change": True})
                    expect = previous["sequence"]["id"]
                cur = await self._read(pid, path, expect)
                self._require_lockable(cur)
                doc = self._document(pid, cur, info, previous, operation, allow_target_change)
                version = store.write_new(doc)
                saved = store.load(version)
                result = {"ok": True, "operation": operation, "lock_version": version, "unchanged_from_previous": bool(previous and previous["fingerprint"]["value"] == saved["fingerprint"]["value"])}
            result["status"] = self.status(pid)  # after the 'Reading' marker is gone
            return result
        except PictureLockError as e:
            return self._failed(pid, operation, e)
        except AppError as e:
            return self._failed(pid, operation, PictureLockError("storage_error", e.message, {"code": e.code}))
        except OSError as e:
            return self._failed(pid, operation, PictureLockError("storage_error", f"The lock could not be written: {e}"))

    def _failed(self, pid: str, operation: str, e: PictureLockError) -> dict:
        if e.code == "busy":
            return {"ok": False, "operation": operation, "error": e.as_dict(), "status": self.status(pid)}
        self.store(pid).log_attempt({"at": stamp(), "operation": operation, "ok": False, "error": e.as_dict()})
        return {"ok": False, "operation": operation, "error": e.as_dict(), "status": self.status(pid)}

    @staticmethod
    def _require_lockable(cur: dict) -> None:
        rb = cur["readback"]
        if not rb["complete"]:
            probs = rb["problems"]
            first = "; ".join(p["message"] for p in probs[:3])
            raise PictureLockError("readback_incomplete", f"The timeline was not read completely ({rb['clips_read']} of {rb['clips_expected']} video+audio clips): {first}", {"problems": probs[:50], "clips_read": rb["clips_read"], "clips_expected": rb["clips_expected"]})
        if cur["blockers"] or cur["fingerprint"] is None:
            b = cur["blockers"]
            first = "; ".join(x["message"] for x in b[:3])
            raise PictureLockError("unverifiable_picture", f"The picture cannot be verified, so it was not locked ({len(b)} reason(s)): {first}", {"blockers": b[:80], "count": len(b)})

    def _document(self, pid: str, cur: dict, info: dict, previous: Optional[dict], operation: str, target_changed: bool) -> dict:
        clips = cur["clips"]
        summary = analysis_link.link(clips, analysis_link.load_index(self._dir(pid)))
        footage = [c for c in clips if c["clip_class"] == "footage"]
        return {"schema_version": SCHEMA_VERSION, "kind": "picture_lock", "state": "locked", "project_id": pid, "locked_at": stamp(), "operation": operation,
                "project": {**cur["project"], "name": info.get("name")}, "sequence": cur["sequence"], "previous_version": previous["lock_version"] if previous else None,
                "previous_fingerprint": previous["fingerprint"]["value"] if previous else None, "target_changed_by_user": bool(previous and target_changed and (
                    previous["project"]["path_norm"] != cur["project"]["path_norm"] or previous["sequence"]["id"] != cur["sequence"]["id"])),
                "fingerprint": cur["fingerprint"], "readback": cur["readback"], "video_track_output": cur["video_track_output"], "clips": clips,
                "counts": {"video_clips": len(clips), "footage_clips": len(footage), "adjustment_layers": len(clips) - len(footage), "disabled_clips": sum(1 for c in clips if c["disabled"]),
                           "footage_files": summary["footage_files"], "files_needing_analysis": summary["files_needing_analysis"], "files_unverified": summary["files_unverified"],
                           "clips_source_rate_unverified": cur["source_rate_unverified_clips"]},
                "analysis": summary, "audio_inventory": cur["audio_inventory"], "blockers": [], "limits": LIMITS}

    # ---- check / verify
    async def check(self, pid: str) -> dict:
        res = await self._verify(pid, "check", None)
        return {"ok": True, "operation": "check", "verify": res, "status": self.status(pid)}

    async def verify_current(self, pid: str, expected_version: Optional[int] = None, with_audio: bool = False) -> dict:
        """What later steps (SFX) call before using the lock: a fresh readback, then verify_locked. Anything but VALID means: do not use the lock.
        `with_audio` also returns the audio inventory of that SAME fresh readback (where the Voice really is now), read-only and never stored: it is not part of the verdict or of the lock."""
        return await self._verify(pid, "verify", expected_version, with_audio)

    async def _verify(self, pid: str, operation: str, expected_version: Optional[int], with_audio: bool = False) -> dict:
        store = self.store(pid)
        try:
            with self._busy(pid, operation):
                try:
                    lock = store.load() if store.current() else None
                except PictureLockError as e:
                    res = verify_locked(None, None)
                    res["reasons"] = [{"code": e.code, "message": e.message}]
                    return self._record(pid, res)
                if lock is None:
                    return self._record(pid, verify_locked(None, None))
                cur, err = None, None
                try:
                    cur = await self._read(pid, lock["project"]["path"], lock["sequence"]["id"])
                except PictureLockError as e:
                    err = {"code": e.code, "message": e.message}
                res = verify_locked(lock, cur, expected_version=expected_version, read_error=err)
                rec = self._record(pid, res)
                if with_audio and cur:
                    rec = {**rec, "audio_inventory": cur.get("audio_inventory")}
                return rec
        except PictureLockError as e:  # busy
            return {"result": UNVERIFIABLE, "reasons": [{"code": e.code, "message": e.message}]}

    def _record(self, pid: str, res: dict) -> dict:
        res = {**res, "at": stamp()}
        slim = {k: v for k, v in res.items() if k != "blockers"}
        self.store(pid).save_check(slim)
        return res

    # ---- status (no Premiere access)
    def status(self, pid: str) -> dict:
        store = self.store(pid)
        error: Optional[dict] = None
        lock: Optional[dict] = None
        try:
            lock = store.load() if store.current() else None
        except PictureLockError as e:
            error = e.as_dict()
        att, chk = store.last_attempt(), store.last_check()
        events: list[tuple[str, str]] = []
        if lock:
            events.append((lock["locked_at"], LOCKED))
        if att and not att.get("ok", False) and att.get("operation") in ("lock", "relock") and att.get("error", {}).get("code") != "busy":
            events.append((att["at"], LOCK_FAILED))
        if chk and lock and chk.get("lock_version") == lock["lock_version"] and chk.get("result") in (VALID, CHANGED):
            events.append((chk["at"], LOCKED if chk["result"] == VALID else TIMELINE_CHANGED))
        state = max(events)[1] if events else NOT_LOCKED
        if error and not lock:
            state = LOCK_FAILED
        reading = self._reading.get(pid)
        out: dict[str, Any] = {"state": READING if reading else state, "reading": reading, "error": error, "limits": LIMITS}
        if state == LOCK_FAILED and att:
            out["error"] = att.get("error")
            out["failed_operation"] = att.get("operation")
            out["failed_at"] = att.get("at")
        if lock:
            out["lock"] = {"version": lock["lock_version"], "locked_at": lock["locked_at"], "project_path": lock["project"]["path"], "project_name": lock["project"].get("name"), "sequence_name": lock["sequence"]["name"],
                           "sequence_id": lock["sequence"]["id"], "fps": lock["sequence"]["fps"], "fingerprint": lock["fingerprint"]["value"], "counts": lock["counts"], "previous_version": lock["previous_version"],
                           "audio_tracks": len(lock["audio_inventory"]["tracks"]), "app_managed_audio_tracks": lock["audio_inventory"]["app_managed_tracks"], "covers": lock["fingerprint"]["covers"],
                           "does_not_cover": lock["fingerprint"]["does_not_cover"]}
            out["versions"] = store.versions()
        if chk:
            out["last_check"] = chk
            out["verification"] = {"verified": bool(lock and chk.get("lock_version") == lock["lock_version"] and chk.get("result") == VALID), "last_result": chk.get("result"),
                                   "unverifiable_reasons": chk.get("reasons") if chk.get("result") == UNVERIFIABLE else None}
        return out
