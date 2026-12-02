"""Ambience system for the automatic Sound Designer: which library files are continuous BEDS for which habitat / time / water situation, and a plan of bed layers.

Pure Python + the library index; it knows nothing about Premiere and writes nothing to it. Everything is auditable:
  * every file gets GROUPS (a file may belong to several) with the evidence for each (user override, file/folder name, optional audio tags) and a KIND:
    BED (continuous, usable under a scene) / MIXED (bed with events) / EVENT (short calls, hits). Only BEDS are ever placed as ambience;
  * a group is accepted for a file only with NAME evidence or a user override. Audio tags alone are never enough (a sea-wave file tagged "Wind" must not become dry-season wind);
  * nothing is guessed: an unknown time of day / habitat skips that layer (reason logged), and a group without a bed in the library becomes a GAP row, never a wrong stand-in;
  * levels are the fixed per-category values of levels.py; very quiet beds are flagged, not silently boosted.
Three INDEPENDENT axes per file (never derived from one another):
  * environment: DRY_SEASON, RAINY_SEASON, WETLAND, RIVER_LAKE, SEA_COAST, GRASSLAND_SAVANNAH, WOODLAND_BUSH (several allowed),
  * time of day: DAY and/or NIGHT (the DAYTIME / NIGHTTIME groups), so a cricket bed can be DAY with any environment,
  * kind: BED / MIXED / EVENT, from the audio's steadiness or the user's decision.
Group evidence comes from the FILE NAME only. A folder name (Forest, Bird, Tree ...) is never evidence: it can only let a file into the candidate set.
A user decision made from the name list is recorded as such (heard = False): it is applied, but the file stays on the "listen and check" list until the person says they listened.
User overrides (ambience_overrides.json) have the highest priority: groups (replace all), confirm_groups (add, keep the rest), deny_groups (never), pending_groups (reviewed, undecided: never auto-selected), kind, exclude."""
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .levels import ambience_level
from .library import SfxFile, SfxLibrary, decode
from .paths import in_any_folder, lookup

GROUPS = ["DAYTIME", "NIGHTTIME", "DRY_SEASON", "RAINY_SEASON", "WETLAND", "RIVER_LAKE", "SEA_COAST", "GRASSLAND_SAVANNAH", "WOODLAND_BUSH"]
KINDS = ("BED", "MIXED", "EVENT")
LAYER_NAMES = ("BASE", "INSECT", "BIRD", "WATER")
TIME_GROUPS = {"DAYTIME": "DAY", "NIGHTTIME": "NIGHT"}
ROLES = ("BIRD", "INSECT", "WATER", "WIND", "RAIN", "OTHER")

