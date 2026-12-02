"""SFX Library Indexer (phase 1): scans a folder, measures each audio file locally (ffprobe/ffmpeg), labels it from its NAME and folders, and caches the result.
Nothing is uploaded and no model is used. Incremental: a file is re-measured only when its size or mtime changes.

Footsteps carry foot (HOOF/PAW/UNKNOWN), surface (SAND_DIRT/GRASS/WATER_MUD/UNKNOWN) and action (WALK/RUN/UNKNOWN). Labels come from the name vocabulary in
taxonomy.py, can be overridden per file in sfx_overrides.json (the audio files are never touched), and stay UNKNOWN when the name does not say.
Cadence (steps per second) is measured from the audio envelope and stored only when it is reliable; it is metadata, it never sets a label."""
import json
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

from .paths import is_music, lookup
from . import rules
from .taxonomy import ACTION, FOOT, SURFACE, FootstepTags, classify, footstep_tags

AUDIO_EXT = {".wav", ".mp3", ".aac", ".m4a", ".flac", ".ogg", ".aif", ".aiff"}
ANALYSIS_SR = 16000
MAX_ANALYSIS_S = 30.0
INDEX_VERSION = 2
LONG_FILE_S = 40.0
MIXED_SOUND_WORDS = ("eating", "drinking", "grunt", "snort", "bleat", "bellow", "bray", "neigh", "call", "roar", "growl", "bark", "ambience", "chirp")
CADENCE_MIN_CONF = 0.35
EVENTS = ("VOCALIZATION", "FEEDING", "CONTACT", "OTHER")      # what the person may set for a species-folder file (the name decides otherwise)


@dataclass
class SfxFile:
    relpath: str
    duration_s: float
    sample_rate: int
    channels: int
    rms_dbfs: float
    peak_dbfs: float
    onset_s: float            # first time the envelope passes 50 % of its peak (where the sound "hits")
    peak_s: float
    kind: str                 # oneshot | bed | sequence
    classes: list[str] = field(default_factory=list)
    species: Optional[str] = None
    usable: bool = True
    why_unusable: str = ""
    size: int = 0
    mtime_ns: int = 0
    footstep: Optional[dict] = None   # asdict(FootstepTags) for footstep candidates, else None
    event: Optional[str] = None       # VOCALIZATION | FEEDING | CONTACT | OTHER (species folders), FOOTSTEPS, AMBIENCE: claimed by the name (rules.py)


def _ff(name: str) -> str:
    p = shutil.which(name)
    if not p:
        raise RuntimeError(f"{name} not found on PATH")
    return p


