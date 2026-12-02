"""Gap report: for every picture event the policy could NOT serve, one row the user can act on:
   where it is (position), what is needed, why it was skipped, the closest files already in the folder, and ready-to-use search words
   (Envato Elements search link + a SoundGen text prompt). The app never logs into or downloads from Envato; the user does that by hand and
   drops the files into the SFX folder, then the next run uses them."""
import csv
import io
import re
from dataclasses import dataclass, asdict
from typing import Optional
from urllib.parse import quote_plus

from .library import SfxLibrary
from .policy import Event, PolicyConfig, plan_events

SURFACE_WORDS = {
    "dry grass": ["grass", "dry"], "green grass": ["grass"], "shallow water": ["water", "wade", "splash"], "wet mud": ["mud", "squelch"],
    "bare soil": ["dirt", "ground"], "sand": ["sand", "dirt", "gravel"], "rocks": ["rock", "stone"], "dead leaves": ["leaves", "foliage"],
}
STEP_WORDS = ["footstep", "step", "walk", "run", "trot", "gallop", "hoof", "paw", "movement"]
DRINK_WORDS = ["drink", "lap", "slurp", "lick"]
VOCAL = re.compile(r"grunt|bellow|roar|growl|bark|call|trumpet|squeal|bleat|snort|howl|chirp")

CATEGORY_PLACED = "PLACED"
CATEGORY_LIBRARY = "LIBRARY GAP"
CATEGORY_PICTURE = "PICTURE UNCERTAIN"
CATEGORY_SHORT = "EVENT TOO SHORT"
CATEGORY_RULE = "NOT AUTOMATIC BY RULE"


@dataclass
class GapRow:
    clip: str
    start: float
    end: float
    event: str
    category: str
    need: str
    why: str
    closest_in_folder: str
    envato_search_url: str
    soundgen_prompt: str


def describe_need(ev: Event) -> tuple[str, list[str], str]:
    who = ev.species or "animal"
    surf = ev.surface or "unknown surface"
    if ev.type == "drinking":
        return f"{who} drinking water", [who, "drinking", "lapping", "water"], f"{who} drinking water, close up, lapping and gulping, wildlife documentary, no music"
    act = "running" if ev.type == "gallop" else "walking"
    kw = [who, "footsteps" if act == "walking" else "running", *SURFACE_WORDS.get(ev.surface or "", [])[:2]]
    herd = " (herd)" if ev.herd else ""
    prompt = f"{'herd of ' if ev.herd else ''}{who} {act} on {surf.replace('bare soil', 'dry dirt')}, natural footsteps, wildlife documentary, no music, no voice"
    return f"{who} {act} on {surf}{herd}", kw, prompt


def closest_files(lib: SfxLibrary, ev: Event, n: int = 3) -> list[str]:
    kws = SURFACE_WORDS.get(ev.surface or "", [])
    act_words = DRINK_WORDS if ev.type == "drinking" else STEP_WORDS
    scored = []
    for f in lib.files:
        if not f.usable or "music" in f.classes:
            continue
        name = f.relpath.lower()
        sc = 3 if (ev.species and f.species == ev.species) else 0
        sc += sum(2 for k in kws if k in name) if ev.type != "drinking" else sum(2 for k in ("water",) if k in name)
        sc += sum(2 for k in act_words if k in name)
        if ev.type != "drinking" and VOCAL.search(name):
            sc -= 4
        if sc >= 4:
            scored.append((sc, f.relpath.split("/", 1)[-1]))
    return [name for _, name in sorted(scored, key=lambda r: (-r[0], r[1]))[:n]]


def classify_skip(ev: Event, why: str) -> str:
    if ev.type in ("scene_cut",):
        return CATEGORY_RULE
    if "not certain" in why:
        return CATEGORY_PICTURE
    if "shorter" in why or "overlaps" in why:
        return CATEGORY_SHORT
    if ev.type == "drinking":
        return CATEGORY_LIBRARY if ev.species not in ("elephant", "horse", "dog") else CATEGORY_RULE
    if "species not certain" in why or "no foot type known" in why:
        return CATEGORY_PICTURE
    if any(k in why for k in ("no usable file", "no footstep surface")):
        return CATEGORY_LIBRARY
    return CATEGORY_RULE


def build_rows(clip: str, events: list[Event], lib: SfxLibrary, cfg: Optional[PolicyConfig] = None, seed: str = "") -> list[GapRow]:
    """One row per event that did NOT become a cue. Events that were placed produce no row."""
    cfg = cfg or PolicyConfig(paw_substitute_files=())      # the gap report states what the LIBRARY lacks: a PAW event stays a gap even when a stand-in file was placed
    rows: list[GapRow] = []
    for ev in events:
        if ev.type == "scene_cut":
            continue
        plan = plan_events([ev], lib, cfg, seed=seed or clip)
        if plan.cues:
            continue
        why = plan.skipped[0]["why"] if plan.skipped else ""
        need, kw, prompt = describe_need(ev)
        url = "https://elements.envato.com/sound-effects/" + quote_plus(" ".join(kw)).replace("%2B", "+")
        rows.append(GapRow(clip, round(ev.start, 2), round(ev.end, 2), ev.type, classify_skip(ev, why), need, why, " | ".join(closest_files(lib, ev)), url, prompt))
    return rows


def to_csv(rows: list[GapRow]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(GapRow.__annotations__.keys()))
    w.writeheader()
    for r in rows:
        w.writerow(asdict(r))
    return buf.getvalue()


def shopping_list(rows: list[GapRow]) -> list[tuple[str, int]]:
    """Distinct missing sounds, most needed first: what the user should add to the folder."""
    counts: dict[str, int] = {}
    for r in rows:
        if r.category in (CATEGORY_LIBRARY, CATEGORY_PICTURE):
            counts[r.need] = counts.get(r.need, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
