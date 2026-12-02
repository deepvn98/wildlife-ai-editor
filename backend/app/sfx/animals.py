"""Animal sounds (the ANIMALS layer) from ONE generic mechanism: species + event + context -> library file, driven by the rules in data/animal_rules.json (see rules.py), with the narration as CONTEXT.

For each analysed clip the rules are tried in this order, each rule only for the species it names:
  HERD         many animals in the picture (nbox): several calls through the clip, a different file each time, so it reads as a crowd
  PRESENCE     the species is clearly in the picture: one call, spaced from the last call of that species
  OPEN_MOUTH   the analysis saw an open-mouth growl: a growl file at that moment
  YOUNG        young animals: sounds through the clip, only with narration support (no young-animal detector is verified yet)
The files come from the library index (species folder + event of the file from its name), so a new species or file needs no code change.

The narration (see narration.py) is never the truth. Per clip, event and species it says AFFIRMED / NEGATED / ABSENT (it covers the clip but does not mention it) / UNKNOWN (no verified narration: Vision-only):
  AFFIRMED  the picture's thresholds are relaxed (and a crowd gets denser) but the picture must still show the species; the narration alone never places a sound
  NEGATED   a sound that only rests on the species being present (PRESENCE / HERD) is dropped; a sound with direct visual evidence (an open mouth) is kept and says so
  ABSENT / UNKNOWN  the picture decides, exactly as without narration. The one exception is YOUNG, which needs narration until a detector is verified.
FEEDING and CONTACT have no visual evidence yet: when the narration affirms them and the species is in the picture they are written down as CANDIDATES (with suggested files), never placed.
`legacy=True` reproduces the behaviour before the narration existed (used to measure what the narration changed). Nothing is listened to: every file is chosen by its name; cues carry the REVIEW tier."""
import hashlib
from typing import Any, Optional

from . import rules as R
from .levels import animal_level, bed_level, layer_level
from .narration import Evidence, Narration
from .paths import matches


def stable_hash(key: str) -> int:
    return int(hashlib.sha256(key.encode()).hexdigest(), 16)


def _p(rule: dict, sp: Optional[str], key: str, default: Any = None) -> Any:
    """A rule's parameter, with the species' own value when the rule gives one for it (`by_species`)."""
    own = (rule.get("by_species") or {}).get(sp or "", {})
    return own[key] if key in own else rule.get(key, default)


def _applies(rule: dict, sp: Optional[str]) -> bool:
    s = rule.get("species", "*")
    return (sp not in (rule.get("skip_species") or [])) if s == "*" and sp is not None else (s == "*" or sp in s)


def _level(rule: dict, rel: str) -> float:
    loud = rule.get("loud", "auto")
    return animal_level(R.is_loud(rel) if loud == "auto" else bool(loud), "CLEAR")


def _tl(d: dict, t: float) -> float:
    return d["t0"] + t / max(d["speed"], 1e-6)


def _state(narr: Optional[Narration], d: dict, rule: dict, sp: Optional[str]) -> Evidence:
    """What the narration says for this rule at this clip."""
    if narr is None:
        return Evidence("UNKNOWN")
    cfg = rule.get("narration") or {}
    base = cfg.get("event", "VOCALIZATION")
    aff = tuple(cfg.get("affirm_events") or [base])
    neg = tuple(cfg.get("negate_events") or [base])
    a = narr.evidence(d["t0"], d["t1"], aff, sp)
    if a.state == "AFFIRMED":
        return a
    n = narr.evidence(d["t0"], d["t1"], neg, sp)
    if n.state == "NEGATED":
        return n
    return Evidence("ABSENT" if a.state in ("ABSENT", "NEGATED") else a.state)


def _eff(rule: dict, sp: Optional[str], key: str, st: Evidence) -> Any:
    """A parameter after the narration: AFFIRMED may relax thresholds and thicken a crowd (the rule's `narration.affirmed`)."""
    base = _p(rule, sp, key)
    if st.state != "AFFIRMED":
        return base
    over = (rule.get("narration") or {}).get("affirmed", {})
    if key == "min_p" and "min_p_delta" in over:
        return base + over["min_p_delta"]
    return over.get(key, base)