NAME_WORDS = {
    "DAYTIME": r"\bday\b|morning|cicada|summer|bird|chirp|sparrow|dawn|landscape",
    "NIGHTTIME": r"night|cricket|\bowl|frog|toad|nocturn",
    "DRY_SEASON": r"\bdry\b|desert|dust|arid|harsh wind|wind grass|rustl",
    "RAINY_SEASON": r"\brain|thunder|storm|drizzle",
    "WETLAND": r"swamp|marsh|wetland|pond|frog|duck|goose|heron|stork|crane|bubble|\bbog\b",
    "RIVER_LAKE": r"river|stream|waterfall|\blake|brook|creek",
    "SEA_COAST": r"\bsea\b|ocean|\bwaves?\b|\bsurf|shore|coast",
    "GRASSLAND_SAVANNAH": r"savann?ah?|grass|landscape|\bherb\b|plains|steppe",
    "WOODLAND_BUSH": r"forest|jungle|\btree|\bbush|woodland|foliage|canopy",
}
AUDIO_WORDS = {   # optional audio-tag support (AST labels). It can raise the evidence of a group the NAME already names; it never creates one.
    "DAYTIME": {"Bird", "Chirp, tweet", "Insect", "Cicada"}, "NIGHTTIME": {"Cricket", "Frog", "Croak", "Owl", "Hoot", "Insect"}, "DRY_SEASON": {"Wind", "Rustling leaves"},
    "RAINY_SEASON": {"Rain", "Raindrop", "Thunderstorm", "Thunder"}, "WETLAND": {"Frog", "Croak", "Water", "Trickle, dribble"},
    "RIVER_LAKE": {"Stream", "Waterfall", "Gurgling", "Trickle, dribble", "Water"}, "SEA_COAST": {"Ocean", "Waves, surf"},
    "GRASSLAND_SAVANNAH": {"Wind", "Rustling leaves", "Insect", "Bird"}, "WOODLAND_BUSH": {"Bird", "Rustling leaves", "Insect", "Chirp, tweet"},
}
AMBIENCE_FOLDERS = {"ambient", "weather", "thunder", "forest", "water", "bird", "tree", "âm thanh hiếm"}
CANDIDATE_NAME = re.compile(r"ambien|night|cricket|rain|wind|stream|river|wave|swamp|marsh|frog|owl|forest|jungle|savann|thunder|storm|waterfall|pond|bird|sea\b|ocean|summer")
NOT_AMBIENCE_FOLDERS = ("nhạc", "music", "running", "footstep")
EVENT_NAME = re.compile(r"call|scream|bark|roar|growl|grunt|howl|hit|splash|crash|bellow|moan|meow|squeak|clap|strike|single|one shot|snort|flapping|screaming|pecking")
WIND_NAME = re.compile(r"wind|grass|rustl|leaves")
VERY_QUIET_DBFS = -45.0          # a fixed-level bed this quiet will be hard to hear: flagged
MIN_BED_S = 20.0
TYPICAL_BED_DBFS = -30.0         # ranking only: beds near this level are preferred (the approved test beds sit at -29 .. -40)


@dataclass
class BedStats:
    cv: float            # variation of the 1-second level (0 = perfectly steady)
    peak_gap_db: float   # how far isolated peaks stand above the typical level
    quiet_share: float   # share of near-silent seconds


@dataclass
class GroupEvidence:
    evidence: list[str]
    strength: int            # 0 weak (audio only), 1 name, 2 name + audio; user override = 3
    user_confirmed: bool = False
    heard: bool = False                 # the person listened to it (a decision made from a list of names is NOT this)
    pending: bool = False               # reviewed and left undecided: never auto-selected


@dataclass
class AmbienceFile:
    relpath: str
    duration_s: float
    rms_dbfs: float
    kind: str                                  # BED | MIXED | EVENT
    role: str                                  # BIRD | INSECT | WATER | WIND | RAIN | OTHER
    groups: dict = field(default_factory=dict)  # group -> GroupEvidence
    stats: Optional[BedStats] = None
    very_quiet: bool = False
    kind_source: str = "audio"                 # audio | override | duration
    preferred_for: list = field(default_factory=list)   # layers (BASE | INSECT | BIRD | WATER) for which the PERSON prefers this file: it is ranked before any other bed of that layer

    def selectable(self, group: str) -> bool:
        g = self.groups.get(group)
        return bool(g) and not g.pending and self.kind == "BED" and self.duration_s >= MIN_BED_S and (g.user_confirmed or g.strength >= 1)

    @property
    def environments(self) -> list[str]:
        return sorted(g for g in self.groups if g not in TIME_GROUPS)

    @property
    def times(self) -> list[str]:
        return sorted(TIME_GROUPS[g] for g in self.groups if g in TIME_GROUPS)


# ------------------------------------------------------------------------------------------------ stats (decoded from the audio, cached)
def measure_bed_stats(path: Path, seconds: float = 75.0) -> Optional[BedStats]:
    import numpy as np
    x = decode(path, seconds)
    if len(x) < 16000 * 3:
        return None
    n = len(x) // 16000
    rms = np.sqrt(np.mean(x[: n * 16000].reshape(n, 16000) ** 2, axis=1)) + 1e-9
    db = 20 * np.log10(rms)
    return BedStats(round(float(np.std(rms) / np.mean(rms)), 2), round(float(np.percentile(db, 98) - np.median(db)), 1), round(float(np.mean(db < np.median(db) - 12)), 2))


