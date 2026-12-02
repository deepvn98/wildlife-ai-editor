"""Automatic SFX + Ambience plan for a locked timeline. Pure Python: it takes the timeline's footage clips, their local picture descriptions and the SFX library; it knows nothing about Premiere
and writes nothing. Quality target: about 80-90 percent usable, not exact. Everything that is NOT placed is logged with its reason (nothing is guessed to fill a hole).

Layers (one Premiere audio track each):
  AMB_BASE    wind / weather bed under the whole film          AMB_INSECT  insect bed (day: crickets)        AMB_BIRD  bird bed where birds fit
  AMB_WATER   water bed under stretches that show water          STEPS_SCENE  continuous footsteps over a movement scene in water (the approved "hybrid")
  STEPS_EVENT footsteps cue by cue everywhere else                ANIMALS  sparse animal sounds (buffalo calls, lion growls, cubs)
The shared rules (levels, PAW stand-in files, wading in water, evidence tiers, ambience groups and the user's overrides) live in levels.py, policy.py and ambience.py.
"""
import hashlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from .ambience import AmbienceConfig, AmbienceIndex, Scene, plan_ambience
from .animals import plan_animals, stable_hash
from .mix import guard as mix_guard
from .narration import Narration
from .library import SfxLibrary
from .policy import Event, PolicyConfig, plan_events
from .scenes import PARAMS as SCENE_PARAMS, RUN_THRESHOLD, build_scenes

ROLES = ["AMB_BASE", "AMB_INSECT", "AMB_BIRD", "AMB_WATER", "ANIMALS", "ANIMALS_2", "ANIMALS_3", "STEPS_SCENE", "STEPS_EVENT"]
LAYER_ROLE = {"BASE": "AMB_BASE", "INSECT": "AMB_INSECT", "BIRD": "AMB_BIRD", "WATER": "AMB_WATER"}
DRY_SURFACES = {"dry grass", "bare soil", "sand", "dead leaves"}


@dataclass
class TLClip:
    """One footage clip on the timeline (picture only; times in seconds)."""
    key: str
    name: str
    start: float
    end: float
    in_s: float
    out_s: float
    speed: float = 1.0
    reversed: bool = False
    disabled: bool = False
    media: str = ""          # the source file (what the analysis worker opens)


@dataclass
class PlannerConfig:
    run_threshold: float = RUN_THRESHOLD
    scene_params: dict = field(default_factory=lambda: dict(SCENE_PARAMS))
    water_min_surface_p: float = 0.5            # a stretch shows water for the water bed: surface group WATER with this confidence and animals in the picture
    water_min_stretch_s: float = 3.0
    default_time_of_day: Optional[str] = "DAY"  # no day/night detector yet: documentary default; None skips the day / night layers
    default_habitat: Optional[str] = "GRASSLAND"
    min_cue_s: float = 1.0
    scene_inference: bool = True                # fill a weak species / surface of a clip from the movement scene it belongs to (logged in the cue)
    inference_min_p: float = 0.6                # the scene's evidence must itself reach the policy's confidence
    neighbour_min_p: float = 0.8                # a neighbouring clip only vouches for a species when it is this sure


_h = stable_hash


def descriptions(clips: list[TLClip], analyses: dict[str, Optional[dict]]) -> list[dict]:
    out = []
    for c in sorted(clips, key=lambda c: c.start):
        a = analyses.get(c.key)
        base = {"t0": c.start, "t1": c.end, "clip": c.name, "key": c.key, "speed": float(c.speed or 1.0), "reversed": bool(c.reversed), "ok": bool(a) and not c.disabled}
        if not a:
            out.append({**base, "animals": False, "contra": 0.0, "event_s": 0.0, "gallop_s": 0.0, "clear_s": 0.0, "items": [], "species": None, "species_p": 0.0, "group": None, "surface": None,
                        "surface_p": 0.0, "nbox": 0.0, "p_run": 0.0, "cub_score": None, "water_score": None, "foot": None})
        else:
            out.append({**a, **base})
    return out


