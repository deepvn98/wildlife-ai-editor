"""The animal-sound rules as DATA: which species each library folder means, what each file is (its event), and how each (event, context) is placed.

`data/animal_rules.json` ships with the app; a copy at <machine data>/sfx/animal_rules.json adds or replaces entries (species folders, filters, rules by id), so a new species or a new kind of
file needs no change in the Planner. The event of a file comes from its NAME: VOCALIZATION, FEEDING, CONTACT (and FOOTSTEPS / AMBIENCE from the existing classes); OTHER is never placed.
Nothing here listens to audio: every label is claimed by the name."""
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional

DEFAULT_FILE = Path(__file__).with_name("data") / "animal_rules.json"
_cache: dict = {}


def user_file() -> Optional[Path]:
    try:
        from .config import sfx_data_dir
        return sfx_data_dir() / "animal_rules.json"
    except Exception:  # noqa: BLE001
        return None


def _merge(base: dict, user: dict) -> dict:
    out = json.loads(json.dumps(base))
    for key in ("species_folders", "event_words", "file_filters"):
        out.setdefault(key, {}).update({k: v for k, v in (user.get(key) or {}).items() if not k.startswith("_")})
    rules = {r["id"]: r for r in out.get("rules", [])}
    for r in user.get("rules") or []:
        if "id" in r:
            rules[r["id"]] = r
    out["rules"] = [r for r in rules.values() if not r.get("disabled")]
    return out


@lru_cache(maxsize=256)
def rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


def load(path: Optional[Path] = None) -> dict:
    """The rules in force: the shipped file, plus the machine's copy when there is one. Cached until a file changes."""
    up = path if path is not None else user_file()
    stamp = (DEFAULT_FILE.stat().st_mtime_ns, up.stat().st_mtime_ns if up and up.is_file() else 0, str(up))
    if _cache.get("stamp") != stamp:
        base = json.loads(DEFAULT_FILE.read_text(encoding="utf-8"))
        if up and up.is_file():
            try:
                base = _merge(base, json.loads(up.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass                                   # an unreadable personal file never stops the plan: the shipped rules stay in force
        _cache.update({"stamp": stamp, "rules": base})
    return _cache["rules"]


def norm(name: str) -> str:
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return re.sub(r"[_\-.]+", " ", stem).lower()


def species_folders() -> dict[str, str]:
    return load()["species_folders"]


def _name(relpath: str) -> str:
    return norm(relpath.replace("\\", "/").rsplit("/", 1)[-1])


def event_of(relpath: str, classes: Iterable[str], species: Optional[str]) -> Optional[str]:
    """FOOTSTEPS / AMBIENCE from the existing classes; for a file in a species folder: FEEDING, CONTACT, VOCALIZATION or OTHER from its name."""
    classes = list(classes)
    if "footsteps" in classes:
        return "FOOTSTEPS"
    if "ambience" in classes:
        return "AMBIENCE"
    if not species or any(c in classes for c in ("music", "impact", "splash")):
        return None
    w = load()["event_words"]
    name = _name(relpath)
    for ev in ("FEEDING", "CONTACT"):
        if rx(w[ev]).search(name):
            return ev
    if rx(w["VOCAL"]).search(name):
        return "VOCALIZATION"
    if rx(w["OTHER"]).search(name):
        return "OTHER"
    return "VOCALIZATION"


def is_loud(relpath: str) -> bool:
    return bool(rx(load()["event_words"]["LOUD"]).search(_name(relpath)))


def files_for(files: Iterable, species: Optional[str], events=("VOCALIZATION",), include: Optional[str] = None, exclude: Optional[str] = None, species_filters: bool = True) -> list[str]:
    """Relative paths (sorted) of the usable library files of this species whose event is in `events`, after the species' name filters (unless a rule that selects its own files switches them off) and the rule's own."""
    flt = load().get("file_filters", {}).get(species or "", {}) if species_filters else {}
    inc = [p for p in (flt.get("include"), include) if p]
    exc = [p for p in (flt.get("exclude"), exclude) if p]
    out = []
    for f in files:
        if not f.usable or f.species != species or getattr(f, "event", None) not in events:
            continue
        name = f.relpath.replace("\\", "/").rsplit("/", 1)[-1]
        if any(not rx(p).search(name) for p in inc) or any(rx(p).search(name) for p in exc):
            continue
        out.append(f.relpath)
    return sorted(out)
