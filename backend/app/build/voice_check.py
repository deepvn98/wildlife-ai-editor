"""Voice Check: proves the narration was not changed by an edit.

Two entry points:

* `check_voice_items`  any arrangement of pieces of the voice on a timeline (also one an editor rearranged by hand). It looks for what is MISSING from the
  source, not only for how many pieces exist, and sorts every missing stretch into
    - `silence_removed`  a stretch with no speech in it (a legitimate cut),
    - `speech_lost`      a stretch that overlaps speech (narration lost),
    - `needs_check`      anything that cannot be decided (speech map absent, or speech within `margin` seconds of the cut).
  It also reports changed speed (a piece whose timeline length differs from its source length), changed order, repeated source and cut points inside
  speech (`UNSAFE_VOICE_SPLIT`).
* `check_rendered_voice`  the voice the app renders (voice_timeline.json): every speech interval keeps its length, order and position, nothing inserted
  inside speech, and the WAV on disk has the expected length (optionally every sample of narration is compared with the source).

The result has a `verdict`: `pass`, `fail` (narration lost, changed or damaged) or `needs_check`.
"""
import wave
from pathlib import Path
from typing import Optional

from app.build.scheduler import UNSAFE_VOICE_SPLIT, check_frames, frame_error

SPEECH_TOL = 0.02  # speech overlap shorter than this is alignment noise
MARGIN = 0.05  # a cut closer than this to speech cannot be called silent


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _classify_missing(a: float, b: float, speech: Optional[list[dict]]) -> dict:
    out = {"start": round(a, 3), "end": round(b, 3), "duration": round(b - a, 3)}
    if speech is None:
        return {**out, "classification": "needs_check", "overlaps_speech_seconds": None, "reason": "No speech map for this voice, so silence cannot be told from speech."}
    ov = sum(_overlap(a, b, s["start"], s["end"]) for s in speech)
    near = min((min(abs(s["start"] - b), abs(s["end"] - a)) for s in speech if _overlap(a - MARGIN, b + MARGIN, s["start"], s["end"]) > 0 and not _overlap(a, b, s["start"], s["end"])), default=None)
    out["overlaps_speech_seconds"] = round(ov, 3)
    if ov > MARGIN:
        return {**out, "classification": "speech_lost", "reason": f"{ov:.2f} s of narration lies inside the missing stretch."}
    if ov > SPEECH_TOL or near is not None:
        return {**out, "classification": "needs_check", "reason": "The cut touches the edge of a spoken word; the speech map is not precise enough to call it silence."}
    return {**out, "classification": "silence_removed", "reason": "No speech in the missing stretch: a legitimate cut of silence."}


