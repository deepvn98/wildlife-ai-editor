"""From a complete readback to a normalised timeline snapshot with its fingerprint and the list of reasons the picture cannot be verified.

`build_current` is used both for locking (the result is stored as an immutable version) and for checking (the result is compared with the lock).
A timeline that contains anything whose displayed result this feature cannot verify gets `blockers`; such a timeline is never locked.
"""
from typing import Any, Optional

from app.picturelock import fingerprint as fp
from app.picturelock.readback import _err

SNAPSHOT_SCHEMA = 1

LIMITS = [
    "Only the intrinsic Opacity and Motion components are read. Any other component (an effect, Lumetri, a time-remapping component) blocks the lock.",
    "Keyframed properties, transitions and nested sequences block the lock: their displayed result is not verified.",
    "Freeze frames and multicam clips have no separate flag in the Premiere API; they are noticed only when they show up as an extra component, a keyframed property or a nested sequence.",
    "The output (eye icon) state of a video track is read with Track.isMuted(); that this follows the eye icon has not yet been confirmed on a real project.",
    "Audio is inventoried only (to avoid overwriting the Voice later); it is not part of the fingerprint.",
]


def _ticks(t: Any) -> Optional[int]:
    if _err(t) or not isinstance(t, dict) or _err(t.get("ticks")) or t.get("ticks") is None:
        return None
    try:
        return int(t["ticks"])
    except (TypeError, ValueError):
        return None


def _blocker(code: str, message: str, **kw: Any) -> dict:
    return {"code": code, "message": message, **kw}


def normalise_clip(raw: dict, track_index: int, track_enabled: bool, blockers: list[dict]) -> Optional[dict]:
    """One raw video clip -> the normalised record, or None (with blockers) when a field that the picture depends on cannot be read."""
    where = f"V{track_index + 1}"
    name = raw.get("name") if not _err(raw.get("name")) else "(unreadable name)"
    start, end, i_, o_ = _ticks(raw.get("start")), _ticks(raw.get("end")), _ticks(raw.get("in_point")), _ticks(raw.get("out_point"))
    pi = raw.get("project_item") or {}
    media_raw = pi.get("media_path")
    ok = True
    for label, v in (("timeline start/end", None if None in (start, end) else 1), ("source In/Out", None if None in (i_, o_) else 1), ("media path", None if _err(media_raw) or not media_raw else 1),
                     ("speed", None if _err(raw.get("speed")) or raw.get("speed") is None else 1), ("reverse", None if _err(raw.get("reversed")) or raw.get("reversed") is None else 1),
                     ("disabled state", None if _err(raw.get("disabled")) or raw.get("disabled") is None else 1), ("adjustment-layer flag", None if _err(raw.get("adjustment")) or raw.get("adjustment") is None else 1)):
        if v is None:
            ok = False
            blockers.append(_blocker("visual_unreadable", f"{where} clip \"{name}\": {label} could not be read, so the picture cannot be verified.", track=where, clip=name, node_id=raw.get("node_id") if not _err(raw.get("node_id")) else None, field=label))
    if not ok:
        return None
    node_id = raw.get("node_id") if not _err(raw.get("node_id")) else None
    if _err(pi.get("is_sequence")):
        blockers.append(_blocker("visual_unreadable", f"{where} clip \"{name}\": could not tell whether it is a nested sequence.", track=where, clip=name, node_id=node_id, field="nested sequence flag"))
    elif pi.get("is_sequence"):
        blockers.append(_blocker("nested_sequence", f"{where} clip \"{name}\" is a nested sequence: what it shows depends on another sequence, which is not verified.", track=where, clip=name, node_id=node_id))
    comps = raw.get("components")
    visual: list = []
    if _err(comps) or comps is None:
        blockers.append(_blocker("visual_unreadable", f"{where} clip \"{name}\": its components (effects, Motion, Opacity) could not be read.", track=where, clip=name, node_id=node_id, field="components"))
        return None
    for cp in comps:
        match, disp = cp.get("match"), cp.get("display")
        if _err(match) or match not in fp.ALLOWED_COMPONENTS:
            label = disp if isinstance(disp, str) else (match if isinstance(match, str) else "unknown")
            blockers.append(_blocker("unverified_effect", f"{where} clip \"{name}\" has the component \"{label}\", whose effect on the picture is not verified.", track=where, clip=name, node_id=node_id, component=label))
            continue
        rows = []
        for p in cp.get("props", []):
            val = p.get("value")
            if _err(val) or val is None or _err(p.get("time_varying")) or _err(p.get("keys")):
                blockers.append(_blocker("visual_unreadable", f"{where} clip \"{name}\": property \"{p.get('display')}\" of {disp} could not be read.", track=where, clip=name, node_id=node_id, field=f"{disp}/{p.get('display')}"))
                return None
            if p.get("time_varying") or (isinstance(p.get("keys"), int) and p["keys"] > 0):
                blockers.append(_blocker("keyframed_property", f"{where} clip \"{name}\": \"{p.get('display')}\" of {disp} is animated (keyframes); its displayed result over time is not verified.", track=where, clip=name,
                                         node_id=node_id, component=disp, property=p.get("display")))
            rows.append([p.get("display"), fp.round_value(val)])
        visual.append([match, rows])
    visual.sort(key=lambda r: r[0])
    media = fp.norm_path(media_raw)
    sfps = raw.get("source_fps")
    rate = None if (sfps is None or _err(sfps)) else fp.rate_from_fps(sfps)
    if rate is not None and fp.source_ticks_per_frame(rate) is not None:
        source_rate = {"verified": True, "num": rate.numerator, "den": rate.denominator, "origin": "premiere footage interpretation"}
    else:
        reason = "the panel did not report it" if sfps is None else ("Premiere could not report it" if _err(sfps) else f"{sfps!r} is not a plausible frame rate")
        source_rate = {"verified": False, "reason": reason}
    speed = float(raw["speed"])
    disabled = bool(raw["disabled"])
    return {"kind": "V", "track": track_index, "node_id": node_id, "name": name, "media": media, "media_display": media_raw, "in_ticks": str(i_), "out_ticks": str(o_), "start_ticks": str(start), "end_ticks": str(end),
            "speed": speed, "source_rate": source_rate, "reversed": bool(raw["reversed"]), "disabled": disabled, "clip_class": "adjustment_layer" if raw["adjustment"] else "footage", "visual": visual,
            "visible": bool(track_enabled) and not disabled, "project_item_node_id": pi.get("node_id") if not _err(pi.get("node_id")) else None}


