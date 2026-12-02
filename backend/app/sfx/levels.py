"""Default volume rules for automatic SFX (set by the user, 2026-11-20).

All values are the clip's Volume > Level as Premiere DISPLAYS it (0 dB = the level a clip starts with; see probe.jsx scale "premiere_ref"),
NOT a normalisation target: the same category always gets the same fixed value, whatever the file's own loudness.
The person still adjusts the final balance against the voice by hand."""
import re
from typing import Optional

VOICE_DB = 10.0                       # narration (the Sound Designer does not place voice; kept here so every default lives in one place)

ANIMAL_RANGE = (-15.0, -10.0)         # animal calls: the policy picks inside this range
ACTION_RANGE = (-15.0, -10.0)         # footsteps, running, water splash, impacts: the policy picks inside this range

# ambience: (category, volume, regex on the lower-case relpath). First match wins; the list is ordered specific -> general.
AMBIENCE_RULES = [
    ("MOUNTAIN_BIRD", -15.0, r"bird|chirp|sparrow|jungle|forest background"),                                 # bird beds: the word 'mountain' alone is NOT a bird (Mountain Wind is wind); 'Mountain Forest Birds' matches on 'bird'
    ("CRICKET",       -20.0, r"cricket|night insect|insect"),
    ("CICADA",        -20.0, r"cicada|\bve\b"),
    ("WATER",         -20.0, r"stream|river|waterfall|lake|brook|creek|\bsea\b|wave|ocean|water|rain|swamp|pond"),
    ("FROG",          -20.0, r"frog|toad"),                                                                           # insects / amphibians: same level as crickets
]
AMBIENCE_FALLBACK_DB = -20.0          # an ambience bed that matches no rule: the quietest listed value, flagged in the plan as a fallback


def ambience_level(relpath: str, group: Optional[str] = None) -> tuple[float, str, bool]:
    """(volume dB, category, matched). matched is False when the fallback was used, so the plan can say so instead of pretending."""
    low = relpath.lower().replace("\\", "/")
    # tokens in the NAME decide; a bird file in a 'Forest' folder is still a bird bed, a cricket file with 'bird' elsewhere in the path is not
    name = low.rsplit("/", 1)[-1]
    for cat, db, rx in AMBIENCE_RULES:
        if re.search(rx, name):
            return db, cat, True
    if group == "DAYTIME" or group == "WOODLAND_BUSH":
        return AMBIENCE_RULES[0][1], "BIRD_BED(group)", True
    return AMBIENCE_FALLBACK_DB, "FALLBACK", False


def _clamp(v: float, rng: tuple[float, float]) -> float:
    return max(rng[0], min(rng[1], v))


def action_level(action: str, tier: str, herd: bool = False) -> float:
    """Footsteps / running: louder for a run, a herd and clear evidence; quieter for a walk and for weaker evidence. Always inside ACTION_RANGE."""
    base = -10.0 if action == "RUN" else -12.0
    if herd and action == "RUN":
        base = -10.0
    if tier != "CLEAR":
        base -= 3.0                    # weaker evidence sits lower, never above -15
    return _clamp(base, ACTION_RANGE)


def layer_config() -> dict:
    """The levels of the animal tracks from data/animal_rules.json (configurable); the defaults here are the values decided on 2026-11-24."""
    try:
        from . import rules
        cfg = rules.load().get("layers") or {}
    except Exception:  # noqa: BLE001
        cfg = {}
    return {"ANIMALS": {"normal_db": -12.0, "loud_db": -10.0, "bed_db": -12.0, "bed_min_db": -18.0, **(cfg.get("ANIMALS") or {})},
            "ANIMALS_2": {"db": -15.0, "min_db": -15.0, "max_db": -15.0, **(cfg.get("ANIMALS_2") or {})},
            "ANIMALS_3": {"db": -16.5, "min_db": -18.0, "max_db": -15.0, **(cfg.get("ANIMALS_3") or {})}}


def layer_level(role: str = "ANIMALS", loud_call: bool = False) -> float:
    """Animal calls by track: ANIMALS -12 dB (-10 for a strong, deliberate call), ANIMALS_2 -15 dB, ANIMALS_3 -16.5 dB by default (the guard may go down to -18). All configurable."""
    c = layer_config()[role]
    if role == "ANIMALS":
        return c["loud_db"] if loud_call else c["normal_db"]
    return max(c["min_db"], min(c["max_db"], c["db"]))


def layer_range(role: str) -> tuple[float, float]:
    """(lowest, highest) dB the mix guard may use for this track."""
    c = layer_config()[role]
    return (c["normal_db"], c["loud_db"]) if role == "ANIMALS" else (c["min_db"], c["max_db"])


def animal_level(loud_call: bool = False, tier: str = "CLEAR") -> float:
    """Animal calls on the ANIMALS track: -10 for a strong call, -12 normally (configurable), -15 when the evidence is weak."""
    v = layer_level("ANIMALS", loud_call)
    if tier != "CLEAR":
        v = -15.0
    return _clamp(v, (-18.0, ANIMAL_RANGE[1]))


def bed_level() -> float:
    """A crowd bed on the ANIMALS track (a long group recording under the calls): `bed_db` (default the ANIMALS normal level), configurable."""
    c = layer_config()["ANIMALS"]
    return max(c["bed_min_db"], min(c["loud_db"], c["bed_db"]))


def bed_range() -> tuple[float, float]:
    """(lowest, highest) dB the mix guard may give a crowd bed."""
    c = layer_config()["ANIMALS"]
    return (c["bed_min_db"], c["bed_db"])
