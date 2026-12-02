"""Narration context for the Sound Designer: what the voice-over says in each beat, mapped onto where the Voice REALLY is on the Premiere timeline.

Two halves, both local once the labels exist:
  * the labels: Claude reads the saved beats of Step 3 and tags each beat (species, VOCALIZATION / FEEDING / CONTACT / HERD / YOUNG, affirmed or negated, confidence, an exact quote). They are stored in a
    file of their own, `parts/<id>/analysis/narrative_beats_sfx.json`, next to `narrative_beats.json`, which is never touched (no fingerprint, no pipeline step depends on the labels).
  * the use: this module reads the labels, maps every beat to the timeline through the live position of the part's voice clip, and answers "what does the narration say about <event> of <species> at
    <t0..t1>?" with AFFIRMED / NEGATED / ABSENT (the narration covers the clip but does not mention it) / UNKNOWN (no verified narration there: Vision-only).
The narration is CONTEXT, never proof: it cannot place a sound that the picture does not support, and it cannot cancel one that the picture shows clearly."""
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from app.build.store import Paths, fingerprint, read_optional

TAGS_VERSION = "sfx-tags-1"
EVENTS = ("VOCALIZATION", "FEEDING", "CONTACT", "HERD", "YOUNG")
STATES = ("AFFIRMED", "NEGATED")
MIN_CONF = 0.5                  # a label below this is ignored when the plan is made
TICKS_PER_SECOND = 254016000000
FRAME_TOL_S = 0.1               # a voice clip whose timeline length differs from its source length by more than this was sped up, slowed down or changed


def species_vocabulary() -> list[str]:
    from app.sfx.vision import defs as D
    return [s for s in D.SPECIES if s != "no animal"]


# ------------------------------------------------------------------ the labels: what Claude is asked, and how its answer is checked
def schema() -> dict:
    ev = {"type": "object", "required": ["event", "state", "confidence", "quote"],
          "properties": {"event": {"type": "string", "enum": list(EVENTS)}, "state": {"type": "string", "enum": list(STATES)}, "confidence": {"type": "number"},
                         "species": {"type": "array", "items": {"type": "string", "enum": species_vocabulary()}}, "sentences": {"type": "array", "items": {"type": "integer"}}, "quote": {"type": "string"}}}
    return {"type": "object", "required": ["parts"],
            "properties": {"parts": {"type": "array", "items": {"type": "object", "required": ["part_id", "beats"], "properties": {
                "part_id": {"type": "string"},
                "beats": {"type": "array", "items": {"type": "object", "required": ["beat_id", "species", "events"], "properties": {
                    "beat_id": {"type": "string"}, "species": {"type": "array", "items": {"type": "string", "enum": species_vocabulary()}}, "events": {"type": "array", "items": ev}}}}}}}}}


TASK = """Label what the narration of each beat says about SOUND-relevant animal behaviour, so a sound designer can decide where animal sounds belong. The narration is the only evidence you have:
do not use general knowledge about animals, and do not guess what the picture shows.
For every beat return `species`: the animals the narration names (use only the allowed species codes; 'lions' -> lion, 'spotted hyenas' -> hyena, 'cape buffalo' -> buffalo, 'wildebeest' -> wildebeest).
Then list `events` ONLY where the text says something about them (an event the narration does not mention is simply not listed):
- VOCALIZATION: the animals make sounds (calls, whoops, roars, cries, shrieks, growls, snarls, trumpeting). `species` = who makes them.
- FEEDING: the animals eat, feed, devour, tear at a carcass, claim a share of the meal. `species` = who eats.
- CONTACT: physical clash between animals (attack, fight, bite, charge, collision). `species` = the animals involved.
- HERD: a group of the same kind acts or is present together (herd, pack, clan, troop, pride, family group, 'shape after shape joins'). `species` = the group's species.
- YOUNG: young animals (cubs, calves, pups, offspring, babies) are named as present or involved. `species` = the species of the young.
Each event has `state`: AFFIRMED when the text states or clearly implies it happens in this beat; NEGATED when the text says it does NOT happen ('No scream', 'without a sound'). A general fact that is not about this
moment ('lions have strong jaws') is not an event. `confidence` 0..1: 0.8 and above when the text says it directly, 0.5-0.8 when it is implied, never below 0.5 (then do not list it).
`quote`: the exact words from the beat text that support the event (copy them, at most 160 characters). `sentences` (optional): the numbers of the sentences that carry it, from `sentences` in the input.
Return every beat of the part once, in the same ids."""


