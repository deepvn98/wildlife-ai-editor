"""Maps a library path to coarse sound classes, a species, and (for footsteps) the foot / surface / action schema.

Phase 1 = names only. There are no per-library rules: the footstep labels come from ONE small vocabulary of common words (below) applied to the
file name and the folder names. A label is set only when the words say it clearly; otherwise it stays UNKNOWN. Nothing here listens to the audio,
so every label is "claimed by the name", not "verified by ear"."""
import re
from dataclasses import dataclass, field
from typing import Optional

# ------------------------------------------------------------------ coarse classes (not footsteps)
CLASS_RULES: list[tuple[str, str]] = [
    (r"(^|/)nhạc epic/|(^|/)music/", "music"),
    (r"(^|/)water/(splash|small water)/|splash", "splash"),
    (r"(^|/)(ambient|weather|thunder|forest)/|wind grass", "ambience"),
    (r"(^|/)(horror hit|riser|whoosh|drop|drum|âm thanh hiếm)/", "impact"),
]

from . import rules as _rules  # noqa: E402


def _species_folders() -> dict:
    """folder name -> species, from data/animal_rules.json (and the machine's copy): a new species folder is one line of data."""
    return _rules.species_folders()

# ------------------------------------------------------------------ footstep vocabulary (shared by every library)
FOOT = ("HOOF", "PAW", "UNKNOWN")
SURFACE = ("SAND_DIRT", "GRASS", "WATER_MUD", "UNKNOWN")
ACTION = ("WALK", "RUN", "UNKNOWN")

# words that say the file is about footsteps / gaits (searched in the FILE NAME; folder names alone only make a file a weak candidate)
STEP_WORDS = ("footstep", "foot step", "steps", "hoof", "hoov", "gallop", "trot", "stampede", "stomp", "walking", "walk ", " walk", "running", "run ", " run", "_run", "sprint", "paws")
HOOF_WORDS = ("horse", "hoof", "hoov", "zebra", "wildebeest", "buffalo", "bison", "antelope", "impala", "gazelle", "deer", "goat", "sheep", "cow ", "cattle", "donkey", "giraffe", "herd", "pig", "boar")
PAW_WORDS = ("lion", "leopard", "cheetah", "tiger", "hyena", "wild dog", "wolf", "fox", "cat ", " cat", "dog", "paw", "bear", "jackal")
HUMAN_WORDS = ("shoe", "boot", "sneaker", "heel", "foley", "baseball", "fantasy", "quest", "game", "human", "woman", " man ", "barefoot", "dragging feet", "person")
SURFACE_WORDS = {
    "WATER_MUD": ("water", "mud", "wade", "wading", "puddle", "swamp", "marsh", "slosh", "squelch", "splash", "river", "stream"),
    "GRASS": ("grass", "foliage", "leaves", "leaf", "vegetation", "bush", "hay", "savanna", "savannah", "weeds"),
    "SAND_DIRT": ("dirt", "sand", "gravel", "soil", "dust", "pebble", "desert"),
}
OTHER_SURFACE_WORDS = ("snow", "ice", "wood", "concrete", "metal", "floor", "stairs", "carpet", "tile")  # exist in libraries but are outside the schema
RUN_WORDS = ("gallop", "run ", " run", "_run", "running", "stampede", "sprint", "charge", "trot")
WALK_WORDS = ("walk",)


@dataclass
class FootstepTags:
    foot: str = "UNKNOWN"
    surface: str = "UNKNOWN"
    action: str = "UNKNOWN"
    human_foley: bool = False
    weak_candidate: bool = False        # only the folder name suggested movement; the file name does not say footsteps
    evidence: dict = field(default_factory=dict)   # field -> the words that decided it
    risks: list = field(default_factory=list)      # reasons a human should listen before trusting the label
    source: str = "name"
    excluded: bool = False
    cadence_hz: Optional[float] = None
    cadence_conf: float = 0.0


def _find(words, text):
    return [w.strip() for w in words if w in text]