def kind_of(duration: float, stats: Optional[BedStats], name: str) -> str:
    if stats is None:
        return "EVENT" if duration < MIN_BED_S else "MIXED"          # without a measurement a long file is at most MIXED, never a bed
    if duration >= MIN_BED_S and stats.cv <= 0.6 and stats.quiet_share <= 0.3 and stats.peak_gap_db <= 14:
        return "BED"
    if duration < 12 or EVENT_NAME.search(name) or stats.quiet_share > 0.5 or stats.peak_gap_db > 20:
        return "EVENT"
    return "MIXED"


def role_of(relpath: str) -> str:
    name = relpath.lower().replace("\\", "/").rsplit("/", 1)[-1]
    if re.search(r"\brain|drizzle|thunder", name):          # 'storm' alone is not rain: "Harsh Wind Blowing Storm" is wind
        return "RAIN"
    _, cat, matched = ambience_level(relpath)
    if cat in ("MOUNTAIN_BIRD", "BIRD_BED(group)"):
        return "BIRD"
    if cat in ("CRICKET", "CICADA", "FROG"):
        return "INSECT"
    if cat == "WATER":
        return "WATER"
    return "WIND" if WIND_NAME.search(name) else "OTHER"


# ------------------------------------------------------------------------------------------------ overrides
def load_overrides(path: Optional[Path]) -> tuple[dict, list[str]]:
    """{relpath: {groups?, confirm_groups?, deny_groups?, pending_groups?: [...], preferred_for?: [BASE|INSECT|BIRD|WATER], kind?: BED|MIXED|EVENT, exclude?, heard?: bool, status?, note?}} -> (valid entries, warnings). A bad entry is reported and ignored."""
    if not path or not Path(path).exists():
        return {}, []
    warnings: list[str] = []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {}, [f"{path}: not valid JSON ({e}); ignored"]
    valid_groups = set(GROUPS) | set((data.get("new_group") or {}).keys())
    out = {}
    for rel, o in (data.get("overrides") or {}).items():
        if not isinstance(o, dict):
            warnings.append(f"override {rel}: not an object; ignored")
            continue
        bad = [g for k in ("groups", "confirm_groups", "deny_groups", "pending_groups") for g in o.get(k, []) if g not in valid_groups]
        badp = [x for x in o.get("preferred_for", []) if x not in LAYER_NAMES]
        if badp:
            warnings.append(f"override {rel}: unknown layer {badp} in preferred_for; ignored")
            continue
        if bad or (o.get("kind") and o["kind"] not in KINDS):
            warnings.append(f"override {rel}: unknown group {bad} / kind {o.get('kind')}; ignored")
            continue
        out[rel] = o
    return out, warnings


