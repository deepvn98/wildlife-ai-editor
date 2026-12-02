"""The scheduler: the ONLY component that decides final timestamps (voice gaps and shot positions).

Claude only proposes (a role and a min/max for a gap; shots with a duration). This module turns proposals into numbers, deterministically:

* `resolve_gap`    one voice gap: role defaults, the user's rule, real-action extension, the maximum, fallbacks.
* `layout`         shots placed back to back from a window start, snapped to the frame grid, trimmed when they do not fit.
* `plan_extension` how much a gap must grow so a real action cluster can play (from the cluster's interval, not a sum of shot lengths).
* `snap`, `frame_error`, `check_frames`  the frame grid and its tolerance (default: one frame).

Nothing here touches the disk, the audio or Premiere, so every rule is unit-tested. The voice itself is never stretched or cut:
a gap is only ever digital silence inserted at a boundary the audio measurement proved silent.
"""
import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

ROLE_INDEPENDENT = "independent"  # a sentence that stands alone: the user's rule (default 5.5 s, band 5-6 s)
ROLE_SUPPORTING = "supporting"  # a sentence that completes the one before: shorter
ROLE_REST = "rest"  # a breath, a pause for thought, suspense, a transition: its own length
ROLE_ACTION_HOLD = "action_hold"  # the picture carries real action through the gap: may grow up to a configurable maximum
ROLES = (ROLE_INDEPENDENT, ROLE_SUPPORTING, ROLE_REST, ROLE_ACTION_HOLD)

UNSAFE_VOICE_SPLIT = "UNSAFE_VOICE_SPLIT"
EPS = 1e-6


@dataclass(frozen=True)
class Config:
    sentence_gap_seconds: float = 5.5
    band_low: float = 5.0
    band_high: float = 6.0
    action_hold_max_seconds: float = 30.0  # the allowed limit for an action_hold gap, never its default; at least 30 s unless the user lowers it
    min_hold_extension_seconds: float = 1.0  # below this much extra there is no real need for a longer gap
    min_shot_seconds: float = 1.0
    fps: float = 24.0
    frame_tolerance: float = 1.0  # frames

    @staticmethod
    def from_settings(settings: dict, fps: Optional[float] = None) -> "Config":
        d = Config()
        g = float(settings.get("sentence_gap_seconds", d.sentence_gap_seconds))
        return Config(
            sentence_gap_seconds=g, band_low=float(settings.get("gap_band_low", min(d.band_low, g))), band_high=float(settings.get("gap_band_high", max(d.band_high, g))),
            action_hold_max_seconds=float(settings.get("action_hold_max_seconds", d.action_hold_max_seconds)),
            min_hold_extension_seconds=float(settings.get("min_hold_extension_seconds", d.min_hold_extension_seconds)),
            min_shot_seconds=float(settings.get("min_shot_seconds", d.min_shot_seconds)),
            fps=float(fps or settings.get("timeline_fps", d.fps)), frame_tolerance=float(settings.get("frame_tolerance", d.frame_tolerance)),
        )


# ------------------------------------------------------------------ the frame grid
def snap(t: float, fps: float) -> float:
    """The nearest frame boundary at or around `t` (seconds)."""
    return round(t * fps) / fps


def frame_error(t: float, fps: float) -> float:
    """How far `t` is from the frame grid, in frames (0 .. 0.5)."""
    return abs(t * fps - round(t * fps))


def check_frames(stamps: Iterable[tuple[str, float]], fps: float, tolerance_frames: float = 1.0) -> list[dict]:
    """Every (label, seconds) that is further than `tolerance_frames` frames from the frame grid."""
    return [{"label": label, "seconds": t, "error_frames": round(frame_error(t, fps), 4)} for label, t in stamps if frame_error(t, fps) > tolerance_frames + EPS]


# ------------------------------------------------------------------ roles and gaps
def role_for(pause_type: Optional[str], proposed_role: Optional[str] = None) -> str:
    """The role of a boundary. Claude's own role wins when it is valid; otherwise it follows the pause type the pacing passes already use."""
    if proposed_role in ROLES:
        return proposed_role
    if pause_type in (None, "sentence_gap"):
        return ROLE_INDEPENDENT
    if pause_type == "supporting_continuation":
        return ROLE_SUPPORTING
    return ROLE_REST