def _tag(st: Evidence) -> dict:
    return {"narration": {"state": st.state, "beat": st.beat_id, "confidence": st.confidence, "quote": st.quote}} if st.state in ("AFFIRMED", "NEGATED") else {}


LAYER_ROLES = ("ANIMALS", "ANIMALS_2", "ANIMALS_3")


def layer_count(rule: dict, d: dict, st: Evidence) -> int:
    """How many tracks a crowd uses at this clip: 1 = the old single track. 2 when the picture shows a herd (3+ animals, 2+ when the narration affirms it); 3 only when the narration affirms
    the herd or the calls AND the picture counts 4+ animals. Never more than `max_layers`."""
    lay = rule.get("layering") or {}
    if not lay.get("enabled"):
        return 1
    affirmed = st.state == "AFFIRMED"
    two = (rule.get("narration") or {}).get("affirmed", {}).get("layer2_min_nbox", lay.get("layer2_min_nbox", 3.0)) if affirmed else lay.get("layer2_min_nbox", 3.0)
    n = 1
    if d["nbox"] >= two:
        n = 2
    if n == 2 and d["nbox"] >= lay.get("layer3_min_nbox", 4.0) and (affirmed or not lay.get("layer3_needs_narration", True)):
        n = 3
    return min(n, int(lay.get("max_layers", 3)))


def _call_dur(lay: dict, f, avail: float, h: int) -> float:
    """How long a crowd call plays: a short recording plays whole; a long one plays a stretch of `call_s` seconds (the human edit's 4-5 s is the reference, not a rule), never past `avail`
    (the end of the scene, not only of the clip)."""
    lo, hi = lay.get("call_s", [2.5, 5.0])
    want = f.duration_s if f.duration_s <= hi else lo + ((h % 100) / 100.0) * (hi - lo)
    return min(want, avail)