def scene_inference(desc: list[dict], scenes: list[list[int]], cfg: "PlannerConfig") -> dict[int, dict]:
    """Per clip index: {'species', 'species_p', 'surface', 'surface_p', 'how'} filled from the scene the clip belongs to, ONLY where the clip's own label is too weak for the policy.
    Species: a vote of the scene's confident clips; when no clip of the scene is confident, the clips right before and after the scene (contiguous, at most one each side) decide, but only when both
    agree (or the only one present is sure). Surface: the label with the most weight in the scene, accepted only when its mean confidence reaches inference_min_p. Nothing else is inferred."""
    out: dict[int, dict] = {}
    pol = PolicyConfig()
    for s in scenes:
        sp_votes: dict[str, list[float]] = {}
        su_votes: dict[str, list[float]] = {}
        for i in s:
            d = desc[i]
            if d["species"] and d["species_p"] >= pol.min_species_p:
                sp_votes.setdefault(d["species"], []).append(d["species_p"])
            if d["surface"] and d["surface_p"] >= pol.min_surface_p:          # only clips that are sure of their own surface vote: many weak labels must not outvote one sure one
                su_votes.setdefault(d["surface"], []).append(d["surface_p"])
        species, sp_p, how_sp = None, 0.0, ""
        if sp_votes:
            species, ps = max(sp_votes.items(), key=lambda kv: sum(kv[1]))
            sp_p, how_sp = sum(ps) / len(ps), "scene vote"
        else:
            near = []
            for j in (s[0] - 1, s[-1] + 1):
                if 0 <= j < len(desc):
                    d = desc[j]
                    contiguous = (abs(d["t1"] - desc[s[0]]["t0"]) <= cfg.scene_params["gap_s"]) if j < s[0] else (abs(d["t0"] - desc[s[-1]]["t1"]) <= cfg.scene_params["gap_s"])
                    if contiguous and d["species"] and d["species_p"] >= cfg.neighbour_min_p:
                        near.append(d)
            if near and len({d["species"] for d in near}) == 1:
                species, sp_p, how_sp = near[0]["species"], sum(d["species_p"] for d in near) / len(near), "neighbouring clips"
        surface, su_p = None, 0.0
        if su_votes:
            surface, ps = max(su_votes.items(), key=lambda kv: sum(kv[1]))
            su_p = sum(ps) / len(ps)
        for i in s:
            d = desc[i]
            rec: dict = {}
            if species and (not d["species"] or d["species_p"] < pol.min_species_p) and sp_p >= cfg.inference_min_p:
                rec.update({"species": species, "species_p": sp_p, "how_species": how_sp})
            if surface and (d["surface_p"] < pol.min_surface_p or not d["surface"]) and su_p >= cfg.inference_min_p:
                rec.update({"surface": surface, "surface_p": su_p})
            if rec:
                out[i] = rec
    return out


def _tl(c: dict, t: float) -> float:
    """analysis time (seconds from the clip's source In) -> timeline seconds"""
    return c["t0"] + t / max(c["speed"], 1e-6)


def _trim_overlaps(cues: list[dict], min_len: float) -> list[dict]:
    cues = sorted(cues, key=lambda c: c["start"])
    for a, b in zip(cues, cues[1:]):
        if a["start"] + a["duration"] > b["start"]:
            a["duration"] = round(max(0.0, b["start"] - a["start"] - 0.04), 3)
    return [c for c in cues if c["duration"] >= min_len]