def probe(path: Path) -> tuple[float, int, int]:
    r = subprocess.run([_ff("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=60)
    d = json.loads(r.stdout or "{}")
    st = (d.get("streams") or [{}])[0]
    return float((d.get("format") or {}).get("duration") or 0.0), int(st.get("sample_rate") or 0), int(st.get("channels") or 0)


def decode(path: Path, seconds: float = MAX_ANALYSIS_S) -> np.ndarray:
    r = subprocess.run([_ff("ffmpeg"), "-v", "error", "-t", str(seconds), "-i", str(path), "-vn", "-ac", "1", "-ar", str(ANALYSIS_SR), "-f", "s16le", "-"],
                       capture_output=True, timeout=120)
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def envelope(x: np.ndarray) -> np.ndarray:
    hop = ANALYSIS_SR // 100
    n = len(x) // hop
    return np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1)) if n else np.array([abs(x[0])] if len(x) else [0.0])


def measure(x: np.ndarray) -> tuple[float, float, float, float]:
    """rms_dbfs (of the non-silent part), peak_dbfs, onset_s, peak_s"""
    if x.size == 0:
        return -120.0, -120.0, 0.0, 0.0
    peak = float(np.max(np.abs(x)))
    if peak < 1e-5:
        return -120.0, -120.0, 0.0, 0.0
    env = envelope(x)
    active = env > 0.1 * env.max()
    rms = float(np.sqrt(np.mean(env[active] ** 2))) if active.any() else float(env.max())
    onset = int(np.argmax(env >= 0.5 * env.max()))
    return float(20 * np.log10(max(rms, 1e-6))), float(20 * np.log10(peak)), onset / 100.0, int(np.argmax(env)) / 100.0


def cadence(x: np.ndarray) -> tuple[Optional[float], float]:
    """Steps (impacts) per second from the envelope's onset pattern, with a confidence (0..1). (None, conf) when it is not reliable:
    too short, too few impacts, or no clear periodicity. 0.67-6.7 Hz are searched."""
    env = envelope(x)
    if len(env) < 400 or env.max() < 1e-4:     # < 4 s
        return None, 0.0
    e = np.convolve(env, np.ones(3) / 3, mode="same")
    nov = np.maximum(0.0, np.diff(e))
    if nov.max() <= 0:
        return None, 0.0
    onsets = int(np.sum((nov[1:-1] > 0.3 * nov.max()) & (nov[1:-1] >= nov[:-2]) & (nov[1:-1] >= nov[2:])))
    nov = nov - nov.mean()
    n = len(nov)
    f = np.fft.rfft(nov, 2 * n)
    ac = np.fft.irfft(f * np.conj(f))[:n]
    if ac[0] <= 0:
        return None, 0.0
    ac = ac / ac[0]
    lo, hi = 15, min(150, n - 1)
    if hi <= lo:
        return None, 0.0
    lag = lo + int(np.argmax(ac[lo:hi]))
    conf = float(max(0.0, ac[lag]))
    hz = 100.0 / lag
    if onsets < 8 or conf < CADENCE_MIN_CONF:
        return None, round(conf, 2)
    return round(hz, 2), round(conf, 2)


def kind_of(duration: float, onset: float, peak: float) -> str:
    if duration < 2.5:
        return "oneshot"
    if duration >= 6.0:
        return "bed"
    return "sequence"


# ---------------------------------------------------------------------- labels + overrides
def load_overrides(path: Optional[Path]) -> tuple[dict, list[str]]:
    """{relpath: {foot?, surface?, action?, exclude?, note?}}  -> (valid overrides, warnings). A bad entry is reported and ignored, never guessed."""
    if not path or not Path(path).exists():
        return {}, []
    warnings: list[str] = []
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:
        return {}, [f"overrides file unreadable: {e}"]
    raw = raw.get("files", raw) if isinstance(raw, dict) else {}
    out: dict = {}
    for rel, o in raw.items():
        if not isinstance(o, dict):
            warnings.append(f"{rel}: entry is not an object")
            continue
        clean = {}
        for key, allowed in (("foot", FOOT), ("surface", SURFACE), ("action", ACTION)):
            if key in o:
                if o[key] in allowed:
                    clean[key] = o[key]
                else:
                    warnings.append(f"{rel}: {key}={o[key]!r} is not one of {allowed}")
        if "event" in o:
            if o["event"] in EVENTS:
                clean["event"] = o["event"]
            else:
                warnings.append(f"{rel}: event={o['event']!r} is not one of {EVENTS}")
        if "exclude" in o:
            clean["exclude"] = bool(o["exclude"])
        if "note" in o:
            clean["note"] = str(o["note"])[:200]
        unknown = set(o) - {"foot", "surface", "action", "event", "exclude", "note"}
        if unknown:
            warnings.append(f"{rel}: unknown keys {sorted(unknown)} ignored")
        if clean:
            out[rel.replace("\\", "/")] = clean
    return out, warnings


def apply_labels(f: SfxFile, overrides: dict) -> None:
    """(Re)computes classes, species and footstep labels from the name and the overrides. Cheap, so it is redone for cached files too."""
    f.classes, f.species = classify(f.relpath)
    old = f.footstep or {}
    tags = footstep_tags(f.relpath)
    o = lookup(overrides, f.relpath)                  # the person's labels are found whichever folder level the library was picked at
    if tags is None and o and any(k in o for k in ("foot", "surface", "action")):
        tags = FootstepTags(weak_candidate=False)
        tags.risks.append("candidate created by an override (the name did not say footsteps)")
        if "footsteps" not in f.classes:
            f.classes = [c for c in f.classes if c != "other"] + ["footsteps"]
    if tags is not None:
        tags.cadence_hz, tags.cadence_conf = old.get("cadence_hz"), float(old.get("cadence_conf") or 0.0)
        if f.duration_s > LONG_FILE_S:
            tags.risks.append(f"long file ({f.duration_s:.0f} s): may mix several sounds, only the first {MAX_ANALYSIS_S:.0f} s were measured")
        low = f.relpath.lower()
        mixed = [w for w in MIXED_SOUND_WORDS if w in low.rsplit("/", 1)[-1]]
        if mixed:
            tags.risks.append(f"name also lists other sounds {mixed}")
        if tags.cadence_hz is None and f.duration_s >= 4.0 and not tags.human_foley:
            tags.risks.append("no reliable step cadence in the audio (irregular, sparse or noisy)")
        if o:
            doubts = {"foot": ("foot type unknown", "name mixes hoof words", "human/foley"), "surface": ("surface unknown", "name mentions several surfaces", "surface outside"),
                      "action": ("action (walk/run) unknown", "name says both walk and run", "'trot'")}
            for key in ("foot", "surface", "action"):
                if key in o:
                    setattr(tags, key, o[key])
                    tags.evidence[key] = "override"
                    tags.risks = [r for r in tags.risks if not r.startswith(doubts[key])]
            if "exclude" in o:
                tags.excluded = o["exclude"]
            elif any(k in o for k in ("foot", "surface", "action")):
                tags.excluded, tags.human_foley = False, False   # a person looked at this file and labelled it
            tags.source = "override"
        f.footstep = asdict(tags)
    else:
        f.footstep = None
        if o and o.get("exclude"):
            f.usable, f.why_unusable = False, "excluded by override"
    f.event = (o or {}).get("event") or rules.event_of(f.relpath, f.classes, f.species)      # the person's override wins; else the name decides


def analyse_file(root: Path, path: Path, overrides: Optional[dict] = None) -> SfxFile:
    rel = path.relative_to(root).as_posix()
    st = path.stat()
    f = SfxFile(rel, 0.0, 0, 0, -120.0, -120.0, 0.0, 0.0, "oneshot", size=st.st_size, mtime_ns=st.st_mtime_ns)
    try:
        dur, sr, ch = probe(path)
        x = decode(path)
        rms, peak, onset, pk = measure(x)
        f.duration_s, f.sample_rate, f.channels = round(dur, 3), sr, ch
        f.rms_dbfs, f.peak_dbfs, f.onset_s, f.peak_s, f.kind = round(rms, 1), round(peak, 1), round(onset, 2), round(pk, 2), kind_of(dur, onset, pk)
        if dur < 0.2:
            f.usable, f.why_unusable = False, "shorter than 0.2 s"
        elif peak <= -60:
            f.usable, f.why_unusable = False, "silent"
        if footstep_tags(rel) is not None or lookup(overrides, rel):
            hz, conf = cadence(x)
            f.footstep = {"cadence_hz": hz, "cadence_conf": conf}
    except Exception as e:  # unreadable file must not stop the scan
        f.usable, f.why_unusable = False, f"unreadable: {e}"[:120]
    apply_labels(f, overrides or {})
    return f


class SfxLibrary:
    def __init__(self, root: Path, files: list[SfxFile], warnings: Optional[list[str]] = None):
        self.root = Path(root)
        self.files = files
        self.warnings = warnings or []
        self._by_rel = {f.relpath: f for f in files}

    # ------------------------------------------------------------------ build / cache
    @staticmethod
    def scan(root: Path, cache_path: Optional[Path] = None, progress=None, overrides_path: Optional[Path] = None) -> "SfxLibrary":
        root = Path(root)
        if overrides_path is None and cache_path:
            overrides_path = Path(cache_path).parent / "sfx_overrides.json"
        overrides, warnings = load_overrides(overrides_path)
        old: dict[str, SfxFile] = {}
        if cache_path and Path(cache_path).exists():
            try:
                data = json.loads(Path(cache_path).read_text(encoding="utf-8"))
                if data.get("version") == INDEX_VERSION and data.get("root") == str(root):
                    old = {f["relpath"]: SfxFile(**f) for f in data["files"]}
            except Exception:
                old = {}
        out: list[SfxFile] = []
        paths = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXT and not is_music(p.relative_to(root).as_posix()))      # music folders are not scanned
        for i, p in enumerate(paths):
            rel = p.relative_to(root).as_posix()
            st = p.stat()
            prev = old.get(rel)
            if prev and prev.size == st.st_size and prev.mtime_ns == st.st_mtime_ns:
                apply_labels(prev, overrides)   # names / vocabulary / overrides may have changed since the cache was written
                out.append(prev)
            else:
                out.append(analyse_file(root, p, overrides))
            if progress:
                progress(i + 1, len(paths))
        lib = SfxLibrary(root, out, warnings)
        if cache_path:
            Path(cache_path).write_text(json.dumps({"version": INDEX_VERSION, "root": str(root), "files": [asdict(f) for f in out]}, ensure_ascii=False), encoding="utf-8")
        return lib

    # ------------------------------------------------------------------ queries
    def get(self, rel: str) -> Optional[SfxFile]:
        return self._by_rel.get(rel)

    def find(self, cls: str, species: Optional[str] = None, kinds=None, min_duration: float = 0.0) -> list[SfxFile]:
        res = [f for f in self.files if f.usable and cls in f.classes and f.duration_s >= min_duration]
        if species:
            sp = [f for f in res if f.species == species]
            if sp:
                res = sp
        if kinds:
            ks = set(kinds)
            res = [f for f in res if f.kind in ks] or res
        return sorted(res, key=lambda f: f.relpath)

    def footsteps(self) -> list[SfxFile]:
        return [f for f in self.files if f.footstep and "foot" in f.footstep]

    def find_footsteps(self, foot: str, surface: str, action: str, allow_unknown_foot=False, allow_unknown_surface=False, allow_unknown_action=False,
                       min_duration: float = 1.5, min_rms_dbfs: float = -120.0) -> list[tuple[SfxFile, int]]:
        """Footstep files for a wanted (foot, surface, action), best first. A file whose label CONTRADICTS the request is never returned; a file whose label is
        UNKNOWN is returned only when the matching allow_unknown_* is on, and ranks below an exact match."""
        res = []
        for f in self.footsteps():
            t = f.footstep
            if not f.usable or t.get("excluded") or t.get("human_foley") or f.duration_s < min_duration or f.rms_dbfs < min_rms_dbfs:
                continue
            score = 0
            for want, have, allow, w in ((foot, t["foot"], allow_unknown_foot, 4), (surface, t["surface"], allow_unknown_surface, 3), (action, t["action"], allow_unknown_action, 2)):
                if want == "ANY":                       # any foot type is accepted (water / mud steps: the splash does not depend on the species)
                    score += 1
                elif have == want:
                    score += w + 1
                elif have == "UNKNOWN" and allow:
                    score += 1
                else:
                    score = -1
                    break
            if score < 0:
                continue
            if t.get("weak_candidate"):
                score -= 1
            res.append((f, score))
        return sorted(res, key=lambda r: (-r[1], r[0].relpath))

    def review_list(self) -> list[dict]:
        """Footstep candidates with the reasons a person should listen before trusting the name-based labels (most doubtful first)."""
        rows = []
        for f in self.footsteps():
            t = f.footstep
            rows.append({"relpath": f.relpath, "foot": t["foot"], "surface": t["surface"], "action": t["action"], "human_foley": t["human_foley"], "excluded": t["excluded"],
                         "duration_s": f.duration_s, "cadence_hz": t.get("cadence_hz"), "cadence_conf": t.get("cadence_conf"), "source": t["source"], "evidence": t["evidence"], "risks": t["risks"]})
        return sorted(rows, key=lambda r: (-len(r["risks"]), r["relpath"]))

    def summary(self) -> dict:
        classes: dict[str, int] = {}
        for f in self.files:
            for c in f.classes:
                classes[c] = classes.get(c, 0) + 1
        fs = self.footsteps()
        fields = {k: {} for k in ("foot", "surface", "action")}
        for f in fs:
            for k in fields:
                fields[k][f.footstep[k]] = fields[k].get(f.footstep[k], 0) + 1
        return {"files": len(self.files), "usable": sum(1 for f in self.files if f.usable), "unusable": [(f.relpath, f.why_unusable) for f in self.files if not f.usable],
                "classes": dict(sorted(classes.items(), key=lambda kv: -kv[1])), "footstep_candidates": len(fs), "footstep_fields": fields,
                "human_foley": sum(1 for f in fs if f.footstep["human_foley"]), "with_reliable_cadence": sum(1 for f in fs if f.footstep.get("cadence_hz")),
                "override_warnings": self.warnings}
