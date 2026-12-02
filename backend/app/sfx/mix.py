"""Mix guard for the stacked animal layers (ANIMALS, ANIMALS_2, ANIMALS_3).

The Premiere Level of each cue is a fixed number (levels.py / data/animal_rules.json), but what you hear is the file's own loudness plus that Level, and three calls that play at the same time add up.
This module estimates, for every moment where layers overlap, the combined PEAK (worst case: all peaks together) and the combined RMS from the library's measured peak / RMS of each file, and keeps them
inside the limits of the `mix` block of the rules (configurable):
  * ceiling_peak_dbfs     the worst-case peak of the stack stays under it (no clipping of the stack);
  * max_stack_excess_db   the RMS sum may exceed the loudest member by at most this (a crowd is fuller, not louder than it should be);
  * voice_margin_db       when the narration was measured, the RMS sum stays this far under the narration after its own Level (the animals never cover the Voice).
It only ever LOWERS the extra layers (down to the lowest level their track allows) and then DROPS them; the ANIMALS track's calls are never changed (only a crowd BED on it may be lowered, down to `bed_min_db`, after the other layers). The estimate is conservative (whole-file peak and RMS), it is
not a listening test: the levels are meant to be judged by ear."""
import math
from typing import Optional

from . import rules as R
from .levels import bed_range, layer_range

LAYER_ORDER = ("ANIMALS", "ANIMALS_2", "ANIMALS_3")


def measure_voice(paths, part_ids: list[str], gain_db: Optional[float]) -> Optional[dict]:
    """The narration's loudness (RMS of the speech, peak) from the pipeline's voice files, with the Level it gets in Premiere. None when it cannot be measured (no file, no ffmpeg)."""
    from .library import decode, measure

    rms, peak = [], []
    for pid in part_ids:
        f = paths.part(pid) / "audio" / "edited_voice.wav"
        if not f.is_file():
            continue
        try:
            x = decode(f, 900.0)
            r, p, _, _ = measure(x)
        except Exception:  # noqa: BLE001
            continue
        rms.append(r)
        peak.append(p)
    if not rms:
        return None
    g = float(gain_db or 0.0)
    return {"rms_dbfs": round(min(rms), 1), "peak_dbfs": round(max(peak), 1), "gain_db": g, "rms_after_gain_dbfs": round(min(rms) + g, 1), "peak_after_gain_dbfs": round(max(peak) + g, 1), "parts": len(rms),
            "clips_on_its_own": max(peak) + g > 0.0}


def _db_amp(values: list[float]) -> float:
    return 20.0 * math.log10(sum(10.0 ** (v / 20.0) for v in values))


def _db_pow(values: list[float]) -> float:
    return 10.0 * math.log10(sum(10.0 ** (v / 10.0) for v in values))


def guard(tracks: dict, files: dict, voice: Optional[dict] = None) -> dict:
    """Adjusts `tracks` in place (lowers or drops the extra layers) and returns the report."""
    cfg = R.load().get("mix") or {}
    ceiling, excess, margin, step = cfg.get("ceiling_peak_dbfs", -3.0), cfg.get("max_stack_excess_db", 4.0), cfg.get("voice_margin_db", 6.0), cfg.get("step_db", 1.5)
    voice_cap = (voice["rms_after_gain_dbfs"] - margin) if voice else None
    alive = [c for r in LAYER_ORDER for c in tracks.get(r, [])]

    def level(c: dict) -> tuple[float, float]:
        f = files.get(c["sfx"])
        return (f.rms_dbfs + c["gain_db"], f.peak_dbfs + c["gain_db"]) if f else (-30.0 + c["gain_db"], -6.0 + c["gain_db"])

    def sets() -> list[list[dict]]:
        seen, out = set(), []
        for t in sorted({c["start"] for c in alive}):
            s = [c for c in alive if c["start"] <= t + 1e-6 < c["start"] + c["duration"]]
            key = tuple(sorted(c["cue_id"] for c in s))
            if len(s) >= 2 and key not in seen and len({c["role"] for c in s}) >= 2:
                seen.add(key)
                out.append(s)
        return out

    def check(s: list[dict]) -> tuple[bool, float, float, float]:
        lv = [level(c) for c in s]
        peak, rms, loudest = _db_amp([p for _, p in lv]), _db_pow([r for r, _ in lv]), max(r for r, _ in lv)
        cap = max(loudest, min(loudest + excess, voice_cap if voice_cap is not None else 1e9))
        return (peak > ceiling + 1e-9 or rms > cap + 1e-9), peak, rms, rms - loudest

    adjusted: list[dict] = []
    dropped: list[dict] = []
    for _ in range(400):
        changed = False
        for s in sets():
            bad, peak, rms, _ = check(s)
            if not bad:
                continue
            victims = sorted((c for c in s if c["role"] != "ANIMALS" or c.get("bed")), key=lambda c: (LAYER_ORDER.index(c["role"]), -c["start"]), reverse=True)
            if not victims:
                continue
            v = victims[0]
            lo, _hi = bed_range() if v.get("bed") else layer_range(v["role"])
            why = f"stack peak {peak:.1f} dBFS / RMS {rms:.1f} dBFS" + (f", narration {voice['rms_after_gain_dbfs']:.1f} dBFS" if voice else "")
            if v["gain_db"] - step >= lo - 1e-9:
                adjusted.append({"cue_id": v["cue_id"], "from": v["gain_db"], "to": round(v["gain_db"] - step, 2), "why": why})
                v["gain_db"] = round(v["gain_db"] - step, 2)
            else:
                dropped.append({"cue_id": v["cue_id"], "role": v["role"], "start": v["start"], "why": why})
                alive.remove(v)
                tracks[v["role"]].remove(v)
            changed = True
            break
        if not changed:
            break
    worst_peak, worst_rms, worst_excess = -999.0, -999.0, 0.0
    for s in sets():
        _, peak, rms, ex = check(s)
        worst_peak, worst_rms, worst_excess = max(worst_peak, peak), max(worst_rms, rms), max(worst_excess, ex)
    n_sets = len(sets())
    final = {}
    for a in adjusted:                                           # one entry per cue: the original and the final level
        final.setdefault(a["cue_id"], {"cue_id": a["cue_id"], "from": a["from"], "why": a["why"]})["to"] = a["to"]
    return {"limits": {"ceiling_peak_dbfs": ceiling, "max_stack_excess_db": excess, "voice_margin_db": margin}, "voice": voice,
            "stacks": n_sets, "adjusted": list(final.values()), "dropped": dropped,
            "worst_stack": {"peak_dbfs": round(worst_peak, 1) if n_sets else None, "rms_dbfs": round(worst_rms, 1) if n_sets else None, "excess_db": round(worst_excess, 1) if n_sets else None},
            "layers": {r: len(tracks.get(r, [])) for r in LAYER_ORDER}}