def footstep_tags(relpath: str) -> Optional[FootstepTags]:
    """None when the path does not look like footsteps at all (that file is not a footstep candidate)."""
    p = " " + relpath.replace("\\", "/").lower().replace("_", " ").replace("-", " ") + " "
    parts = relpath.replace("\\", "/").lower().split("/")
    fname = " " + parts[-1].rsplit(".", 1)[0].replace("_", " ").replace("-", " ") + " "
    folders = " " + " ".join(parts[:-1]).replace("_", " ") + " "
    step_hits = _find(STEP_WORDS, fname)
    weak = False
    if not step_hits:
        # "Horse water_1.wav" inside a folder named for running/walking: a candidate, but only weakly
        if any(f in parts[:-1] for f in ("running", "walking", "footsteps")) and any(_find(HOOF_WORDS + PAW_WORDS + HUMAN_WORDS, fname)):
            weak = True
        else:
            return None
    t = FootstepTags(weak_candidate=weak)
    text = fname + folders
    hoof, paw, human = _find(HOOF_WORDS, text), _find(PAW_WORDS, text), _find(HUMAN_WORDS, fname)
    if human:
        t.human_foley, t.excluded = True, True
        t.evidence["human"] = human
        t.risks.append("human/foley words in the name: excluded from animal footsteps")
    if hoof and paw:
        t.risks.append(f"name mixes hoof words {hoof} and paw words {paw}: foot left UNKNOWN")
    elif hoof:
        t.foot, t.evidence["foot"] = "HOOF", hoof
    elif paw:
        t.foot, t.evidence["foot"] = "PAW", paw
    surf = {k: _find(v, text) for k, v in SURFACE_WORDS.items()}
    surf = {k: v for k, v in surf.items() if v}
    if len(surf) == 1:
        (k, v), = surf.items()
        t.surface, t.evidence["surface"] = k, v
    elif len(surf) > 1:
        t.risks.append(f"name mentions several surfaces {sorted(surf)}: surface left UNKNOWN")
    elif _find(OTHER_SURFACE_WORDS, text):
        t.risks.append(f"surface outside the schema ({_find(OTHER_SURFACE_WORDS, text)})")
    run, walk = _find(RUN_WORDS, fname), _find(WALK_WORDS, fname)
    if run and walk:
        t.risks.append("name says both walk and run: action left UNKNOWN")
    elif run:
        t.action, t.evidence["action"] = "RUN", run
        if "trot" in " ".join(run):
            t.risks.append("'trot' mapped to RUN by convention; listen to confirm the pace")
    elif walk:
        t.action, t.evidence["action"] = "WALK", walk
    if weak:
        t.risks.append("only the folder name suggests movement; the file name does not say footsteps")
    if t.foot == "UNKNOWN" and not t.human_foley:
        t.risks.append("foot type unknown (could be a person or any animal)")
    if t.surface == "UNKNOWN" and not t.human_foley:
        t.risks.append("surface unknown")
    if t.action == "UNKNOWN" and not t.human_foley:
        t.risks.append("action (walk/run) unknown")
    # a species folder that disagrees with the file name
    SPECIES_FOLDERS = _species_folders()
    folder_sp = [SPECIES_FOLDERS[x] for x in parts[:-1] if x in SPECIES_FOLDERS]
    name_sp = [w.strip() for w in HOOF_WORDS + PAW_WORDS if w.strip() in fname and w.strip() in SPECIES_FOLDERS]
    if folder_sp and name_sp and folder_sp[0] not in name_sp:
        t.risks.append(f"folder species '{folder_sp[0]}' differs from file-name species {name_sp}")
    return t


def classify(relpath: str) -> tuple[list[str], Optional[str]]:
    p = relpath.replace("\\", "/").lower()
    classes: list[str] = []
    for rx, cls in CLASS_RULES:
        if re.search(rx, p) and cls not in classes:
            classes.append(cls)
    species = None
    for part in p.split("/")[:-1]:
        if part in _species_folders():
            species = _species_folders()[part]
            break
    if footstep_tags(relpath) is not None:
        classes.append("footsteps")
    elif species and "music" not in classes and "splash" not in classes:
        classes.append("vocal")
    if not classes:
        classes.append("other")
    return classes, species
