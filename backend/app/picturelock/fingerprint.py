"""Canonical form and hash of a Premiere timeline (video side only).

The fingerprint answers ONE question: is the picture the same? It is built from what is on screen: the files used, their source ranges, where and when
they play, the track they sit on, speed, reverse, disabled state, the output state of the video tracks and the intrinsic Opacity/Motion values.
It deliberately ignores nodeId, clip names, label colours, Voice and every other audio fact, the lock time and any AI analysis.

Time is exact: Premiere reports integer ticks (254 016 000 000 per second). Timeline positions are turned into frame numbers of the sequence
(ticks / timebase, an exact integer division, so 24000/1001, 30000/1001 and 60000/1001 need no floating point); a position that is not on the frame grid keeps
its exact tick count.

Source In/Out (schema 2). Premiere re-rounds a source point by a few ticks after an edit and an Undo (observed: 8 467 200 ticks = 0.001 of a frame). That is not a
change of the picture, so a source point is first moved onto the frame lattice it belongs to, and only then compared:
  1. the lattice of the SOURCE frame rate, when it is verified (Premiere's footage interpretation, matched to an exact rate such as 30000/1001);
  2. the lattice of the SEQUENCE frame rate (the app and the user cut in sequence frames, so a 59.94 fps file is often cut at 30 fps positions).
A point within 1/50 of a frame of a lattice point becomes that point; a point farther from every lattice point keeps its exact ticks. The tolerance is a fraction
of a FRAME, never a fixed number of milliseconds, and it is 1/50 of the frame of the lattice it is measured on, so any real change of one frame or more (and any
change of two hundredths of a frame or more) still changes the fingerprint. When the source rate cannot be verified, only the sequence lattice is used.
"""
import hashlib
import json
from fractions import Fraction
from typing import Any, Optional

TICKS_PER_SECOND = 254016000000
FINGERPRINT_SCHEMA = 2  # 1 = exact source ticks (legacy, still verifiable but never compared with schema 2)
LEGACY_SCHEMAS = (1,)
SNAP_DENOMINATOR = 50  # a source point within 1/50 frame of a lattice point is that point
ALGORITHM = "sha256"
ALLOWED_COMPONENTS = ("AE.ADBE Opacity", "AE.ADBE Motion")  # the intrinsic video components whose values the fingerprint covers
VALUE_DECIMALS = 4  # numeric visual values are rounded to this many decimals (Premiere stores them as 32-bit floats)

STANDARD_RATES = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30), Fraction(48), Fraction(50), Fraction(60000, 1001), Fraction(60),
                  Fraction(120000, 1001), Fraction(120), Fraction(240)]

COVERS = [
    "normalised source file path", "source In/Out (on the source/sequence frame lattice; sub-1/50-frame noise ignored)", "timeline start/end (sequence frames, exact)", "video track index", "speed", "reverse", "clip disabled",
    "video track output (muted/eye) state of tracks that hold clips", "sequence frame rate and frame size", "clip class (footage or adjustment layer)",
    "values of the intrinsic Opacity and Motion components (no keyframes)",
]
DOES_NOT_COVER = [
    "nodeId", "clip name", "label colour", "Voice and any audio (clips, tracks, metadata)", "markers", "lock time", "AI analysis",
    "effects other than intrinsic Opacity/Motion, keyframed properties, transitions, nested sequences: a timeline that contains any of them cannot be locked",
]


def frame_rate(timebase_ticks: int) -> Fraction:
    """Exact frame rate of the sequence: ticks per second / ticks per frame (for example 30000/1001)."""
    return Fraction(TICKS_PER_SECOND, int(timebase_ticks))


def fps_parts(timebase_ticks: int) -> dict:
    f = frame_rate(timebase_ticks)
    return {"num": f.numerator, "den": f.denominator, "text": f"{f.numerator}/{f.denominator}" if f.denominator != 1 else str(f.numerator)}


def time_key(ticks: int, timebase_ticks: int) -> str:
    """'f<frame>' when the position is exactly on the sequence's frame grid, otherwise 't<ticks>' (exact). Never rounds."""
    if timebase_ticks > 0 and ticks % timebase_ticks == 0:
        return f"f{ticks // timebase_ticks}"
    return f"t{ticks}"


def norm_path(p: Optional[str]) -> Optional[str]:
    if not p:
        return None
    return str(p).replace("\\", "/").lower()


def round_value(v: Any) -> Any:
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        r = round(float(v), VALUE_DECIMALS)
        return 0.0 if r == 0 else r  # -0.0 and 0.0 are the same picture
    if isinstance(v, (list, tuple)):
        return [round_value(x) for x in v]
    return v