def plan_sfx(clips: list[TLClip], analyses: dict[str, Optional[dict]], lib: SfxLibrary, amb: AmbienceIndex, cfg: Optional[PlannerConfig] = None, seed: str = "", narration: Optional[Narration] = None, voice: Optional[dict] = None) -> dict:
    cfg = cfg or PlannerConfig()
    desc = descriptions(clips, analyses)
    tracks: dict[str, list[dict]] = {r: [] for r in ROLES}
    skipped: list[dict] = []
    notes: list[str] = []
    if not desc:
        return {"tracks": tracks, "skipped": skipped, "gaps": [], "stats": {"clips": 0}, "notes": ["no footage clips"], "scenes": []}
    scenes = build_scenes(desc, cfg.scene_params)
    pol = PolicyConfig()

    # ------------------------------------------------------------------ continuous footsteps over water scenes
    water_clip: set[int] = set()
    scene_rows = []
    for n, s in enumerate(scenes):
        t0, t1 = desc[s[0]]["t0"], desc[s[-1]]["t1"]
        groups = Counter(desc[i]["group"] for i in s if desc[i]["group"])
        top = groups.most_common(1)[0][0] if groups else None
        row = {"scene": n + 1, "t0": t0, "t1": t1, "clips": len(s), "surface_group": top}
        if top != "WATER":
            scene_rows.append(row)
            continue
        water_clip.update(s)
        mot = [i for i in s if desc[i]["event_s"] >= cfg.scene_params["motion_s"]] or s
        p_run = sum(desc[i]["p_run"] for i in mot) / len(mot)
        species = Counter(desc[i]["species"] for i in s if desc[i]["species"]).most_common(1)
        species = species[0][0] if species else None
        herd = any(desc[i]["nbox"] >= 3 for i in s)
        ev = Event("gallop" if p_run >= cfg.run_threshold else "footsteps", t0, t1, "CLEAR", "shallow water", 0.9, species, 0.9, herd)
        plan = plan_events([ev], lib, pol, seed=f"{seed}:scene{n}")
        row.update({"species": species, "p_run": round(p_run, 2), "type": ev.type})
        for sk in plan.skipped:
            skipped.append({"role": "STEPS_SCENE", "start": t0, "end": t1, "why": sk["why"]})
        for k, cu in enumerate(plan.cues):
            tracks["STEPS_SCENE"].append({"cue_id": f"SC{n + 1:02d}-{k + 1:02d}", "sfx": cu.sfx, "start": round(cu.start, 3), "duration": round(cu.end - cu.start, 3), "src_offset": cu.src_offset,
                                          "gain_db": cu.gain_db, "note": f"scene {n + 1}: {ev.type} {species} in water over {len(s)} clips; {cu.sfx_class}", "role": "STEPS_SCENE", "tier": cu.tier})
        scene_rows.append(row)

    # ------------------------------------------------------------------ cue-by-cue footsteps everywhere else
    inferred = scene_inference(desc, scenes, cfg) if cfg.scene_inference else {}
    n_inferred = 0
    for i, d in enumerate(desc):
        if i in water_clip or not d["ok"] or d["reversed"]:
            continue
        inf = inferred.get(i, {})
        evs = []
        for it in d["items"]:
            if it["type"] not in ("footsteps", "gallop"):
                continue
            a, b = _tl(d, it["window"][0]), min(_tl(d, it["window"][1]), d["t1"])
            if b - a < cfg.min_cue_s:
                continue
            sp, sp_p = inf.get("species", d["species"]), float(inf.get("species_p", d["species_p"]))
            su, su_p = it.get("surface"), float(it.get("surface_p", 0.0))
            if "surface" in inf and su_p < PolicyConfig().min_surface_p:
                su, su_p = inf["surface"], float(inf["surface_p"])
            evs.append(Event(it["type"], a, b, it["tier"], su, su_p, sp, sp_p, d["nbox"] >= 3))
        if not evs:
            continue
        plan = plan_events(evs, lib, pol, seed=f"{seed}:{d['key']}")
        for sk in plan.skipped:
            skipped.append({"role": "STEPS_EVENT", "start": sk["start"], "end": sk["end"], "why": sk["why"], "clip": d["clip"]})
        for k, cu in enumerate(plan.cues):
            why = f"; {'species' if 'species' in inf else ''}{' and ' if 'species' in inf and 'surface' in inf else ''}{'surface' if 'surface' in inf else ''} taken from the scene ({inf.get('how_species', 'scene vote')})" if inf else ""
            n_inferred += 1 if inf else 0
            tracks["STEPS_EVENT"].append({"cue_id": f"{d['key']}-{k + 1:02d}", "sfx": cu.sfx, "start": round(cu.start, 3), "duration": round(cu.end - cu.start, 3), "src_offset": cu.src_offset,
                                          "gain_db": cu.gain_db, "note": f"{cu.reason}{why}; {cu.sfx_class}", "role": "STEPS_EVENT", "tier": cu.tier})

    # ------------------------------------------------------------------ animal sounds: one generic mechanism (species + event + context -> file), rules in data/animal_rules.json
    usable = {f.relpath: f for f in lib.files if f.usable}
    animals, animal_notes, areport = plan_animals(desc, usable, seed, narration)
    notes.extend(animal_notes)
    beds = [c for c in animals if c.get("bed")]
    for c in animals:
        if beds and c["role"] == "ANIMALS" and not c.get("bed") and any(b["start"] < c["start"] + c["duration"] and c["start"] < b["start"] + b["duration"] for b in beds):
            c["role"], c["note"] = "ANIMALS_2", c["note"] + "; on ANIMALS_2 because a crowd bed plays on ANIMALS here"     # a call that falls on a bed plays over it instead of cutting it short
        tracks[c["role"]].append(c)                                    # ANIMALS, and the crowd layers ANIMALS_2 / ANIMALS_3
    for dr in areport["dropped"]:
        skipped.append({"role": "ANIMALS", "start": dr["start"], "end": dr["end"], "why": f"{dr['rule']}: {dr['why']}", "clip": dr["clip"]})
    # what the narration changed: the same plan without it (the behaviour before the narration existed) against this one
    before, _, _ = plan_animals(desc, usable, seed, None, legacy=True)
    narration_doc = {"used": bool(narration and narration.usable()), **(narration.report() if narration else {"parts": {}, "covered_seconds": 0.0, "events": 0}),
                     "dropped": areport["dropped"], "candidates": areport["candidates"]}

    # ------------------------------------------------------------------ ambience
    ambience_scenes = []
    # season and habitat describe the FILM, not each clip (per-clip votes would change the wind bed at every cut): dry when most analysed footage time shows dry ground
    seen = sum(d["t1"] - d["t0"] for d in desc if d["ok"] and d["surface"])
    dry_t = sum(d["t1"] - d["t0"] for d in desc if d["ok"] and d["surface"] in DRY_SURFACES)
    film_season = "DRY" if seen > 0 and dry_t / seen >= 0.5 else None
    for d in desc:
        water = "RIVER" if (d["group"] == "WATER" and d["surface_p"] >= cfg.water_min_surface_p and d["animals"]) else None
        ambience_scenes.append(Scene(d["t0"], d["t1"], cfg.default_time_of_day, cfg.default_habitat, film_season, water))
    cuts = sorted({round(d["t0"], 3) for d in desc} | {round(d["t1"], 3) for d in desc})
    amb_plan = plan_ambience(ambience_scenes, amb, cuts=cuts, cfg=AmbienceConfig(min_stretch_s=cfg.water_min_stretch_s), seed=seed or "film")
    for layer, cues in amb_plan["layers"].items():
        for c in cues:
            tracks[LAYER_ROLE[layer]].append({**{k: v for k, v in c.items() if k not in ("layer", "group")}, "role": LAYER_ROLE[layer], "tier": "AMBIENCE"})
    for sk in amb_plan["skipped"]:
        skipped.append({"role": LAYER_ROLE.get(sk["layer"], sk["layer"]), "start": sk["start"], "end": sk["end"], "why": sk["why"]})

    for role in ("STEPS_SCENE", "STEPS_EVENT", "ANIMALS", "ANIMALS_2", "ANIMALS_3"):
        tracks[role] = _trim_overlaps(tracks[role], 0.5 if role.startswith("ANIMALS") else cfg.min_cue_s)
    for role in ROLES:
        tracks[role].sort(key=lambda c: c["start"])
    mix_report = mix_guard(tracks, usable, voice)                       # the layers that play together stay inside the loudness limits (lowers or drops the extra layers only)
    # what the narration changed, measured on the cues that really end up on the track (after the overlap trimming, for both)
    now_ids, before_ids = {c["cue_id"] for r in ("ANIMALS", "ANIMALS_2", "ANIMALS_3") for c in tracks[r]}, {c["cue_id"] for c in _trim_overlaps([dict(c) for c in before], 0.5)}
    narration_doc["effects"] = {"kept": len(now_ids & before_ids), "added": sorted(now_ids - before_ids), "removed": sorted(before_ids - now_ids)}
    stats = {"clips": len(desc), "clips_analysed": sum(1 for d in desc if d["ok"]), "scenes": len(scenes), "water_scenes": sum(1 for r in scene_rows if r.get("surface_group") == "WATER"),
             "steps_from_scene_inference": n_inferred, "cues": {r: len(tracks[r]) for r in ROLES}, "seconds": {r: round(sum(c["duration"] for c in tracks[r]), 1) for r in ROLES}}
    return {"tracks": tracks, "skipped": skipped, "gaps": amb_plan["gaps"], "stats": stats, "notes": notes, "scenes": scene_rows, "narration": narration_doc, "mix": mix_report}
