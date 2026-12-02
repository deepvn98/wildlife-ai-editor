"""Live readback of the Premiere timeline through the EXISTING bridge (command `readTimeline` of the production panel; read-only).

`read_pages` asks Premiere page by page (one track per request) and returns the raw pages. `assemble` merges them and checks that the reading is complete.
Nothing here writes to Premiere, and a failed, partial or inconsistent reading is an error, never a lock.
"""
from typing import Any, Optional

from app.core.errors import AppError

READ_TIMEOUT = 60.0  # seconds per page; a slow page is reported, not waited out


class PictureLockError(Exception):
    """A specific, user-visible reason (code + message + details), never a bare 'failed'."""

    def __init__(self, code: str, message: str, details: Optional[dict] = None):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.details = code, message, details or {}

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "details": self.details}


def classify_bridge_error(e: AppError) -> PictureLockError:
    msg = str(e.message)
    table = (("WRONG_PROJECT", "wrong_project", "Premiere has a different project open than the one that is locked."),
             ("WRONG_SEQUENCE", "wrong_sequence", "Premiere has a different sequence open than the one that is locked."),
             ("NO_ACTIVE_SEQUENCE", "no_sequence", "No sequence is open in the project. Open the locked sequence in Premiere."),
             ("NO_PROJECT", "no_project", "Premiere has no project open."))
    if "Lệnh không tồn tại" in msg or "readTimeline" in msg and "tồn tại" in msg:
        return PictureLockError("panel_outdated", "The ANM Video Assistant panel installed in Premiere is older than the app and cannot read the timeline for Picture Lock. "
                                "Run anm-premiere-panel\\install.ps1, then restart Premiere (or close and reopen the panel).", {"premiere": msg})
    for key, code, text in table:
        if key in msg:
            return PictureLockError(code, f"{text} ({msg})", {"premiere": msg})
    mapping = {"premiere_not_connected": "premiere_not_connected", "premiere_disconnected": "premiere_disconnected", "premiere_timeout": "premiere_timeout"}
    code = mapping.get(e.code, "premiere_error")
    return PictureLockError(code, msg, {"bridge_code": e.code})


async def read_pages(bridge: Any, allow_project: str, expect_sequence_id: Optional[str] = None, timeout: float = READ_TIMEOUT) -> list[dict]:
    """Header first (no track), then one page per video and per audio track, all tied to the same project path and sequence id."""
    async def ask(args: dict) -> dict:
        try:
            return await bridge.request("readTimeline", {"allow_project": allow_project, **args}, timeout=timeout)
        except AppError as e:
            raise classify_bridge_error(e) from None

    header = await ask({"expect_sequence_id": expect_sequence_id})
    sid = header.get("sequence_id")
    if not isinstance(sid, str) or not sid:
        raise PictureLockError("sequence_id_unreadable", "Premiere did not return the sequence id, so the reading cannot be tied to a sequence.")
    pages = [header]
    for kind, count in (("V", header.get("video_track_count", 0)), ("A", header.get("audio_track_count", 0))):
        for i in range(int(count)):
            p = await ask({"expect_sequence_id": sid, "track": kind, "index": i})
            if p.get("sequence_id") != sid or p.get("project_path") != header.get("project_path"):
                raise PictureLockError("sequence_changed_during_read", "The open sequence or project changed while the timeline was being read. Nothing was locked.")
            pages.append(p)
    return pages


def _err(x: Any) -> bool:
    return isinstance(x, dict) and "_err" in x


def assemble(pages: list[dict]) -> dict:
    """Merge the pages and judge completeness. Returns {header, video_tracks, audio_tracks, clips_expected, clips_read, complete, problems}."""
    if not pages:
        raise PictureLockError("readback_empty", "Premiere returned no data.")
    head = pages[0]
    problems: list[dict] = []
    for f in ("name", "timebase_ticks", "width", "height"):
        if _err(head.get(f)) or head.get(f) is None:
            problems.append({"code": "header_unreadable", "message": f"The sequence field '{f}' could not be read.", "field": f})
    video, audio = [], []
    expected = read = 0
    for p in pages[1:]:
        for t in p.get("tracks", []):
            (video if t["kind"] == "V" else audio).append(t)
            n = t.get("num_items")
            if not isinstance(n, int):
                problems.append({"code": "clip_count_unreadable", "message": f"Premiere did not report how many clips track {t['kind']}{t['index'] + 1} holds.", "track": f"{t['kind']}{t['index'] + 1}"})
                continue
            expected += n
            read += t.get("clips_read", 0)
            if t.get("clips_read", 0) != n:
                problems.append({"code": "clip_count_mismatch", "message": f"Track {t['kind']}{t['index'] + 1}: Premiere reports {n} clips but only {t.get('clips_read', 0)} could be read.",
                                 "track": f"{t['kind']}{t['index'] + 1}", "reported": n, "read": t.get("clips_read", 0)})
            for e in t.get("read_errors", []):
                problems.append({"code": "clip_unreadable", "message": f"Track {t['kind']}{t['index'] + 1}, clip {e.get('index')}: {e.get('err')}", "track": f"{t['kind']}{t['index'] + 1}"})
    if len(video) != int(head.get("video_track_count", 0)) or len(audio) != int(head.get("audio_track_count", 0)):
        problems.append({"code": "track_count_mismatch", "message": "Not every video/audio track was read."})
    return {"header": head, "video_tracks": sorted(video, key=lambda t: t["index"]), "audio_tracks": sorted(audio, key=lambda t: t["index"]), "clips_expected": expected, "clips_read": read,
            "complete": not problems and expected == read, "problems": problems}
