"""verify_locked: may later steps (SFX) rely on this lock right now?

    VALID         the current, complete, verified reading has exactly the locked fingerprint
    CHANGED       the reading is trustworthy and the fingerprint differs: the picture changed
    UNVERIFIABLE  no trustworthy comparison is possible (no lock, corrupt lock, Premiere unreachable, wrong project/sequence, incomplete reading, unverifiable visuals)

The decision uses the project, the sequence, the lock version, the lock state and the fingerprint of ONE current readback. The label on the screen is never consulted.
Matching of individual clips (changes.full_report) only EXPLAINS a difference; an ambiguous match never turns a valid lock into a failure, and never decides VALID/CHANGED.
"""
from typing import Optional

from app.picturelock import changes
from app.picturelock import fingerprint as fp

VALID, CHANGED, UNVERIFIABLE = "VALID", "CHANGED", "UNVERIFIABLE"


def _result(result: str, reasons: list[dict], **kw) -> dict:
    return {"result": result, "reasons": reasons, **kw}


def _r(code: str, message: str, **kw) -> dict:
    return {"code": code, "message": message, **kw}


def explain_difference(lock_clips: list[dict], current_clips: list[dict], lock: dict, current: dict) -> dict:
    """What changed, as far as the matcher can tell. Clips that cannot be matched with certainty are listed as ambiguous and are never assigned."""
    from app.picturelock.snapshot import canonical_clips  # the same lattice rule as the fingerprint

    tb = lock["sequence"]["timebase_ticks"]
    rep = changes.full_report(canonical_clips(lock_clips, tb), canonical_clips(current_clips, tb), changes.overwrite_explained)
    brief = changes.brief
    parts = {}
    sq_l, sq_c = lock["sequence"], current["sequence"]
    if (sq_l["timebase_ticks"], sq_l["width"], sq_l["height"]) != (sq_c["timebase_ticks"], sq_c["width"], sq_c["height"]):
        parts["sequence_settings"] = {"locked": [sq_l["timebase_ticks"], sq_l["width"], sq_l["height"]], "now": [sq_c["timebase_ticks"], sq_c["width"], sq_c["height"]]}
    out_l, out_c = lock["video_track_output"], current["video_track_output"]
    tracks = {k: {"locked": out_l.get(k), "now": out_c.get(k)} for k in sorted(set(out_l) | set(out_c)) if out_l.get(k) != out_c.get(k)}
    if tracks:
        parts["video_track_output"] = {f"V{int(k) + 1}": v for k, v in tracks.items()}
    ambiguous = rep["ambiguous"] + [{"kind": "id_changed_unverified", **x} for x in rep["ambiguous_identity"]]
    return {"counts": {k: v for k, v in rep["counts"].items() if v}, "accounting_closed": rep["accounting"]["closed"], "unresolved_by_matcher": len(ambiguous), "ambiguous": ambiguous[:20],
            "added": [brief(c) for c in (rep["added"] + rep["duplicates"])[:30]], "deleted": rep["deleted"][:30], "replaced": rep["replaced"][:30], "changed": rep["changed"][:60], "splits": rep["splits"][:20],
            "rippled": rep["rippled"][:30], "other": parts,
            "note": "The fingerprint decides whether the timeline changed; this list only explains it. Clips that cannot be matched with certainty are listed under 'ambiguous' and are not assigned."}


def verify_locked(lock: Optional[dict], current: Optional[dict], *, lock_state: str = "locked", expected_version: Optional[int] = None, read_error: Optional[dict] = None) -> dict:
    """lock: a loaded, integrity-checked lock document (or None). current: snapshot.build_current of ONE fresh readback (or None when reading failed, with read_error)."""
    if lock is None:
        return _result(UNVERIFIABLE, [_r("not_locked", "There is no Picture Lock to verify.")])
    base = {"lock_version": lock["lock_version"], "locked_fingerprint": lock["fingerprint"]["value"]}
    if lock_state != "locked" or lock.get("state", "locked") != "locked":
        return _result(UNVERIFIABLE, [_r("lock_not_in_force", "The lock is not in the Locked state.")], **base)
    if expected_version is not None and int(expected_version) != int(lock["lock_version"]):
        return _result(UNVERIFIABLE, [_r("lock_version_mismatch", f"The caller expects lock version {expected_version} but version {lock['lock_version']} is in force.")], **base)
    if read_error is not None or current is None:
        return _result(UNVERIFIABLE, [read_error or _r("no_reading", "No current reading of the timeline is available.")], **base)
    if lock["fingerprint"].get("schema") != fp.FINGERPRINT_SCHEMA or lock["fingerprint"].get("algorithm") != fp.ALGORITHM:
        return _result(UNVERIFIABLE, [_r("fingerprint_schema", f"Lock version {lock['lock_version']} was made with fingerprint schema {lock['fingerprint'].get('schema')}; the current schema is {fp.FINGERPRINT_SCHEMA}. "
                                      "It is not reinterpreted: use Re-lock to make a new version with the current schema (the old version is kept).")], **base)
    rb = current["readback"]
    if not rb["complete"]:
        return _result(UNVERIFIABLE, [_r(p["code"], p["message"]) for p in rb["problems"]] or [_r("readback_incomplete", "The current reading is incomplete.")], **base)
    if current["project"]["path_norm"] != lock["project"]["path_norm"]:
        return _result(UNVERIFIABLE, [_r("wrong_project", f"Premiere has {current['project']['path']} open; the lock is for {lock['project']['path']}.")], **base)
    if current["sequence"]["id"] != lock["sequence"]["id"]:
        return _result(UNVERIFIABLE, [_r("wrong_sequence", f"The open sequence is {current['sequence']['name']} ({current['sequence']['id']}); the lock is for {lock['sequence']['name']} ({lock['sequence']['id']}).")], **base)
    if current["blockers"]:
        return _result(UNVERIFIABLE, [_r(b["code"], b["message"]) for b in current["blockers"][:30]], blockers=current["blockers"], **base)
    if current["fingerprint"] is None:
        return _result(UNVERIFIABLE, [_r("no_fingerprint", "A fingerprint could not be computed from the current reading.")], **base)
    now = current["fingerprint"]["value"]
    if now == lock["fingerprint"]["value"]:
        return _result(VALID, [], current_fingerprint=now, clips_now=len(current["clips"]), **base)
    return _result(CHANGED, [_r("fingerprint_differs", "The picture on the timeline is no longer the locked one.")], current_fingerprint=now, clips_now=len(current["clips"]),
                   difference=explain_difference(lock["clips"], current["clips"], lock, current), **base)