def canonical_clips(clips: list[dict], timebase: int) -> list[dict]:
    """Copies of the clips with their source In/Out on the frame lattice (the same rule as the fingerprint), so that clip matching does not report sub-1/50-frame noise as a trim."""
    out = []
    for c in clips:
        d = dict(c)
        d["in_ticks"] = str(fp.snap_source(int(c["in_ticks"]), timebase, fp.clip_source_tb(c)))
        d["out_ticks"] = str(fp.snap_source(int(c["out_ticks"]), timebase, fp.clip_source_tb(c)))
        out.append(d)
    return out


def audio_inventory(rb: dict, voice_files: set[str]) -> dict:
    tracks = []
    for t in rb["audio_tracks"]:
        clips = []
        for c in t.get("clips", []):
            pi = c.get("project_item") or {}
            media = pi.get("media_path") if not _err(pi.get("media_path")) else None
            nm = c.get("name") if not _err(c.get("name")) else None
            clips.append({"name": nm, "media": fp.norm_path(media), "start_ticks": _ticks(c.get("start")), "end_ticks": _ticks(c.get("end")), "in_ticks": _ticks(c.get("in_point")), "out_ticks": _ticks(c.get("out_point")),
                          "disabled": c.get("disabled") if not _err(c.get("disabled")) else None,
                          "app_voice": bool(media and fp.norm_path(media) in voice_files), "app_sfx": bool(isinstance(nm, str) and nm.startswith("ANM_SFX|"))})
        tracks.append({"index": t["index"], "id": t.get("id") if not _err(t.get("id")) else None, "name": t.get("name") if not _err(t.get("name")) else None,
                       "muted": t.get("muted") if not _err(t.get("muted")) else None, "locked": t.get("locked") if not _err(t.get("locked")) else None, "clips": clips,
                       "has_app_voice": any(c["app_voice"] for c in clips), "has_app_sfx": any(c["app_sfx"] for c in clips), "empty": not clips})
    return {"tracks": tracks, "app_managed_tracks": [t["index"] for t in tracks if t["has_app_voice"] or t["has_app_sfx"]], "empty_tracks": [t["index"] for t in tracks if t["empty"]],
            "note": "Inventory only. Audio is not part of the picture fingerprint; later steps must not write to tracks that hold the Voice or user audio."}