# ------------------------------------------------------------------------------------------------ index
class AmbienceIndex:
    def __init__(self, files: list[AmbienceFile], warnings: Optional[list[str]] = None):
        self.files = files
        self.warnings = warnings or []
        self._by_rel = {f.relpath: f for f in files}

    @staticmethod
    def build(lib: SfxLibrary, overrides_path: Optional[Path] = None, stats_cache: Optional[Path] = None,
              stats_fn: Optional[Callable[[Path], Optional[BedStats]]] = None, audio_tags: Optional[dict] = None) -> "AmbienceIndex":
        overrides, warnings = load_overrides(overrides_path)
        cache: dict = {}
        if stats_cache and Path(stats_cache).exists():
            try:
                cache = json.loads(Path(stats_cache).read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                cache = {}
        fn = stats_fn or measure_bed_stats
        out: list[AmbienceFile] = []
        dirty = False
        for f in lib.files:
            low = f.relpath.lower().replace("\\", "/")
            parts = low.split("/")
            ov = lookup(overrides, f.relpath)
            if ov and ov.get("exclude"):
                continue
            if not f.usable or any(d.startswith(p) for d in parts[:-1] for p in NOT_AMBIENCE_FOLDERS) or (f.footstep and f.footstep.get("foot")):
                continue
            if not (ov or in_any_folder(f.relpath, AMBIENCE_FOLDERS) or CANDIDATE_NAME.search(parts[-1])):
                continue
            stats = None
            if not (ov and ov.get("kind")) and f.duration_s >= MIN_BED_S:
                key = f"{f.size}:{f.mtime_ns}"
                c = cache.get(f.relpath)
                if c and c.get("key") == key and c.get("stats") is not None:
                    stats = BedStats(**c["stats"])
                else:
                    stats = fn(lib.root / f.relpath)
                    cache[f.relpath] = {"key": key, "stats": asdict(stats) if stats else None}
                    dirty = True
            if ov and ov.get("kind"):
                kind, src = ov["kind"], "override"
            else:
                kind, src = kind_of(f.duration_s, stats, parts[-1]), "audio"
            tags = (audio_tags or {}).get(f.relpath, {})
            groups: dict[str, GroupEvidence] = {}
            heard = bool(ov and ov.get("heard"))
            label = f"override ({ov.get('status', 'user')}{'' if heard else ', not listened'})" if ov else ""
            if ov and ov.get("groups") is not None:
                groups = {g: GroupEvidence([label], 3, True, heard) for g in ov["groups"]}
            else:
                for g, rx in NAME_WORDS.items():
                    m = re.findall(rx, parts[-1])                                  # the FILE name only: a folder name is never evidence
                    aw = sorted(w for w in AUDIO_WORDS[g] if tags.get(w, 0) >= 0.25)
                    if m:
                        groups[g] = GroupEvidence([f"name: {sorted(set(m))[:3]}"] + ([f"audio: {aw[:2]}"] if aw else []), 2 if aw else 1)
                    elif aw:
                        groups[g] = GroupEvidence([f"audio only: {aw[:2]}"], 0)      # kept for the report, never selected
                if ov:
                    for g in ov.get("confirm_groups", []):
                        groups[g] = GroupEvidence([label], 3, True, heard)
                    for g in ov.get("deny_groups", []):
                        groups.pop(g, None)
                    for g in ov.get("pending_groups", []):
                        if g in groups:
                            groups[g].pending = True
                        else:
                            groups[g] = GroupEvidence([f"{label}; undecided"], 0, False, False, True)
            out.append(AmbienceFile(f.relpath, f.duration_s, f.rms_dbfs, kind, role_of(f.relpath), groups, stats, f.rms_dbfs < VERY_QUIET_DBFS, src, list((ov or {}).get("preferred_for", []))))
        if stats_cache and dirty:
            Path(stats_cache).write_text(json.dumps(cache), encoding="utf-8")
        return AmbienceIndex(sorted(out, key=lambda a: a.relpath), warnings)

    @staticmethod
    def rank_key(f: AmbienceFile, group: str, layer: Optional[str] = None) -> tuple:
        """Best first: a file the person prefers for this layer, then not very quiet, then more evidence, then closest to a typical bed level (6 dB bands), then longer."""
        return (0 if (layer and layer in f.preferred_for) else 1, f.very_quiet, -f.groups[group].strength, round(abs(f.rms_dbfs - TYPICAL_BED_DBFS) / 6.0), -f.duration_s, f.relpath)

    def beds(self, group: str, role: Optional[str] = None, confirmed_only: bool = False, layer: Optional[str] = None) -> list[AmbienceFile]:
        """Selectable beds for a group, best first: not very quiet, then user-confirmed / more evidence, then closest to a typical bed level (6 dB bands), then longer."""
        res = [f for f in self.files if f.selectable(group) and (role is None or f.role == role) and (not confirmed_only or f.groups[group].user_confirmed)]
        return sorted(res, key=lambda f: self.rank_key(f, group, layer))

    def coverage(self) -> list[dict]:
        rows = []
        for g in GROUPS:
            members = [f for f in self.files if g in f.groups]
            beds = self.beds(g)
            rows.append({"group": g, "files": len(members), "beds": len(beds), "confirmed_beds": sum(1 for f in beds if f.groups[g].user_confirmed), "heard_beds": sum(1 for f in beds if f.groups[g].heard),
                         "events": sum(1 for f in members if f.kind == "EVENT"), "mixed": sum(1 for f in members if f.kind == "MIXED"),
                         "roles": sorted({f.role for f in beds}), "status": ("GAP" if not beds else "THIN" if len(beds) < 2 else "OK" if any(f.groups[g].heard for f in beds)
                                  else "CONFIRMED_NOT_LISTENED" if any(f.groups[g].user_confirmed for f in beds) else "UNCONFIRMED")})
        return rows

    def review_list(self) -> list[dict]:
        """Files a person still has to listen to or decide on, with the reason. Name-based decisions are never counted as listened."""
        rows = []
        for f in self.files:
            for g, ev in sorted(f.groups.items()):
                reasons = []
                if ev.pending:
                    reasons.append("PENDING: reviewed, undecided, never auto-selected")
                elif ev.user_confirmed and not ev.heard:
                    reasons.append("NOT LISTENED: confirmed from the list of names")
                elif not ev.user_confirmed and ev.strength >= 1 and f.kind == "BED":
                    reasons.append("NAME ONLY: nobody confirmed it")
                if reasons and f.kind == "BED" and f.very_quiet:
                    reasons.append("VERY QUIET file")
                if reasons:
                    rows.append({"relpath": f.relpath, "group": g, "kind": f.kind, "role": f.role, "duration_s": round(f.duration_s), "rms_dbfs": round(f.rms_dbfs, 1), "reasons": reasons})
        return rows

    def to_dict(self) -> dict:
        return {"files": [asdict(f) for f in self.files], "warnings": self.warnings}


SEARCH_WORDS = {
    "DAYTIME": "savanna daytime ambience, birds and insects", "NIGHTTIME": "african night ambience crickets frogs", "DRY_SEASON": "dry wind ambience, dry grass rustling, desert wind",
    "RAINY_SEASON": "rain ambience loop, rain on leaves, long thunder", "WETLAND": "swamp wetland ambience water birds frogs", "RIVER_LAKE": "river stream ambience, lake water lapping",
    "SEA_COAST": "sea waves shore ambience", "GRASSLAND_SAVANNAH": "savanna grassland ambience wind in grass", "WOODLAND_BUSH": "bushland woodland ambience birds wind in trees",
}


def gap_rows(index: AmbienceIndex) -> list[dict]:
    """What the LIBRARY lacks: one row per group without a bed, with a single one, or whose beds rest on file-name evidence only with nobody's decision (UNCONFIRMED). Groups whose beds the person confirmed from names
    but has not listened to (CONFIRMED_NOT_LISTENED) are not gaps: they are on index.review_list().
    Ready search words included. Nothing is downloaded or filled in."""
    return [{"group": r["group"], "status": r["status"], "beds": r["beds"], "need": SEARCH_WORDS[r["group"]],
             "envato_search": "https://elements.envato.com/sound-effects/" + SEARCH_WORDS[r["group"]].replace(",", "").replace(" ", "+")}
            for r in index.coverage() if r["status"] in ("GAP", "THIN", "UNCONFIRMED")]


# ------------------------------------------------------------------------------------------------ scenes -> layers
@dataclass
class Scene:
    start: float
    end: float
    time_of_day: Optional[str] = None      # DAY | NIGHT | None (unknown)
    habitat: Optional[str] = None          # GRASSLAND | WOODLAND | WETLAND | None
    season: Optional[str] = None           # DRY | RAINY | None
    water: Optional[str] = None            # RIVER | SEA | RAIN | SWAMP | None
    birds: Optional[bool] = None           # False = the scene is known to have no birdlife (no bird bed); None = unknown (a bird bed is allowed by day)


@dataclass
class AmbienceConfig:
    assume_daytime: bool = False           # unknown time of day: False = skip the day/night layers (logged); True = treat as DAY
    min_stretch_s: float = 3.0
    max_gap_s: float = 0.3                 # scenes closer than this are one stretch
    pieces_from_top: int = 2               # a layer may rotate over its best N files
    edge_room_s: float = 8.0               # a piece must leave this much of its file for a random start
    allow_name_only: bool = False          # False: only beds the PERSON confirmed are placed; a file that only its name vouches for is never chosen automatically


# layer -> ordered (group, role) options; the first option that has a selectable bed wins. Alternatives are listed explicitly: nothing outside them is ever used.
def layer_options(layer: str, sc: Scene, cfg: AmbienceConfig) -> tuple[list[tuple[str, Optional[str]]], str]:
    tod = sc.time_of_day or ("DAY" if cfg.assume_daytime else None)
    if layer == "BASE":
        if sc.water == "RAIN" or sc.season == "RAINY":
            return [("RAINY_SEASON", "RAIN")], ""
        opts = []
        if sc.season == "DRY":
            opts.append(("DRY_SEASON", "WIND"))
        if sc.habitat == "GRASSLAND":
            opts += [("GRASSLAND_SAVANNAH", "WIND"), ("DRY_SEASON", "WIND")]
        elif sc.habitat == "WOODLAND":
            opts.append(("WOODLAND_BUSH", "WIND"))
        elif sc.habitat == "WETLAND":
            opts.append(("WETLAND", None))
        return (opts, "") if opts else ([], "habitat and season unknown")
    if layer == "INSECT":
        if tod is None:
            return [], "time of day unknown"
        return ([("DAYTIME", "INSECT")] if tod == "DAY" else [("NIGHTTIME", "INSECT"), ("NIGHTTIME", None)]), ""
    if layer == "BIRD":
        if tod is None:
            return [], "time of day unknown"
        if tod == "NIGHT":
            return [], "no bird bed at night"
        if sc.birds is False:
            return [], "scene marked without birds"
        return [("DAYTIME", "BIRD"), ("WOODLAND_BUSH", "BIRD")], ""
    if layer == "WATER":
        if sc.water == "RIVER":
            return [("RIVER_LAKE", "WATER")], ""
        if sc.water == "SEA":
            return [("SEA_COAST", "WATER")], ""
        if sc.water == "SWAMP":
            return [("WETLAND", None)], ""
        return [], "no water in the scene"
    return [], f"unknown layer {layer}"


LAYERS = ("BASE", "INSECT", "BIRD", "WATER")


def _h(key: str) -> int:
    return int(hashlib.sha256(key.encode()).hexdigest(), 16)


def plan_ambience(scenes: list[Scene], index: AmbienceIndex, cuts: Optional[list[float]] = None, cfg: Optional[AmbienceConfig] = None, seed: str = "") -> dict:
    """{'layers': {layer: [cue, ...]}, 'skipped': [...], 'gaps': [...]}. Cues are plan-file compatible: cue_id, sfx (relpath, the caller adds the folder), start, duration, src_offset, gain_db, note."""
    cfg = cfg or AmbienceConfig()
    cuts = sorted(set(cuts or []))
    layers: dict[str, list] = {l: [] for l in LAYERS}
    skipped, gaps = [], []
    for layer in LAYERS:
        # per scene: the chosen (group, role) or the reason it has none
        choice: list[tuple[Scene, Optional[tuple[str, Optional[str]]]]] = []
        for sc in sorted(scenes, key=lambda s: s.start):
            opts, why = layer_options(layer, sc, cfg)
            have = [(g, r) for g, r in opts if index.beds(g, r, not cfg.allow_name_only, layer)]
            pick = next((o for o in have if not index.beds(o[0], o[1], not cfg.allow_name_only, layer)[0].very_quiet), None) or (have[0] if have else None)      # an option whose best bed is audible wins over one with only a very quiet bed
            if pick is None:
                if opts:
                    why = f"no usable bed in the library for {' / '.join(g for g, _ in opts)}"
                    gaps.append({"layer": layer, "start": sc.start, "end": sc.end, "need": [g for g, _ in opts], "why": why})
                skipped.append({"layer": layer, "start": sc.start, "end": sc.end, "why": why})
            choice.append((sc, pick))
        # stretches: consecutive scenes with the same pick
        stretches: list[list] = []
        for sc, pick in choice:
            if pick is None:
                continue
            if stretches and stretches[-1][2] == pick and sc.start - stretches[-1][1] <= cfg.max_gap_s:
                stretches[-1][1] = sc.end
            else:
                stretches.append([sc.start, sc.end, pick])
        for n, (a, b, (group, role)) in enumerate(stretches):
            if b - a < cfg.min_stretch_s:
                skipped.append({"layer": layer, "start": a, "end": b, "why": f"stretch shorter than {cfg.min_stretch_s} s"})
                continue
            ranked = index.beds(group, role, not cfg.allow_name_only, layer)
            top = ranked[: cfg.pieces_from_top]
            best = ranked[0]
            tier = [f for f in top if index.rank_key(f, group, layer)[:4] == index.rank_key(best, group, layer)[:4]]      # rotate only over equally good files (the person's preferred file is alone in its tier)
            usable = [f for f in tier if f.duration_s - cfg.edge_room_s > 5.0] or tier[:1]
            shortest = min(f.duration_s - cfg.edge_room_s for f in usable)          # every interval must fit EVERY file it may rotate over, so seams land on cuts, not mid-file
            k = max(1, int(-(-(b - a) // max(shortest, 1.0))))
            bounds = [a] + [min(cuts, key=lambda c: abs(c - (a + (b - a) * i / k))) if cuts else a + (b - a) * i / k for i in range(1, k)] + [b]
            bounds = sorted(set(bounds))
            i = 0
            for x, y in zip(bounds, bounds[1:]):
                t = x
                while t < y - 1e-6:                       # an interval longer than the file is covered by several pieces: never a silent hole
                    f = usable[(_h(f"{seed}:{layer}:{n}") + i) % len(usable)]
                    piece = min(y - t, f.duration_s - 1.0)
                    room = max(0.0, f.duration_s - piece)
                    off = round((_h(f"{seed}:{layer}:{n}:{i}:off") % int(room * 10 + 1)) / 10.0, 2) if room > 0 else 0.0
                    db, cat, matched = ambience_level(f.relpath, group)
                    note = f"{layer} {group}/{f.role} [{cat}{'' if matched else ', fallback level'}] evidence {f.groups[group].evidence[0]}" + (" | VERY QUIET file, may need a manual lift" if f.very_quiet else "")
                    layers[layer].append({"cue_id": f"AMB-{layer}-{n + 1:02d}-{i + 1:02d}", "sfx": f.relpath, "start": round(t, 3), "duration": round(piece, 3), "src_offset": off,
                                          "gain_db": db, "note": note, "layer": layer, "group": group})
                    t += piece
                    i += 1
    return {"layers": layers, "skipped": skipped, "gaps": gaps}


def to_plan_file(cues: list[dict], library_root: Path, meta: dict) -> dict:
    """The layer's cues in the plan-file format the Premiere tool reads (absolute sfx path). Writing it to disk is up to the caller; nothing is sent anywhere."""
    root = str(Path(library_root)).replace("\\", "/").rstrip("/") + "/"
    return {"source": "ambience", "timeline": meta, "cues": [{k: v for k, v in {**c, "sfx": root + c["sfx"]}.items() if k not in ("layer", "group")} for c in cues]}
