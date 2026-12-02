"""Automatic SFX policy: picture events -> cue plan, with NO per-cue human review.

Because nobody reviews each cue, the policy is built to stay silent when unsure:
  * a cue is placed only when the picture evidence (tier), the surface and the library all agree; otherwise the event is SKIPPED and the reason is logged;
  * never place a sound the picture cannot support (no roars, no impacts, no drinking sounds without a matching library class);
  * weaker evidence is placed quieter and with longer fades (a bed under the picture), never as a sharp hit;
  * every decision (placed or skipped) is recorded so the whole plan can be audited, undone, or re-run with another seed.
Pure Python + the library index; it knows nothing about Premiere."""
import hashlib
from dataclasses import asdict, dataclass, field
from typing import Optional

from .levels import action_level
from .library import SfxFile, SfxLibrary
from .paths import any_match
from .vision import defs as _D


@dataclass
class Event:
    """One analysed picture event (output of the local vision analyser)."""
    type: str                      # footsteps | gallop | drinking | scene_cut
    start: float                   # seconds, in the analysed footage
    end: float
    tier: str                      # CLEAR | REVIEW  (REVIEW = weaker evidence; INSUFFICIENT events are never passed in)
    surface: Optional[str] = None
    surface_p: float = 0.0
    species: Optional[str] = None
    species_p: float = 0.0
    herd: bool = False             # several animals moving together


@dataclass
class PolicyConfig:
    min_surface_p: float = 0.6
    min_species_p: float = 0.5
    place_weak_evidence: bool = True      # REVIEW-tier events are placed (quietly) instead of dropped
    allow_unknown_foot: bool = False      # use files whose foot type is UNKNOWN (ranked below exact matches)
    allow_unknown_surface: bool = False
    allow_unknown_action: bool = False
    allow_vocal_ambience: bool = False    # animal calls as background are not visible events: off unless the user turns it on
    target_rms_dbfs: float = -32.0        # level of a bed after normalisation (relative to full scale)
    weak_offset_db: float = -6.0
    clear_offset_db: float = 0.0
    max_gain_db: float = 6.0              # never boost a quiet file by more than this (it would mostly lift its noise floor)
    min_file_rms_dbfs: float = -42.0      # files quieter than this are not used as beds
    min_gain_db: float = -24.0
    # The library has no PAW (cat / dog foot) footstep files. User rule (2026-11-20): for a PAW species use ONLY these unknown-foot run-on-grass files; never a hoof file.
    paw_substitute_files: tuple = ("Running/Animal run grass_1.wav", "Running/Animal run grass_2.mp3", "Running/Animal run grass_3.mp3")
    water_steps_any_species: bool = True  # wading steps (water / mud) may use any water-step file for any legged mammal in WADING_SPECIES, foot type and action unknown included
    # the person's preferred file for wading steps (water / mud): used whenever it fits the request, before any other water file (the approved test used it)
    preferred_water_files: tuple = ("Running/Footsteps water.wav",)
    use_default_levels: bool = True       # True: fixed per-category volume from levels.py; False: the older normalise-to-target_rms behaviour
    min_cue_s: float = 1.0
    max_piece_s: float = 12.0             # longer windows are built from several pieces of different files
    fade_s_clear: float = 0.25
    fade_s_weak: float = 0.5
    min_gap_s: float = 0.2


@dataclass
class Cue:
    sfx: str                       # relpath in the library
    sfx_class: str
    start: float                   # footage seconds (timeline mapping is a later stage)
    end: float
    src_offset: float              # where in the file to start
    gain_db: float
    fade_in: float
    fade_out: float
    tier: str
    reason: str


@dataclass
class Plan:
    cues: list[Cue] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"cues": [asdict(c) for c in self.cues], "skipped": self.skipped}


# the picture analyser's surface names -> the library's surface labels
SURFACE_MAP = {"dry grass": "GRASS", "green grass": "GRASS", "dead leaves": "GRASS", "shallow water": "WATER_MUD", "wet mud": "WATER_MUD", "bare soil": "SAND_DIRT", "sand": "SAND_DIRT"}
# species -> foot type (a species not listed has no footstep sound in the schema: bird, elephant, hippo ...)
HOOF_SPECIES = set(_D.HOOF)      # ONE table for the foot type of a species: the picture analysis (vision/defs.py) and this policy read the same sets
PAW_SPECIES = set(_D.PAW)
# species whose legs really wade: the water / mud step files may be used for them whatever their foot type (user rule 2026-11-20).
# NOT here on purpose: birds, fish, snakes and other legless animals, and sprawling / slithering movers (crocodile, lizard, frog, turtle) whose movement does not sound like a mammal's steps.
WADING_SPECIES = {"lion", "leopard", "cheetah", "hyena", "wild_dog", "dog", "fox", "bear", "buffalo", "wildebeest", "zebra", "antelope", "horse", "goat", "pig", "elephant",
                  "hippo", "rhino", "giraffe", "domestic cow", "warthog", "baboon", "monkey", "deer"}
GAIT_ACTION = {"footsteps": "WALK", "gallop": "RUN"}