def speed_key(speed: float) -> str:
    return format(round(float(speed), 6) + 0.0, ".6f")


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def rate_from_fps(value: Any) -> Optional[Fraction]:
    """Premiere's footage-interpretation frame rate (a float such as 59.9400599400599) as an exact rate, or None when it cannot be verified.
    Matches the standard rates within 0.1 %; any other value is accepted only if it is a plausible rate whose frame is a whole number of ticks."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not (1.0 <= float(value) <= 1000.0):
        return None
    v = float(value)
    best = min(STANDARD_RATES, key=lambda r: abs(float(r) - v))
    if abs(float(best) - v) <= 0.001 * float(best):
        return best
    r = Fraction(v).limit_denominator(1001)
    return r if source_ticks_per_frame(r) is not None and abs(float(r) - v) <= 1e-6 * v else None


def source_ticks_per_frame(rate: Optional[Fraction]) -> Optional[int]:
    """Ticks in one frame of this rate, only when that is a whole number (it is for every standard rate); else None."""
    if rate is None or rate <= 0:
        return None
    t = Fraction(TICKS_PER_SECOND) / rate
    return int(t) if t.denominator == 1 else None


def snap_source(ticks: int, seq_timebase: int, source_tb: Optional[int]) -> int:
    """The source point on its frame lattice (see the module doc). Integer arithmetic only: no floating point decides anything."""
    for tb in ([source_tb] if source_tb else []) + [seq_timebase]:
        if not tb or tb <= 0:
            continue
        point = ((2 * ticks + tb) // (2 * tb)) * tb  # nearest lattice point
        if abs(ticks - point) * SNAP_DENOMINATOR <= tb:
            return point
    return ticks


def clip_source_tb(c: dict) -> Optional[int]:
    sr = c.get("source_rate") or {}
    if not sr.get("verified"):
        return None
    return source_ticks_per_frame(Fraction(int(sr["num"]), int(sr["den"])))


def source_key(ticks: int, c: dict, timebase: int) -> str:
    return f"t{snap_source(int(ticks), timebase, clip_source_tb(c))}"


def clip_entry(c: dict, timebase: int, schema: Optional[int] = None) -> list:
    """One clip as a flat canonical row. Identical clips give identical rows and are all kept (duplicates are not merged)."""
    schema = schema or FINGERPRINT_SCHEMA
    if schema == 1:  # legacy rows: exact source ticks
        src_in, src_out = str(int(c["in_ticks"])), str(int(c["out_ticks"]))
    else:
        src_in, src_out = source_key(c["in_ticks"], c, timebase), source_key(c["out_ticks"], c, timebase)
    return [int(c["track"]), time_key(int(c["start_ticks"]), timebase), time_key(int(c["end_ticks"]), timebase), c["media"], src_in, src_out,
            speed_key(c["speed"]), bool(c["reversed"]), bool(c["disabled"]), c["clip_class"], c["visual"]]


def sort_key(c: dict) -> tuple:
    return (int(c["track"]), int(c["start_ticks"]), int(c["end_ticks"]), c["media"] or "", int(c["in_ticks"]), int(c["out_ticks"]), speed_key(c["speed"]), bool(c["reversed"]),
            bool(c["disabled"]), c["clip_class"], canonical(c["visual"]))


def compute(clips: list[dict], track_output: dict[int, bool], timebase: int, width: int, height: int, schema: Optional[int] = None) -> dict:
    """The fingerprint of a list of normalised video clips (see snapshot.normalise_clip). `track_output[i]` is True when video track i is enabled.
    `schema` selects the rules (default: the current one); a lock is always re-verified with the schema it was made with, never reinterpreted."""
    schema = schema or FINGERPRINT_SCHEMA
    if schema != FINGERPRINT_SCHEMA and schema not in LEGACY_SCHEMAS:
        raise ValueError(f"unknown fingerprint schema {schema}")
    rows = [clip_entry(c, timebase, schema) for c in sorted(clips, key=sort_key)]
    used = sorted({int(c["track"]) for c in clips})
    body = {"schema": schema, "timebase": int(timebase), "size": [int(width), int(height)], "tracks": [[i, bool(track_output[i])] for i in used], "clips": rows}
    return {"algorithm": ALGORITHM, "schema": schema, "value": digest(body), "clip_rows": len(rows), "covers": COVERS, "does_not_cover": DOES_NOT_COVER}