def build_current(rb: dict, *, voice_files: Optional[set[str]] = None) -> dict:
    """The normalised picture state of the reading. `blockers` empty and `readback.complete` true are the conditions for locking."""
    head = rb["header"]
    blockers: list[dict] = []
    for pr in rb["problems"]:
        blockers.append(_blocker(pr["code"], pr["message"], **{k: v for k, v in pr.items() if k not in ("code", "message")}))
    tb = None if _err(head.get("timebase_ticks")) else head.get("timebase_ticks")
    try:
        tb = int(tb) if tb is not None else None
    except (TypeError, ValueError):
        tb = None
    w = head.get("width") if not _err(head.get("width")) else None
    h = head.get("height") if not _err(head.get("height")) else None
    track_output: dict[int, bool] = {}
    transitions: dict[int, int] = {}
    for t in rb["video_tracks"]:
        label = f"V{t['index'] + 1}"
        if _err(t.get("muted")) or t.get("muted") is None:
            blockers.append(_blocker("track_state_unreadable", f"Video track {label}: its output state could not be read.", track=label))
            track_output[t["index"]] = True
        else:
            track_output[t["index"]] = not t["muted"]
        tr = t.get("transitions")
        if _err(tr) or tr is None:
            blockers.append(_blocker("track_state_unreadable", f"Video track {label}: its transitions could not be read.", track=label))
        elif tr > 0:
            blockers.append(_blocker("transitions_present", f"Video track {label} has {tr} transition(s): their effect on the picture is not verified.", track=label, count=tr))
            transitions[t["index"]] = tr
    clips: list[dict] = []
    for t in rb["video_tracks"]:
        for raw in t.get("clips", []):
            c = normalise_clip(raw, t["index"], track_output.get(t["index"], True), blockers)
            if c is not None:
                clips.append(c)
    if not clips and rb["complete"] and not blockers:
        blockers.append(_blocker("empty_timeline", "The sequence has no video clips, so there is no picture to lock."))
    fingerprint = None
    can_hash = tb and w is not None and h is not None and len(clips) == sum(len(t.get("clips", [])) for t in rb["video_tracks"])
    if can_hash and not any(b["code"] in ("clip_unreadable", "clip_count_mismatch", "clip_count_unreadable", "track_count_mismatch") for b in blockers):
        fingerprint = fp.compute(clips, track_output, tb, w, h)
    clips.sort(key=fp.sort_key)
    for n, c in enumerate(clips, start=1):
        c["lock_clip_id"] = f"c{n:04d}"
    return {"schema_version": SNAPSHOT_SCHEMA, "project": {"path": head.get("project_path"), "path_norm": fp.norm_path(head.get("project_path"))},
            "sequence": {"id": head.get("sequence_id"), "name": head.get("name") if not _err(head.get("name")) else None, "timebase_ticks": tb, "fps": fp.fps_parts(tb) if tb else None, "width": w, "height": h},
            "readback": {"complete": bool(rb["complete"]), "clips_expected": rb["clips_expected"], "clips_read": rb["clips_read"], "problems": rb["problems"],
                         "tracks": [{"kind": t["kind"], "index": t["index"], "clips": t.get("num_items"), "read": t.get("clips_read")} for t in rb["video_tracks"] + rb["audio_tracks"]]},
            "video_track_output": {str(k): v for k, v in sorted(track_output.items())}, "clips": clips, "fingerprint": fingerprint, "blockers": blockers, "limits": LIMITS, "source_rate_unverified_clips": sum(1 for c in clips if not c["source_rate"]["verified"]),
            "audio_inventory": audio_inventory(rb, voice_files or set())}