@dataclass
class GapDecision:
    gap_id: str
    role: str
    existing: float  # silence the recording already has at this boundary
    base: float  # the gap before any real-action extension
    final: float  # total silence at this boundary after the decision
    safe: bool = True
    stretched: bool = False
    needs_approval: bool = False
    requested: Optional[float] = None  # what the action would have needed when it exceeds the maximum
    flags: list = field(default_factory=list)
    reasons: list = field(default_factory=list)

    @property
    def additional(self) -> float:
        """Silence to insert on top of the existing silence."""
        return round(max(0.0, self.final - self.existing), 3)

    def as_dict(self) -> dict[str, Any]:
        return {"gap_id": self.gap_id, "role": self.role, "existing_gap_seconds": round(self.existing, 3), "base_gap_seconds": round(self.base, 3), "final_gap_seconds": round(self.final, 3),
                "additional_pause_seconds": self.additional, "safe": self.safe, "stretched": self.stretched, "needs_approval": self.needs_approval,
                "requested_gap_seconds": None if self.requested is None else round(self.requested, 3), "flags": list(self.flags), "reasons": list(self.reasons)}


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def resolve_gap(gap_id: str, existing: float, safe: bool, role: str, cfg: Config, *, proposed: Optional[float] = None, min_gap: Optional[float] = None,
                max_gap: Optional[float] = None, hold_need: Optional[float] = None) -> GapDecision:
    """Decide one gap. `proposed` is the total gap Claude wants (supporting / rest), `min_gap`/`max_gap` its limits, `hold_need` the extra seconds a REAL
    action cluster needs beyond the base gap (None when there is no such cluster). Silence that the recording already has is never removed."""
    d = GapDecision(gap_id=gap_id, role=role, existing=existing, base=existing, final=existing, safe=safe)
    if not safe:
        d.flags.append(UNSAFE_VOICE_SPLIT)
        d.reasons.append("The audio shows no clear silence here, so nothing can be inserted without risking a cut inside a word.")
        return d

    if role in (ROLE_INDEPENDENT, ROLE_ACTION_HOLD):
        base = _clamp(cfg.sentence_gap_seconds, cfg.band_low, cfg.band_high)
        d.reasons.append(f"{role}: the user's rule, {base:g} s (band {cfg.band_low:g}-{cfg.band_high:g} s).")
    else:  # supporting, rest: Claude's total, limited by its own min/max and by the sentence rule
        lo = 0.0 if min_gap is None else max(0.0, float(min_gap))
        hi = cfg.sentence_gap_seconds if max_gap is None else min(float(max_gap), cfg.sentence_gap_seconds)
        base = _clamp(cfg.sentence_gap_seconds if proposed is None else float(proposed), lo, max(lo, hi))
        d.reasons.append(f"{role}: Claude proposed {base:g} s (limits {lo:g}-{hi:g} s).")
    d.base = max(existing, base)
    d.final = d.base

    if role == ROLE_ACTION_HOLD:
        if hold_need is None or hold_need < cfg.min_hold_extension_seconds:
            d.reasons.append("action_hold but no real action cluster needs more time: the base gap stays.")
        else:
            cap = cfg.action_hold_max_seconds if max_gap is None else min(float(max_gap), cfg.action_hold_max_seconds)
            want = d.base + hold_need
            if want > cap + EPS:
                d.final = max(d.base, cap)
                d.needs_approval, d.requested = True, want
                d.reasons.append(f"The action needs {want:.2f} s but the allowed maximum is {cap:g} s: the gap is capped and the larger gap is waiting for the user's approval.")
            else:
                d.final = want
                d.reasons.append(f"Real action needs {hold_need:.2f} s more: the gap grows to {want:.2f} s (maximum {cap:g} s).")
            d.stretched = d.final > d.base + EPS
    return d