def check_voice_items(items: list[dict], source_duration: float, speech: Optional[list[dict]], fps: float = 24.0, frame_tolerance: float = 1.0) -> dict:
    """`items`: pieces of the voice on a timeline, each {src_in, src_out, start, end} in seconds. `speech`: speech intervals [{start, end}] on the SOURCE
    clock (None when there is no speech map). Missing source = everything the pieces do not cover."""
    tol = frame_tolerance / fps
    findings, unsafe = [], []
    pieces = sorted(items, key=lambda x: x["start"])

    order_ok = all(pieces[i]["src_in"] >= pieces[i - 1]["src_in"] - tol for i in range(1, len(pieces)))
    if not order_ok:
        findings.append({"type": "order_changed", "severity": "fail", "detail": "Pieces of the voice play in a different order than the source."})
    speed = [i for i, p in enumerate(pieces) if abs((p["end"] - p["start"]) - (p["src_out"] - p["src_in"])) > tol]
    if speed:
        findings.append({"type": "speed_changed", "severity": "fail", "detail": f"Pieces {speed} are not the same length on the timeline as in the source (speed or length changed)."})
    overlap_tl = [i for i in range(1, len(pieces)) if pieces[i]["start"] < pieces[i - 1]["end"] - tol]
    if overlap_tl:
        findings.append({"type": "pieces_overlap", "severity": "fail", "detail": f"Pieces {overlap_tl} overlap each other on the timeline."})
    by_src = sorted(pieces, key=lambda x: x["src_in"])
    repeated = [i for i in range(1, len(by_src)) if by_src[i]["src_in"] < by_src[i - 1]["src_out"] - tol]
    if repeated:
        findings.append({"type": "source_repeated", "severity": "fail", "detail": "The same stretch of the source is used more than once."})

    # what the pieces do not cover
    missing, cursor = [], 0.0
    for p in by_src:
        if p["src_in"] > cursor + tol:
            missing.append(_classify_missing(cursor, p["src_in"], speech))
        cursor = max(cursor, p["src_out"])
    if source_duration > cursor + tol:
        missing.append(_classify_missing(cursor, source_duration, speech))
    for m in missing:
        if m["classification"] == "speech_lost":
            findings.append({"type": "speech_lost", "severity": "fail", "detail": f"{m['start']:.2f}-{m['end']:.2f} s of the source: {m['reason']}"})
        elif m["classification"] == "needs_check":
            findings.append({"type": "needs_check", "severity": "needs_check", "detail": f"{m['start']:.2f}-{m['end']:.2f} s of the source: {m['reason']}"})

    # cut points: the ends of every piece that touch other material
    cuts = sorted({round(p["src_in"], 3) for p in pieces if p["src_in"] > tol} | {round(p["src_out"], 3) for p in pieces if p["src_out"] < source_duration - tol})
    for c in cuts:
        if speech is None:
            unsafe.append({"at": c, "flag": UNSAFE_VOICE_SPLIT, "reason": "no speech map: the cut cannot be confirmed safe"})
        elif any(s["start"] + SPEECH_TOL < c < s["end"] - SPEECH_TOL for s in speech):
            unsafe.append({"at": c, "flag": UNSAFE_VOICE_SPLIT, "reason": "the cut is inside spoken narration"})
        elif any(abs(c - s["start"]) < MARGIN or abs(c - s["end"]) < MARGIN for s in speech):
            unsafe.append({"at": c, "flag": UNSAFE_VOICE_SPLIT, "reason": f"the cut is within {MARGIN} s of a spoken word; it cannot be confirmed safe"})
    for u in unsafe:
        findings.append({"type": UNSAFE_VOICE_SPLIT, "severity": "fail" if "inside spoken" in u["reason"] else "needs_check", "detail": f"cut at {u['at']:.2f} s: {u['reason']}"})

    verdict = "fail" if any(f["severity"] == "fail" for f in findings) else "needs_check" if findings else "pass"
    return {"verdict": verdict, "findings": findings, "missing": missing, "unsafe_splits": unsafe, "pieces": len(pieces), "order_ok": order_ok, "speed_ok": not speed,
            "removed_silence_seconds": round(sum(m["duration"] for m in missing if m["classification"] == "silence_removed"), 3),
            "lost_speech_seconds": round(sum(m["overlaps_speech_seconds"] or 0 for m in missing if m["classification"] == "speech_lost"), 3)}


