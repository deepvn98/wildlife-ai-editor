"""The footage clips of a LOCKED timeline as the planner needs them. Only the Picture Lock snapshot is read here (the picture it describes was verified before this is used)."""
from app.picturelock.fingerprint import TICKS_PER_SECOND
from app.sfx.analysis import clip_key
from app.sfx.planner import TLClip


def footage_clips(lock: dict) -> list[TLClip]:
    """Visible, enabled footage clips of the lock, in timeline order. Adjustment layers, disabled clips and clips on a hidden track are not footage."""
    out = []
    for c in lock["clips"]:
        if c.get("kind") != "V" or c.get("clip_class") != "footage" or c.get("disabled") or not c.get("visible", True):
            continue
        media = c.get("media_display") or c.get("media")
        in_s, out_s = int(c["in_ticks"]) / TICKS_PER_SECOND, int(c["out_ticks"]) / TICKS_PER_SECOND
        out.append(TLClip(key=clip_key(media, in_s, out_s), name=str(c.get("name") or media).split("/")[-1], start=int(c["start_ticks"]) / TICKS_PER_SECOND, end=int(c["end_ticks"]) / TICKS_PER_SECOND,
                          in_s=in_s, out_s=out_s, speed=float(c.get("speed") or 1.0), reversed=bool(c.get("reversed")), disabled=False, media=media))
    out.sort(key=lambda c: c.start)
    return out
