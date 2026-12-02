"""Where the Own clips go on the timeline: each one at the narration it illustrates, in the order the editor gave.

Claude reads every Own clip and names the sentence (`anchor_sentence`, a number inside the climax) whose narration the clip starts to show. This module turns
those anchors into positions. It is arithmetic only (no Claude, no files):

* A clip starts at the start of its anchor sentence, or right after the clip before it when that one is still running (a clip may run on over several sentences).
* The order is never changed. When a clip would start later than its sentence, the voice gaps before that sentence grow (the latest gap first, never beyond the
  limit of a gap) so the narration waits for the picture; the voice itself is not touched. What cannot be grown stays late and is reported.
* What lies between two clips is free: Stock may fill it, or it stays empty. Nothing is stretched or cut to close it.
"""
from typing import Callable, Optional

from app.build import scheduler

EPS = 1e-4


def _grow(alloc: dict[int, float], left: dict[int, float], lo: int, hi: int, need: float) -> float:
    """Gives `need` seconds to the boundaries lo..hi (after sentence j), the latest first. Returns what could not be given."""
    for j in range(hi, lo - 1, -1):
        if need <= EPS:
            break
        if j in left and left[j] > EPS:
            take = min(need, left[j])
            alloc[j] = alloc.get(j, 0.0) + take
            left[j] -= take
            need -= take
    return max(0.0, need)


def plan_extensions(lens: list[float], anchors: list[int], sent_start: dict[int, float], boundaries: dict[int, dict], fps: float, last_sentence: int, zone_end: float) -> dict[str, float]:
    """The extra silence (seconds per gap_id) the voice needs so each Own clip can start at its sentence.

    lens           whole-frame length of each clip, in chain order
    anchors        the sentence each clip starts at (same order, never decreasing)
    sent_start     sentence number -> start on the edited voice as it is now (needs the climax sentences and the one after the climax, when there is one)
    boundaries     j -> {"gap_id", "capacity"}: the gap after sentence j, only where it may grow (safe, not a supporting run) and what it may still grow by
    last_sentence  the last sentence of the climax; zone_end is the end of the climax on the current voice (start of the next sentence, or the end of the voice)"""
    alloc: dict[int, float] = {}
    left = {j: float(v["capacity"]) for j, v in boundaries.items()}
    margin = 1.0 / fps

    def shift(n: int) -> float:
        return sum(v for j, v in alloc.items() if j < n)

    def at(n: int) -> float:
        return scheduler.snap(sent_start[n] + shift(n), fps)

    prev_end: Optional[float] = None
    prev_anchor: Optional[int] = None
    for length, a in zip(lens, anchors):
        want = at(a)
        if prev_end is not None and prev_end > want + EPS and prev_anchor is not None and a > prev_anchor:
            _grow(alloc, left, prev_anchor, a - 1, prev_end - want + margin)
            want = at(a)
        start = want if prev_end is None else max(want, prev_end)
        prev_end = start + length
        prev_anchor = a
    if prev_end is not None and prev_anchor is not None:
        z = scheduler.snap(zone_end + shift(last_sentence + 1), fps)
        if prev_end > z + EPS:
            _grow(alloc, left, prev_anchor, last_sentence, prev_end - z + margin)
    return {boundaries[j]["gap_id"]: round(v, 6) for j, v in alloc.items() if v > EPS}


def place_chain(lens: list[float], anchors: list[int], start_of: Callable[[int], float], zone_end: float, fps: float) -> dict:
    """Positions on the final voice. `start_of(n)` is the start of sentence n on it (n up to one past the climax). Returns
    {"placed": [{"index", "start", "end", "want", "late", "after_sentence"}], "unplaced": [indexes]}: clips that no longer fit before `zone_end` (and every clip after
    them) stay unplaced, whole and in order. `late` is how far a clip starts after its sentence began; `after_sentence` is True when it starts only after that
    sentence has ended (the picture then shows the action later than the narration tells it)."""
    placed, unplaced = [], []
    prev_end: Optional[float] = None
    for i, (length, a) in enumerate(zip(lens, anchors)):
        want = scheduler.snap(start_of(a), fps)
        start = want if prev_end is None else max(want, prev_end)
        end = start + length
        if unplaced or end > zone_end + EPS:
            unplaced.append(i)  # never shortened: this clip and the ones after it stay out
            continue
        placed.append({"index": i, "start": round(start, 6), "end": round(end, 6), "want": round(want, 6), "late": round(start - want, 6),
                       "after_sentence": start >= scheduler.snap(start_of(a + 1), fps) - EPS})
        prev_end = end
    return {"placed": placed, "unplaced": unplaced}


def free_intervals(placed: list[dict], z0: float, z1: float, minimum: float = 0.2) -> list[tuple[float, float, Optional[int], Optional[int]]]:
    """The stretches of the climax with no Own clip: (start, end, index of the clip before or None, index of the clip after or None)."""
    out, cursor, before = [], z0, None
    for p in placed:
        if p["start"] - cursor >= minimum:
            out.append((round(cursor, 6), p["start"], before, p["index"]))
        cursor, before = p["end"], p["index"]
    if z1 - cursor >= minimum:
        out.append((round(cursor, 6), round(z1, 6), before, None))
    return out