# ------------------------------------------------------------------ shots
@dataclass
class Placed:
    shot: dict
    start: float
    end: float

    def as_shot(self) -> dict:
        s = dict(self.shot)
        s["source_out_seconds"] = round(float(s["source_in_seconds"]) + (self.end - self.start), 3)
        s["edited_start"], s["edited_end"] = round(self.start, 4), round(self.end, 4)
        return s


def layout(shots: list[dict], start: float, end: float, cfg: Config, allow_overflow: float = 0.0) -> tuple[list[dict], float]:
    """Back to back from `start`, on the frame grid. Room is `end - start` plus `allow_overflow` (a gap that may grow). A shot that does not fit is shortened
    (never below the minimum shot length) and the ones after it are left out, so the slot stays empty rather than being filled with a wrong shot.
    Returns (placed shots as dicts with edited_start/edited_end, the end of the last placed shot)."""
    limit = end + max(0.0, allow_overflow)
    placed, t = [], snap(start, cfg.fps)
    for s in shots:
        length = float(s["source_out_seconds"]) - float(s["source_in_seconds"])
        remaining = limit - t
        if remaining < cfg.min_shot_seconds - EPS:
            break
        use = min(length, remaining)
        stop = snap(t + use, cfg.fps)
        if stop > limit + EPS:  # never round a shot past the room it was given
            stop = math.floor(limit * cfg.fps + 1e-9) / cfg.fps
        if stop <= t + EPS:
            break
        placed.append(Placed(s, t, stop).as_shot())
        t = stop
    return placed, t


def plan_extension(window_end: float, cluster: list[dict]) -> float:
    """Extra seconds a gap must grow so the real action cluster fits its window. The cluster is judged by where it begins and ends on the timeline (its
    interval), not by adding up shot lengths. `cluster` = placed shots (edited_start/edited_end) that really show the action."""
    if not cluster:
        return 0.0
    return max(0.0, max(c["edited_end"] for c in cluster) - window_end)


def compare_timestamps(planned: list[tuple[str, float]], actual: list[float], fps: float, tolerance_frames: float = 1.0) -> dict:
    """Planned (label, seconds) against what was really placed, in order. Anything further than `tolerance_frames` frames away is a drift."""
    if len(planned) != len(actual):
        return {"ok": False, "count_mismatch": [len(planned), len(actual)], "drifts": [], "max_error_frames": None}
    # the error is measured to a thousandth of a frame (33 microseconds at 30 fps): below that is float noise of the numbers Premiere reports, not a difference
    drifts = [{"label": lab, "planned": p, "actual": a, "error_frames": round(abs(p - a) * fps, 3)} for (lab, p), a in zip(planned, actual) if round(abs(p - a) * fps, 3) > tolerance_frames + EPS]
    worst = max((abs(p - a) * fps for (_, p), a in zip(planned, actual)), default=0.0)
    return {"ok": not drifts, "count_mismatch": None, "drifts": drifts, "max_error_frames": round(worst, 3)}


def stats(decisions: Iterable[GapDecision]) -> dict:
    ds = list(decisions)
    return {"gaps": len(ds), "stretched": sum(d.stretched for d in ds), "needs_approval": sum(d.needs_approval for d in ds), "unsafe": sum(not d.safe for d in ds)}


def distribute_extension(slots: list[dict], need: float) -> tuple[dict, float]:
    """Shares the extra silence a chain of Own clips needs among the boundaries of the climax range. `slots` (in timeline order): {gap_id, capacity, preferred} where
    `capacity` is how much that gap may still grow (its limit minus what it already is). Boundaries the pacing step marked as holds come first, then the others,
    each filled up to its capacity before the next one is used: gaps are never stretched evenly just to spread the time. Returns ({gap_id: seconds}, shortfall)."""
    left = max(0.0, float(need))
    out: dict = {}
    for tier in (True, False):
        for s in slots:
            if bool(s.get("preferred")) != tier or left <= EPS:
                continue
            take = min(max(0.0, float(s["capacity"])), left)
            if take > EPS:
                out[s["gap_id"]] = round(take, 3)
                left -= take
    return out, round(max(0.0, left), 3)