def footstep_request(ev: Event, cfg: PolicyConfig) -> tuple[Optional[tuple[str, str, str]], str]:
    """(foot, surface, action) the picture asks for, or (None, why the event cannot be turned into a request)."""
    if ev.type not in GAIT_ACTION:
        return None, f"event type '{ev.type}' never produces a cue"
    if not ev.species or ev.species_p < cfg.min_species_p:
        return None, f"species not certain enough ({ev.species} p={ev.species_p:.2f} < {cfg.min_species_p})"
    foot = "HOOF" if ev.species in HOOF_SPECIES else ("PAW" if ev.species in PAW_SPECIES else None)
    if not ev.surface or ev.surface_p < cfg.min_surface_p:
        return None, f"surface not certain enough ({ev.surface} p={ev.surface_p:.2f} < {cfg.min_surface_p})"
    surface = SURFACE_MAP.get(ev.surface)
    if surface is None:
        return None, f"no footstep surface for '{ev.surface}'"
    if surface == "WATER_MUD" and cfg.water_steps_any_species and ev.species in WADING_SPECIES:
        foot = "ANY"                   # user rule (2026-11-20): wading in water / mud sounds the same for every legged mammal in WADING_SPECIES
    if foot is None:
        return None, f"no foot type known for species '{ev.species}'"
    return (foot, surface, GAIT_ACTION[ev.type]), ""


def _pick(files: list[SfxFile], seed: str, k: int) -> SfxFile:
    h = int(hashlib.sha256(f"{seed}:{k}".encode()).hexdigest(), 16)
    return files[h % len(files)]


def plan_events(events: list[Event], lib: SfxLibrary, cfg: Optional[PolicyConfig] = None, seed: str = "") -> Plan:
    cfg = cfg or PolicyConfig()
    plan = Plan()
    last_end = -1e9
    for n, ev in enumerate(sorted(events, key=lambda e: (e.start, e.end))):
        def skip(why: str):
            plan.skipped.append({"type": ev.type, "start": ev.start, "end": ev.end, "tier": ev.tier, "why": why})

        if ev.type in ("scene_cut", "drinking"):
            skip("scene cuts and drinking do not get automatic sounds (no matching sound / sound not visible)")
            continue
        if ev.tier not in ("CLEAR", "REVIEW"):
            skip(f"evidence tier {ev.tier} is not enough")
            continue
        if ev.tier == "REVIEW" and not cfg.place_weak_evidence:
            skip("weak evidence and place_weak_evidence is off")
            continue
        if ev.end - ev.start < cfg.min_cue_s:
            skip(f"shorter than {cfg.min_cue_s} s")
            continue
        req, why = footstep_request(ev, cfg)
        if not req:
            skip(why)
            continue
        wading = req[1] == "WATER_MUD" and cfg.water_steps_any_species and req[0] == "ANY"
        ranked = lib.find_footsteps(*req, allow_unknown_foot=cfg.allow_unknown_foot or wading, allow_unknown_surface=cfg.allow_unknown_surface,
                                    allow_unknown_action=cfg.allow_unknown_action or wading, min_duration=1.5, min_rms_dbfs=cfg.min_file_rms_dbfs)
        substitute = False
        if not ranked and req[0] == "PAW" and req[1] == "GRASS" and cfg.paw_substitute_files:
            subs = [f for f in lib.files if f.usable and any_match(f.relpath, cfg.paw_substitute_files)]
            if subs:
                ranked, substitute = [(f, 0) for f in sorted(subs, key=lambda f: f.relpath)], True
        if not ranked:
            skip(f"no usable file for {'/'.join(req)} in the library")
            continue
        best = ranked[0][1]
        files = [f for f, sc in ranked if sc == best]
        if req[1] == "WATER_MUD" and cfg.preferred_water_files:
            pref = [f for f, sc in ranked if any_match(f.relpath, cfg.preferred_water_files)]
            if pref:
                files = pref
        chosen_cls = "/".join(req) + ("  [substitute: unknown-foot run-on-grass file, no PAW file in library]" if substitute else "")
        weak = ev.tier == "REVIEW"
        off = cfg.weak_offset_db if weak else cfg.clear_offset_db
        fade = cfg.fade_s_weak if weak else cfg.fade_s_clear
        t = max(ev.start, last_end + cfg.min_gap_s)
        end = ev.end
        if end - t < cfg.min_cue_s:
            skip("overlaps the previous cue and too short after trimming")
            continue
        k = 0
        while t < end - 1e-6:
            piece_end = min(end, t + cfg.max_piece_s)
            f = _pick(files, f"{seed}:{n}", k)
            piece_len = piece_end - t
            span = max(0.0, f.duration_s - piece_len)
            h = int(hashlib.sha256(f"{seed}:{n}:{k}:off".encode()).hexdigest(), 16)
            src = (h % int(span * 10 + 1)) / 10.0 if span > 0 else 0.0
            if f.duration_s < piece_len:
                piece_end = t + f.duration_s
                piece_len = f.duration_s
            # fixed default level by category (user rule 2026-11-20): action SFX sit at -10..-15 dB, whatever the file's own loudness
            gain = action_level(req[2], ev.tier, ev.herd) if cfg.use_default_levels else max(cfg.min_gain_db, min(cfg.max_gain_db, cfg.target_rms_dbfs - f.rms_dbfs + off))
            plan.cues.append(Cue(f.relpath, chosen_cls, round(t, 3), round(piece_end, 3), round(src, 2), round(gain, 1), fade, fade, ev.tier,
                                 f"{ev.type} {ev.species} on {ev.surface} (p={ev.surface_p:.2f}), tier {ev.tier}" + (" [bed, reduced level]" if weak else "")))
            t = piece_end
            k += 1
        last_end = t
    return plan