def check_rendered_voice(timeline: dict, speech_intervals: list[dict], fps: float = 24.0, frame_tolerance: float = 1.0, deep: bool = False, source_pcm: Optional[bytes] = None) -> dict:
    """Checks the voice the app rendered against the source speech intervals (`start_seconds`, `end_seconds`). `deep=True` also compares every sample of
    narration with the source (decodes the source voice, or uses `source_pcm`)."""
    tol = frame_tolerance / fps
    findings = []
    maps = timeline.get("speech_mappings", [])
    if len(maps) != len(speech_intervals):
        findings.append({"type": "speech_lost", "severity": "fail", "detail": f"{len(speech_intervals)} spoken stretches in the source, {len(maps)} in the edited voice."})
    anchors = timeline.get("anchors", [])
    for i, (m, s) in enumerate(zip(maps, speech_intervals)):
        if abs(m["source_start_seconds"] - s["start_seconds"]) > 0.002 or abs(m["source_end_seconds"] - s["end_seconds"]) > 0.002:
            findings.append({"type": "speech_lost", "severity": "fail", "detail": f"Spoken stretch {i + 1} does not match the source speech."})
        if abs((m["edited_end_seconds"] - m["edited_start_seconds"]) - (s["end_seconds"] - s["start_seconds"])) > tol:
            findings.append({"type": "speed_changed", "severity": "fail", "detail": f"Spoken stretch {i + 1} changed length (speed or content)."})
        shift = sum(a["pause_seconds"] for a in anchors if a["anchor_source_seconds"] <= s["start_seconds"])
        if abs(m["edited_start_seconds"] - (s["start_seconds"] + shift)) > tol:
            findings.append({"type": "timestamp_drift", "severity": "fail", "detail": f"Spoken stretch {i + 1} starts {abs(m['edited_start_seconds'] - (s['start_seconds'] + shift)):.3f} s away from where the gaps put it."})
    for i in range(1, len(maps)):
        if maps[i]["edited_start_seconds"] < maps[i - 1]["edited_end_seconds"] - 0.002:
            findings.append({"type": "order_changed", "severity": "fail", "detail": f"Spoken stretch {i + 1} starts before stretch {i} ends."})
    for a in anchors:
        for i, s in enumerate(speech_intervals):
            if s["start_seconds"] + 0.005 < a["anchor_source_seconds"] < s["end_seconds"] - 0.005:
                findings.append({"type": UNSAFE_VOICE_SPLIT, "severity": "fail", "detail": f"A gap at {a['anchor_source_seconds']:.2f} s sits inside spoken stretch {i + 1}."})
    expected = timeline["source_duration_seconds"] + sum(a["pause_seconds"] for a in anchors)
    if abs(timeline["edited_duration_seconds"] - expected) > 1.0 / max(1, timeline.get("source_sample_rate", 44100)) * 2:
        findings.append({"type": "length_mismatch", "severity": "fail", "detail": f"Edited length {timeline['edited_duration_seconds']:.4f} s, expected {expected:.4f} s (source plus gaps)."})
    rendered = Path(timeline.get("rendered_file", ""))
    if not rendered.is_file():
        findings.append({"type": "file_missing", "severity": "fail", "detail": "The rendered voice file is missing."})
    else:
        try:
            with wave.open(str(rendered), "rb") as r:
                frames, rate = r.getnframes(), r.getframerate()
            if abs(frames / rate - timeline["edited_duration_seconds"]) > 2.0 / rate:
                findings.append({"type": "length_mismatch", "severity": "fail", "detail": f"The WAV is {frames / rate:.4f} s long, the plan says {timeline['edited_duration_seconds']:.4f} s."})
            elif deep:
                findings += _deep_compare(timeline, rendered, source_pcm)
        except (wave.Error, EOFError, OSError) as e:
            findings.append({"type": "file_unreadable", "severity": "fail", "detail": f"The rendered voice cannot be read: {e}"})
    stamps = [(f"speech {i + 1} start", m["edited_start_seconds"]) for i, m in enumerate(maps)] + [(f"speech {i + 1} end", m["edited_end_seconds"]) for i, m in enumerate(maps)]
    # speech positions are on a sample grid, not a frame grid: only the drift against the plan matters (checked above). `stamps` is exposed for the report.
    verdict = "fail" if any(f["severity"] == "fail" for f in findings) else "pass"
    return {"verdict": verdict, "findings": findings, "speech_stretches": len(maps), "frame_offsets": [round(frame_error(t, fps), 3) for _, t in stamps[:len(maps)]]}


def _deep_compare(timeline: dict, rendered: Path, source_pcm: Optional[bytes]) -> list[dict]:
    from app.build.stages.voice import decode_pcm  # local import: the stage module imports the pipeline
    rate, ch = timeline["source_sample_rate"], timeline["channels"]
    frame = 2 * ch
    src = source_pcm if source_pcm is not None else decode_pcm(timeline["source_voice"], rate, ch)
    with wave.open(str(rendered), "rb") as r:
        out = r.readframes(r.getnframes())
    edges = [0] + [a["anchor_sample"] for a in timeline["anchors"]] + [len(src) // frame]
    pos, problems = 0, []
    for i in range(len(edges) - 1):
        a, b = edges[i], edges[i + 1]
        if out[pos * frame:(pos + b - a) * frame] != src[a * frame:b * frame]:
            problems.append({"type": "speech_changed", "severity": "fail", "detail": f"Samples {a}-{b} of the narration differ from the source."})
            break
        pos += (b - a) + (timeline["anchors"][i]["pause_samples"] if i < len(timeline["anchors"]) else 0)
    return problems