def _norm(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def beats_fp(beats: list[dict]) -> str:
    """What the labels were made for: the ids and the words of the beats. A re-run of Step 3 that changes either makes the labels stale."""
    return fingerprint([[b["beat_id"], b["text"]] for b in beats])


def make_input(part_id: str, name: str, beats: list[dict], sentences: list[dict]) -> dict:
    out = []
    for b in beats:
        a, z = b["source_audio_start_seconds"], b["source_audio_end_seconds"]
        out.append({"beat_id": b["beat_id"], "text": b["text"], "sentences": [{"n": s["n"], "text": s["text"]} for s in sentences if s["end_seconds"] > a + 0.01 and s["start_seconds"] < z - 0.01]})
    return {"species_codes": species_vocabulary(), "parts": [{"part_id": part_id, "name": name, "beats": out}]}


def validate(data: dict, part_id: str, beats: list[dict], sentences: list[dict]) -> None:
    got = {p["part_id"]: p for p in data.get("parts", [])}
    if set(got) != {part_id}:
        raise ValueError(f"The answer must contain exactly this part: {part_id}.")
    by_id = {b["beat_id"]: b for b in beats}
    seen = [x["beat_id"] for x in got[part_id]["beats"]]
    if sorted(seen) != sorted(by_id):
        raise ValueError(f"Return every beat exactly once. Expected {sorted(by_id)}; you returned {sorted(seen)}.")
    allowed = set(species_vocabulary())
    for x in got[part_id]["beats"]:
        beat = by_id[x["beat_id"]]
        text = _norm(beat["text"])
        numbers = {s["n"] for s in sentences if s["end_seconds"] > beat["source_audio_start_seconds"] + 0.01 and s["start_seconds"] < beat["source_audio_end_seconds"] - 0.01}
        if any(s not in allowed for s in x["species"]):
            raise ValueError(f"Beat {x['beat_id']}: species must be codes from {sorted(allowed)}.")
        seen_events: set[tuple] = set()
        for e in x["events"]:
            where = f"Beat {x['beat_id']}, {e['event']}"
            if not 0.5 <= float(e["confidence"]) <= 1.0:
                raise ValueError(f"{where}: confidence must be between 0.5 and 1 (do not list an event you are less sure of).")
            q = _norm(e["quote"])
            if not q or q not in text:
                raise ValueError(f"{where}: the quote must be copied exactly from the beat text. Quote returned: {e['quote']!r}.")
            if any(s not in allowed for s in e.get("species", [])):
                raise ValueError(f"{where}: species must be codes from {sorted(allowed)}.")
            if any(n not in numbers for n in e.get("sentences", [])):
                raise ValueError(f"{where}: sentences must be numbers of the sentences of this beat: {sorted(numbers)}.")
            key = (e["event"], e["state"], tuple(sorted(e.get("species", []))))
            if key in seen_events:
                raise ValueError(f"{where}: the same event is listed twice.")
            seen_events.add(key)


def tags_path(paths: Paths, part_id: str) -> Path:
    return paths.part(part_id) / "analysis" / "narrative_beats_sfx.json"


def part_ids(paths: Paths) -> list[str]:
    rows = []
    for f in sorted(paths.root.glob("parts/*/analysis/narrative_beats.json")):
        d = read_optional(f) or {}
        if d.get("beats"):
            rows.append((d.get("order_index", 0), d.get("part_id") or f.parent.parent.name))
    return [p for _, p in sorted(rows)]


def tag_status(paths: Paths) -> dict:
    """present / missing / stale for every part that has beats; filesystem only (no Premiere, no Claude)."""
    parts = {}
    for pid in part_ids(paths):
        beats = (read_optional(paths.beats(pid)) or {}).get("beats", [])
        t = read_optional(tags_path(paths, pid))
        if not t:
            parts[pid] = {"state": "missing"}
        elif t.get("tags_version") != TAGS_VERSION or t.get("beats_fp") != beats_fp(beats):
            parts[pid] = {"state": "stale", "why": "labels were made for other beats" if t.get("tags_version") == TAGS_VERSION else "labels from an older version"}
        else:
            parts[pid] = {"state": "present", "events": sum(len(b.get("events", [])) for b in t.get("beats", []))}
    n = sum(1 for p in parts.values() if p["state"] == "present")
    return {"parts": parts, "present": n, "total": len(parts), "complete": bool(parts) and n == len(parts)}


# ------------------------------------------------------------------ where the voice really is
def _secs(v: Any) -> Optional[float]:
    try:
        return int(v) / TICKS_PER_SECOND
    except (TypeError, ValueError):
        return None


def voice_pieces(part_id: str, edited_duration: float, audio: Optional[dict]) -> tuple[Optional[list[tuple[float, float, float]]], str]:
    """The pieces of this part's voice file on the timeline, as (in, out, timeline_start) in seconds, read from the LIVE Premiere readback; or (None, why it cannot be trusted).
    Trusted only when: the part's voice file is on the timeline, no piece is disabled or time-stretched, the pieces do not overlap, the first piece starts at the beginning of the file and the last one ends
    where the voice of this build ends (the file in Premiere is the one the pipeline made)."""
    if not audio:
        return None, "the voice position could not be read from Premiere"
    suffix = f"/parts/{part_id}/audio/edited_voice.wav".lower()
    clips = [c for t in audio.get("tracks", []) for c in t.get("clips", []) if str(c.get("media") or "").replace("\\", "/").lower().endswith(suffix)]
    if not clips:
        return None, "the voice of this part is not on the timeline"
    pieces = []
    for c in clips:
        if c.get("disabled"):
            return None, "the voice clip is disabled"
        a, z, s, e = _secs(c.get("in_ticks")), _secs(c.get("out_ticks")), _secs(c.get("start_ticks")), _secs(c.get("end_ticks"))
        if None in (a, z, s, e):
            return None, "the voice clip positions are incomplete"
        if abs((e - s) - (z - a)) > FRAME_TOL_S:
            return None, "the voice clip is time-stretched or its length does not match its source range"
        pieces.append((a, z, s))
    pieces.sort()
    for p, q in zip(pieces, pieces[1:]):
        if q[0] < p[1] - FRAME_TOL_S:
            return None, "pieces of the voice overlap in the source"
    if pieces[0][0] > FRAME_TOL_S:
        return None, "the start of the voice file is not on the timeline"
    if abs(pieces[-1][1] - edited_duration) > FRAME_TOL_S:
        return None, "the voice in Premiere is not the voice rendered by the pipeline (its length differs)"
    return pieces, ""


def _to_timeline(pieces: list[tuple[float, float, float]], a: float, b: float) -> list[tuple[float, float]]:
    """The parts of the edited-voice range [a, b] that lie on the timeline, as timeline intervals."""
    out = []
    for pin, pout, start in pieces:
        lo, hi = max(a, pin), min(b, pout)
        if hi - lo > 0.02:
            out.append((round(start + lo - pin, 3), round(start + hi - pin, 3)))
    return out


def _to_edited(anchors: list[dict], x: float) -> float:
    return x + sum(a["pause_seconds"] for a in anchors if a["anchor_source_seconds"] <= x)


@dataclass
class TagEvent:
    event: str
    state: str
    confidence: float
    species: list[str]
    quote: str
    beat_id: str
    part_id: str
    spans: list[tuple[float, float]] = field(default_factory=list)       # where it applies on the timeline (the beat, or its sentences)


@dataclass
class Evidence:
    state: str                      # AFFIRMED | NEGATED | ABSENT | UNKNOWN
    confidence: float = 0.0
    quote: str = ""
    beat_id: str = ""
    part_id: str = ""


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


class Narration:
    """The narration as the planner sees it. `status` is what the plan reports (per part: labels, voice mapping, covered seconds)."""

    def __init__(self) -> None:
        self.events: list[TagEvent] = []
        self.beat_spans: list[tuple[float, float]] = []       # timeline stretches covered by verified narration (beats)
        self.status: dict[str, dict] = {}

    def usable(self) -> bool:
        return bool(self.beat_spans)

    def covered(self, t0: float, t1: float) -> float:
        return sum(_overlap(t0, t1, a, b) for a, b in self.beat_spans)

    def evidence(self, t0: float, t1: float, events: tuple[str, ...], species: Optional[str]) -> Evidence:
        span = max(t1 - t0, 1e-6)
        need = min(1.0, 0.5 * span)
        best: dict[str, tuple[float, TagEvent]] = {}
        for ev in self.events:
            if ev.event not in events or ev.confidence < MIN_CONF:
                continue
            if species is not None and ev.species and species not in ev.species:
                continue
            ov = sum(_overlap(t0, t1, a, b) for a, b in ev.spans)
            if ov >= need and (ev.state not in best or ov > best[ev.state][0]):
                best[ev.state] = (ov, ev)
        aff, neg = best.get("AFFIRMED"), best.get("NEGATED")
        pick = aff if aff and (not neg or aff[0] >= neg[0]) else neg
        if pick:
            e = pick[1]
            return Evidence(e.state, e.confidence, e.quote, e.beat_id, e.part_id)
        return Evidence("ABSENT" if self.covered(t0, t1) >= 0.5 * span else "UNKNOWN")

    def report(self) -> dict:
        return {"parts": self.status, "covered_seconds": round(sum(b - a for a, b in self.beat_spans), 1), "events": len(self.events)}


def build(paths: Paths, audio: Optional[dict]) -> Narration:
    """Reads the labels and the voice mapping of every part. A part whose labels are missing / stale, or whose voice cannot be verified on the timeline, contributes nothing (Vision-only there) and says why."""
    from app.build.sentences import sentence_list

    n = Narration()
    for pid in part_ids(paths):
        st: dict[str, Any] = {"tags": "missing", "voice": "unverified", "why": ""}
        n.status[pid] = st
        beats = (read_optional(paths.beats(pid)) or {}).get("beats", [])
        tags = read_optional(tags_path(paths, pid))
        if not tags:
            st["why"] = "no narration labels for this part"
            continue
        if tags.get("tags_version") != TAGS_VERSION or tags.get("beats_fp") != beats_fp(beats):
            st.update({"tags": "stale", "why": "the labels do not match the current beats"})
            continue
        st["tags"] = "present"
        tl = read_optional(paths.voice_timeline(pid)) or {}
        if "anchors" not in tl:
            st["why"] = "the voice timeline of this part is missing"
            continue
        pieces, why = voice_pieces(pid, float(tl.get("edited_duration_seconds") or 0.0), audio)
        if pieces is None:
            st["why"] = why
            continue
        st["voice"] = "verified"
        anchors = tl["anchors"]
        sentences = sentence_list(paths, pid) or []
        by_n = {s["n"]: s for s in sentences}
        covered = 0.0
        for b in tags.get("beats", []):
            beat = next((x for x in beats if x["beat_id"] == b["beat_id"]), None)
            if beat is None:
                continue
            a = _to_edited(anchors, beat["source_audio_start_seconds"])
            z = _to_edited(anchors, beat["source_audio_end_seconds"] - 0.02)           # a pause after the beat belongs to no beat
            beat_spans = _to_timeline(pieces, a, z)
            n.beat_spans += beat_spans
            covered += sum(y - x for x, y in beat_spans)
            for e in b.get("events", []):
                spans = beat_spans
                if e.get("sentences"):
                    spans = []
                    for k in e["sentences"]:
                        s = by_n.get(k)
                        if s:
                            spans += _to_timeline(pieces, _to_edited(anchors, s["start_seconds"]), _to_edited(anchors, s["end_seconds"] - 0.02))
                who = list(e.get("species") or b.get("species") or [])            # an event without its own species list speaks of the animals the beat names
                n.events.append(TagEvent(e["event"], e["state"], float(e["confidence"]), who, e.get("quote", ""), b["beat_id"], pid, spans))
        st["covered_seconds"] = round(covered, 1)
    return n