def crowd_cues(rule: dict, sp: str, d: dict, st: Evidence, roles: tuple, fl: list[str], files: dict, seed: str, last_call: dict, last_file: dict, n_calls: dict,
               limit_t: Optional[float] = None, stagger: Optional[list] = None) -> list[dict]:
    """A crowd: every `group_gap_s` a group of DIFFERENT calls starts, one per track in `roles`, each a little after the one before, so they overlap instead of cutting each other.
    `roles` is (ANIMALS, ANIMALS_2, ANIMALS_3), or (ANIMALS_2, ANIMALS_3) when a crowd bed already plays on ANIMALS (then these are the prominent calls on top of the bed).
    The first group starts close to the start of the clip (a cut), like the human edit. A species with fewer calls than layers, or a long single recording, stacks the SAME file at different
    points of the recording and at different moments (never the same stretch twice, never in step). `limit_t`: the cue may run on to the end of the scene this clip belongs to."""
    lay = rule["layering"]
    span = d["t1"] - d["t0"]
    end_t = max(d["t1"], limit_t or d["t1"])
    stagger = stagger or lay["stagger_s"]
    gap = (rule.get("narration") or {}).get("affirmed", {}).get("group_gap_s", lay["group_gap_s"]) if st.state == "AFFIRMED" else lay["group_gap_s"]
    first = lay["first_dt_s"]
    out: list[dict] = []
    n_groups = min(int(lay["max_groups_per_clip"]), max(1, int((span - first) // gap)))
    for g in range(n_groups):
        gstart = d["t0"] + first + g * gap + (stable_hash(f"{seed}:{d['key']}:{g}:j") % 4) / 10.0
        if gstart - last_call.get(sp, -1e9) < lay["min_spacing_s"] or gstart >= d["t1"] - 0.8:
            continue
        base = stable_hash(f"{seed}:{sp}:{d['key']}:{g}") + n_calls.get(sp, 0) * 3
        rels: list[str] = []
        for i in range(len(roles)):
            idx = (base + i) % len(fl)
            for _ in range(len(fl)):                                   # a different call for every layer while the species has enough of them
                if fl[idx] not in rels or len(fl) <= len(rels):
                    break
                idx = (idx + 1) % len(fl)
            rels.append(fl[idx])
        placed = 0
        for i, rel in enumerate(rels):
            lo, hi = stagger[min(i, len(stagger) - 1)]
            start = gstart + lo + ((stable_hash(f"{seed}:{d['key']}:{g}:{i}:s") % 100) / 100.0) * (hi - lo)
            if start >= d["t1"] - 0.8:
                continue
            f = files[rel]
            h = stable_hash(f"{seed}:{d['key']}:{g}:{i}:d")
            dur = _call_dur(lay, f, end_t - start, h)
            if dur < rule.get("min_dur_s", 0.8):
                continue
            room = f.duration_s - dur
            off = round((stable_hash(f"{seed}:{d['key']}:{g}:{i}:o") % int(room * 10 + 1)) / 10.0, 1) if room > 0.5 else 0.0   # a long recording: a stretch from inside it, not always its start
            again = rels[:i].count(rel)
            if again:                                                  # the same recording stacked: another stretch of it, never the same one
                if room < 2.0:
                    continue
                off = round((off + room * (0.35 + 0.3 * again)) % room, 1)
            role = roles[i]
            suffix = "" if (i == 0 and role == "ANIMALS") else f"L{LAYER_ROLES.index(role) + 1}"
            out.append({"cue_id": f"{rule['cue_prefix'].format(sp=sp)}-{d['key']}-{g + 1}{suffix}", "sfx": rel, "start": round(start, 3), "duration": round(dur, 3), "src_offset": off,
                        "gain_db": layer_level(role, False), "note": f"{sp} crowd call, layer {LAYER_ROLES.index(role) + 1} of {len(LAYER_ROLES) if roles[0] != 'ANIMALS' else len(roles)}, in {d['clip']} ({d['nbox']:.0f} animals, species p={d['species_p']:.2f})"
                        + ("; narration affirms it" if st.state == "AFFIRMED" else "") + ("; on top of the crowd bed" if roles[0] != "ANIMALS" else ""),
                        "role": role, "layer": LAYER_ROLES.index(role) + 1, "tier": "REVIEW", **_tag(st)})
            placed += 1
        if placed:
            last_call[sp], last_file[sp] = gstart, rels[0]
            n_calls[sp] = n_calls.get(sp, 0) + 1
    return out


def _herd_runs(desc: list[dict], eligible: dict[int, str], max_gap: float) -> list[list[int]]:
    """Runs of consecutive clips (indexes into desc) that show the SAME species as a herd and touch each other on the timeline (within `bed.max_gap_s`): one scene. A clip that is not a herd of that species,
    another species, or a gap breaks the run, so nothing ever reaches across an unrelated cut."""
    runs: list[list[int]] = []
    cur: list[int] = []
    for i, d in enumerate(desc):
        sp = eligible.get(i)
        if sp is None:
            if cur:
                runs.append(cur)
            cur = []
            continue
        if cur and (eligible.get(cur[-1]) != sp or d["t0"] - desc[cur[-1]]["t1"] > max_gap or d["t0"] < desc[cur[-1]]["t0"]):
            runs.append(cur)
            cur = []
        cur.append(i)
    if cur:
        runs.append(cur)
    return runs


def bed_files(rule: dict, sp: str, allfiles: list, vocal_files: list[str], files: dict) -> list[str]:
    """Recordings that can serve as a crowd BED for the species: a LONG vocal recording of the species. What counts as long is in the rules (`bed.min_file_s`, shorter `bed.min_file_named_s` when the name also
    says it is a group / pack / herd...), plus recordings the rules list for the species (`bed.files`, regexes on the name) and minus `bed.exclude`. A single call is never stretched into a bed: a short
    recording is not a candidate. Nothing here listens to audio, the length of the recording and its name decide; the beds that were chosen are in the plan so they can be judged by ear."""
    cfg = (rule.get("layering") or {}).get("bed") or {}
    if not cfg.get("enabled"):
        return []
    import re
    rx_name = re.compile(cfg.get("name_regex") or "(?!x)x", re.I)
    listed = [re.compile(p, re.I) for p in (cfg.get("files") or {}).get(sp, [])]
    banned = [re.compile(p, re.I) for p in ([cfg["exclude"]] if isinstance(cfg.get("exclude"), str) else (cfg.get("exclude") or []))]
    out = []
    for rel in vocal_files:
        name = rel.replace("\\", "/").rsplit("/", 1)[-1]
        f = files[rel]
        if any(p.search(name) for p in banned):
            continue
        if any(p.search(name) for p in listed) or f.duration_s >= cfg.get("min_file_s", 25.0) or (rx_name.search(name) and f.duration_s >= cfg.get("min_file_named_s", 12.0)):
            out.append(rel)
    pref = [re.compile(p, re.I) for p in (cfg.get("prefer") or {}).get(sp, [])]
    preferred = [rel for rel in out if any(p.search(rel.replace("\\", "/").rsplit("/", 1)[-1]) for p in pref)]
    return sorted(preferred or out)                                    # `bed.prefer[species]`: those recordings first (the ones the human edit used); the others only when none of them is in the library


def plan_animals(desc: list[dict], files: dict, seed: str, narr: Optional[Narration] = None, legacy: bool = False) -> tuple[list[dict], list[str], dict]:
    """desc: clip descriptions in timeline order; files: relpath -> SfxFile (usable). Returns (cues for the ANIMALS track, notes, report {dropped, candidates})."""
    rules = [r for r in R.load()["rules"] if r.get("event") == "VOCALIZATION"]
    by_ctx = {c: [r for r in rules if r.get("context") == c] for c in ("HERD", "PRESENCE", "OPEN_MOUTH", "YOUNG")}
    allfiles = list(files.values())
    cache: dict = {}
    use = narr if (narr is not None and narr.usable() and not legacy) else None
    report: dict = {"dropped": [], "candidates": []}

    def vocal(sp: str, rule: Optional[dict] = None) -> list[str]:
        k = (sp, rule["id"] if rule else None)
        if k not in cache:
            cache[k] = R.files_for(allfiles, sp, include=(rule or {}).get("include"), exclude=(rule or {}).get("exclude"), species_filters=not (rule and (rule.get("include") or rule.get("exclude"))))
        return cache[k]

    def drop(d: dict, rule: dict, sp: Optional[str], st: Evidence, why: str) -> None:
        report["dropped"].append({"rule": rule["id"], "clip": d["clip"], "start": round(d["t0"], 3), "end": round(d["t1"], 3), "species": sp, "state": st.state, "beat": st.beat_id, "quote": st.quote, "why": why})

    notes: list[str] = []
    seen_species = {d["species"] for d in desc if d["ok"] and d["species"] and d["animals"]}
    for rule in by_ctx["HERD"] + by_ctx["PRESENCE"]:
        sps = rule["species"] if isinstance(rule["species"], list) else sorted(seen_species - set(rule.get("skip_species") or []))
        for sp in sps:
            if sp and not vocal(sp) and f"no {sp} call files in the library" not in " ".join(notes):
                notes.append(f"no {sp} call files in the library: no {sp} calls were placed")
    for rule in by_ctx["YOUNG"]:
        if not _young_files(rule, allfiles):
            notes.append(f"no {rule.get('file_species', 'young-animal')} cub files in the library")

    animals: list[dict] = []
    priority: set[str] = set()
    last_call: dict[str, float] = {}
    last_file: dict[str, str] = {}
    n_calls: dict[str, int] = {}
    last_cub: Optional[str] = None
    cand_seen: set[tuple] = set()

    # ---- the herd SCENES (runs of touching clips of one species showing a herd) and, where the library has a recording that fits, the crowd BED that runs through the scene on ANIMALS
    herd_rules = by_ctx["HERD"]
    lay0 = (herd_rules[0].get("layering") or {}) if herd_rules else {}
    bed_cfg = lay0.get("bed") or {}
    run_end: dict[str, float] = {}                        # clip key -> end of the herd scene the clip belongs to
    bed_of: dict[str, dict] = {}                          # clip key -> the bed that covers it: {rel, start, end}
    if lay0.get("enabled") and not legacy:
        elig: dict[int, str] = {}
        est: dict[int, Evidence] = {}
        for i, d in enumerate(desc):
            sp = d["species"]
            if not d["ok"] or d["reversed"] or not sp or not d["animals"]:
                continue
            for rule in herd_rules:
                if not (_applies(rule, sp) and vocal(sp)):
                    continue
                st = _state(use, d, rule, sp)
                if st.state != "NEGATED" and (d["nbox"] >= _eff(rule, sp, "min_nbox", st) and d["species_p"] >= _eff(rule, sp, "min_p", st) and d["t1"] - d["t0"] >= _eff(rule, sp, "min_clip_s", st)):
                    elig[i], est[i] = sp, st
                break
        last_bed: dict[str, str] = {}
        for run in _herd_runs(desc, elig, float(bed_cfg.get("max_gap_s", 0.5))):
            t0, t1 = desc[run[0]]["t0"], desc[run[-1]]["t1"]
            for i in run:
                run_end[desc[i]["key"]] = t1
            sp = elig[run[0]]
            bf = bed_files(herd_rules[0], sp, allfiles, vocal(sp), files) if bed_cfg.get("enabled") else []
            if not bf or t1 - t0 < bed_cfg.get("min_run_s", 8.0) or max(desc[i]["nbox"] for i in run) < bed_cfg.get("min_nbox", 3.0):
                continue
            key0 = desc[run[0]]["key"]
            rel = bf[stable_hash(f"{seed}:bed:{sp}:{key0}") % len(bf)]
            if len(bf) > 1 and rel == last_bed.get(sp):
                rel = bf[(bf.index(rel) + 1) % len(bf)]
            f = files[rel]
            start = t0 + bed_cfg.get("first_dt_s", 0.4)
            dur = min(t1 - bed_cfg.get("end_margin_s", 0.4) - start, bed_cfg.get("max_bed_s", 60.0), f.duration_s)
            if dur < bed_cfg.get("min_bed_s", 6.0):
                continue
            room = f.duration_s - dur
            off = round((stable_hash(f"{seed}:bed:{sp}:{key0}:o") % int(room * 10 + 1)) / 10.0, 1) if room > 0.5 else 0.0
            tag_st = next((est[i] for i in run if est[i].state == "AFFIRMED"), Evidence("UNKNOWN"))
            animals.append({"cue_id": f"BED-{sp}-{key0}", "sfx": rel, "start": round(start, 3), "duration": round(dur, 3), "src_offset": off, "gain_db": bed_level(), "bed": True,
                            "note": f"{sp} crowd bed through a herd scene of {len(run)} clip(s), {t1 - t0:.0f} s ({max(desc[i]['nbox'] for i in run):.0f} animals at most); the recording's name says it is a group"
                            + ("; narration affirms the herd" if tag_st.state == "AFFIRMED" else ""), "role": "ANIMALS", "tier": "REVIEW", **_tag(tag_st)})
            last_bed[sp] = rel
            for i in run:
                if desc[i]["t0"] < start + dur - 1.0:
                    bed_of[desc[i]["key"]] = {"rel": rel, "start": start, "end": start + dur}

    for d in desc:
        if not d["ok"] or d["reversed"]:
            continue
        span = d["t1"] - d["t0"]
        sp = d["species"]
        # ---- HERD, else PRESENCE
        herd = False
        for rule in by_ctx["HERD"]:
            if not (sp and _applies(rule, sp) and vocal(sp) and d["animals"]):
                continue
            st = _state(use, d, rule, sp)
            vision_ok = d["nbox"] >= _p(rule, sp, "min_nbox") and d["species_p"] >= _p(rule, sp, "min_p") and span >= _p(rule, sp, "min_clip_s")
            final_ok = (d["nbox"] >= _eff(rule, sp, "min_nbox", st) and d["species_p"] >= _eff(rule, sp, "min_p", st) and span >= _eff(rule, sp, "min_clip_s", st))
            if st.state == "NEGATED":
                if vision_ok:
                    drop(d, rule, sp, st, "narration says the animals make no sound here, and a crowd of calls rests only on the animals being present")
                    herd = True            # the picture shows a herd: no single presence call either
                continue
            if not final_ok:
                continue
            herd = True
            fl = vocal(sp)
            n_layers = 1 if legacy else layer_count(rule, d, st)
            bed = bed_of.get(d["key"])
            if bed:                                                     # a bed plays on ANIMALS: the prominent calls go on top of it, on ANIMALS_2 / ANIMALS_3, never the bed's own recording
                calls = [r for r in fl if r != bed["rel"]] or fl
                animals.extend(crowd_cues(rule, sp, d, st, ("ANIMALS_2", "ANIMALS_3")[:max(1, n_layers - 1)], calls, files, seed, last_call, last_file, n_calls, run_end.get(d["key"]), bed_cfg.get("stagger_s")))
                break
            if n_layers >= 2:                                           # a layered crowd (up to three tracks)
                animals.extend(crowd_cues(rule, sp, d, st, LAYER_ROLES[:n_layers], fl, files, seed, last_call, last_file, n_calls, run_end.get(d["key"])))
                break
            gap, per_clip, spacing = _eff(rule, sp, "gap_s", st), int(_eff(rule, sp, "max_per_clip", st)), _p(rule, sp, "min_spacing_s")
            for k in range(min(per_clip, max(1, int(span // gap)))):
                start = d["t0"] + _p(rule, sp, "dt_s") + k * gap + (stable_hash(f"{seed}:{d['key']}:{k}:j") % 8) / 10.0
                if start - last_call.get(sp, -1e9) < spacing or start >= d["t1"] - 0.8:
                    continue
                rel = fl[(stable_hash(f"{seed}:{sp}:{d['key']}") + n_calls.get(sp, 0) * 3 + k) % len(fl)]
                if len(fl) > 1 and rel == last_file.get(sp):
                    rel = fl[(fl.index(rel) + 1) % len(fl)]
                dur = min(files[rel].duration_s, _p(rule, sp, "max_s"), d["t1"] - start)
                if dur >= _p(rule, sp, "min_dur_s"):
                    animals.append({"cue_id": f"{rule['cue_prefix'].format(sp=sp)}-{d['key']}-{k + 1}", "sfx": rel, "start": round(start, 3), "duration": round(dur, 3), "src_offset": 0.0,
                                    "gain_db": _level(rule, rel), "note": f"{sp} herd call in {d['clip']} ({d['nbox']:.0f} animals, species p={d['species_p']:.2f})"
                                    + ("; narration affirms it" if st.state == "AFFIRMED" else ""), "role": "ANIMALS", "tier": "REVIEW", **_tag(st)})
                    last_call[sp], last_file[sp] = start, rel
                    n_calls[sp] = n_calls.get(sp, 0) + 1
            break
        if not herd:
            for rule in by_ctx["PRESENCE"]:
                if not (sp and _applies(rule, sp)):
                    continue
                fl = vocal(sp)
                st = _state(use, d, rule, sp)
                gapok = d["t0"] - last_call.get(sp, -1e9) >= _p(rule, sp, "gap_s")
                vision_ok = bool(fl and d["animals"] and d["species_p"] >= _p(rule, sp, "min_p") and span >= _p(rule, sp, "min_clip_s") and gapok)
                if st.state == "NEGATED":
                    if vision_ok:
                        drop(d, rule, sp, st, "narration says the animals make no sound here, and a call that rests only on the species being present is not placed against it")
                    break
                gapok_final = d["t0"] - last_call.get(sp, -1e9) >= _eff(rule, sp, "gap_s", st)
                final_ok = bool(fl and d["animals"] and d["species_p"] >= _eff(rule, sp, "min_p", st) and span >= _eff(rule, sp, "min_clip_s", st) and gapok_final)
                if final_ok:
                    pick = (len(animals) * 5 + stable_hash(seed + d["key"])) % len(fl)
                    if len(fl) > 1 and fl[pick] == last_file.get(sp):
                        pick = (pick + 1) % len(fl)
                    rel = fl[pick]
                    start = d["t0"] + _p(rule, sp, "dt_s")
                    dur = min(files[rel].duration_s, d["t1"] - start)
                    if _p(rule, sp, "max_s") is not None:
                        dur = min(dur, _p(rule, sp, "max_s"))
                    if dur >= _p(rule, sp, "min_dur_s"):
                        animals.append({"cue_id": f"{_p(rule, sp, 'cue_prefix').format(sp=sp)}-{d['key']}", "sfx": rel, "start": round(start, 3), "duration": round(dur, 3), "src_offset": 0.0,
                                        "gain_db": _level(rule, rel), "note": f"{sp} call in {d['clip']} (species p={d['species_p']:.2f})" + ("; narration affirms it" if st.state == "AFFIRMED" else ""),
                                        "role": "ANIMALS", "tier": "REVIEW", **_tag(st)})
                        last_call[sp], last_file[sp] = start, rel
                        n_calls[sp] = n_calls.get(sp, 0) + 1
                break
        # ---- OPEN_MOUTH (direct visual evidence: the narration never cancels it)
        for rule in by_ctx["OPEN_MOUTH"]:
            if not (sp and _applies(rule, sp)):
                continue
            fl = ([r for key in rule["files"] for r in sorted(files) if matches(r, key)] if rule.get("files") else vocal(sp, rule))
            if not fl:
                continue
            st = _state(use, d, rule, sp)
            items = [i for i in d["items"] if i["type"] == "snarl" and i.get("p", 0) >= rule["min_p"]]
            if not items and d.get("snarl_max", 0.0) >= rule["min_p"] and d.get("snarl_t") is not None:   # a window too short for the analysis' minimum: the stored peak still marks the moment
                items = [{"type": "snarl", "window": [max(0.0, d["snarl_t"] - rule["min_s"] / 2), d["snarl_t"] + rule["min_s"] / 2], "p": d["snarl_max"]}]
            for k, it in enumerate(items):
                a = _tl(d, it["window"][0])
                rel = fl[(stable_hash(seed + d["key"]) + k) % len(fl)]
                dur = min(rule["max_s"], d["t1"] - a, files[rel].duration_s)
                if dur >= rule["min_dur_s"]:
                    cid = f"{rule['cue_prefix']}-{d['key']}-{k + 1}"
                    animals.append({"cue_id": cid, "sfx": rel, "start": round(a, 3), "duration": round(dur, 3), "src_offset": 0.0, "gain_db": _level(rule, rel),
                                    "note": f"open-mouth growl in {d['clip']} (p={it.get('p')})" + ("; the narration says no sound here, kept because the open mouth is seen" if st.state == "NEGATED" else ""),
                                    "role": "ANIMALS", "tier": "REVIEW", **_tag(st)})
                    if rule.get("priority"):
                        priority.add(cid)
        # ---- YOUNG
        for rule in by_ctx["YOUNG"]:
            if d["cub_score"] is None or sp not in rule["species"] or span < rule["min_clip_s"]:
                continue
            legacy_ok = d["cub_score"] >= rule["threshold"]
            if legacy:
                ok, st = legacy_ok, Evidence("UNKNOWN")
            else:
                st = _state(use, d, rule, sp)
                cfg = rule.get("narration") or {}
                if st.state == "AFFIRMED":
                    ok, why = d["cub_score"] >= cfg["affirmed"]["min_score"], f"narration affirms young animals but the picture score {d['cub_score']:.2f} is below {cfg['affirmed']['min_score']}"
                elif st.state == "NEGATED":
                    ok, why = False, "narration says there are no young animals here"
                else:
                    vmin = cfg.get("verified_min_score")
                    ok = vmin is not None and d["cub_score"] >= vmin
                    why = (f"no narration support ({'the narration covers this stretch but does not mention young animals' if st.state == 'ABSENT' else 'no verified narration here'}) and no verified "
                           f"young-animal detector: the picture score {d['cub_score']:.2f} alone is not trusted")
            if not ok:
                if legacy_ok and not legacy:
                    drop(d, rule, sp, st, why)
                continue
            fl = _young_files(rule, allfiles)
            if not fl:
                continue
            for k in range(min(int(rule["max_per_clip"]), max(1, int(span // rule["gap_s"])))):
                pick = (stable_hash(seed + d["key"]) + k * 3) % len(fl)
                if len(fl) > 1 and fl[pick] == last_cub:
                    pick = (pick + 1) % len(fl)
                rel = fl[pick]
                last_cub = rel
                f = files[rel]
                start = d["t0"] + rule["start_dt_s"] + k * rule["gap_s"]
                if start >= d["t1"] - 0.5:
                    break
                want = rule["want_s"] if f.duration_s > rule["long_file_s"] else f.duration_s
                dur = min(want, d["t1"] - start - 0.1)
                room = max(0.0, f.duration_s - dur)
                off = round((stable_hash(f"{seed}:{d['key']}:{k}:off") % int(room * 10 + 1)) / 10.0, 2) if room > 0 else 0.0
                if dur >= rule["min_dur_s"]:
                    animals.append({"cue_id": f"{rule['cue_prefix']}-{d['key']}-{k + 1}", "sfx": rel, "start": round(start, 3), "duration": round(dur, 3), "src_offset": off, "gain_db": _level(rule, rel),
                                    "note": f"young animals in {d['clip']} (cub score {d['cub_score']:.2f})" + ("; narration affirms young animals" if st.state == "AFFIRMED" else ""),
                                    "role": "ANIMALS", "tier": "REVIEW", **_tag(st)})
        # ---- FEEDING / CONTACT: the narration affirms it, but nothing in the picture proves it: a candidate, never a cue
        if use is not None and sp and d["animals"]:
            for ev, cfg in (R.load().get("candidate_events") or {}).items():
                if ev.startswith("_") or d["species_p"] < cfg["min_species_p"]:
                    continue
                e = use.evidence(d["t0"], d["t1"], (ev,), sp)
                if e.state != "AFFIRMED" or (ev, e.beat_id, sp) in cand_seen:
                    continue
                cand_seen.add((ev, e.beat_id, sp))
                sugg = R.files_for(allfiles, sp, events=(ev,), species_filters=False)
                report["candidates"].append({"event": ev, "species": sp, "start": round(d["t0"], 3), "end": round(d["t1"], 3), "clip": d["clip"], "beat": e.beat_id, "confidence": e.confidence, "quote": e.quote,
                                             "suggested_sfx": sugg[:4], "why": f"narration affirms {ev.lower()}, and {sp} is in the picture, but the picture analysis cannot show {ev.lower()} yet: not placed"
                                             + ("" if sugg else f" (and the library has no {ev.lower()} file for {sp})")})
    # a cue with priority (a deliberate growl) wins over any other cue that would overlap it: the other is dropped, never the growl
    keep = [c for c in animals if c["cue_id"] in priority or not any(c["start"] < g["start"] + g["duration"] + 0.1 and g["start"] < c["start"] + c["duration"] + 0.1 for g in animals if g["cue_id"] in priority)]
    return _drop_twins(keep, report), notes, report


def _drop_twins(cues: list[dict], report: dict) -> list[dict]:
    """Two cues that play the SAME stretch of the SAME recording at the SAME time only make it louder: the later one is dropped (reported). The same recording is fine when it plays another stretch or another
    moment (more than a second apart in the recording's own time)."""
    kept: list[dict] = []
    for c in sorted(cues, key=lambda c: (c["start"], c["role"])):
        twin = next((k for k in kept if k["sfx"] == c["sfx"] and k["start"] < c["start"] + c["duration"] and c["start"] < k["start"] + k["duration"]
                     and abs((c["start"] - c.get("src_offset", 0.0)) - (k["start"] - k.get("src_offset", 0.0))) < 1.0), None)
        if twin is None:
            kept.append(c)
        else:
            report["dropped"].append({"rule": "layering", "clip": "", "start": round(c["start"], 3), "end": round(c["start"] + c["duration"], 3), "species": None, "state": "UNKNOWN", "beat": None, "quote": None,
                                      "why": f"{c['cue_id']} would play the same stretch of the same recording at the same time as {twin['cue_id']} (it would only be louder)"})
    ids = {id(c) for c in kept}
    return [c for c in cues if id(c) in ids]


def _young_files(rule: dict, allfiles: list) -> list[str]:
    """Young-animal sounds of the rule's species: files whose path says young (a 'Cubs' folder, 'cub' in the name), any event the rule lists."""
    sp = rule.get("file_species")
    hits = R.files_for(allfiles, sp, events=tuple(rule.get("events") or ("VOCALIZATION",)), include=rule.get("include"), exclude=rule.get("exclude"), species_filters=False)
    return [r for r in hits if R.rx(rule.get("young_words", "cub")).search(r.replace("\\", "/"))]
