import json
import shutil
import wave
from pathlib import Path

import numpy as np
import pytest

from app.sfx.library import SfxFile, SfxLibrary, apply_labels, cadence, load_overrides, measure
from app.sfx.policy import Event, PolicyConfig, plan_events
from app.sfx.taxonomy import classify, footstep_tags


def f(rel, dur=20.0, rms=-30.0, usable=True, overrides=None):
    x = SfxFile(rel, dur, 44100, 2, rms, rms + 12, 0.0, 0.0, "bed" if dur >= 6 else "oneshot", usable=usable)
    apply_labels(x, overrides or {})
    return x


def lib(extra=()):
    return SfxLibrary(Path("."), [
        f("Running/Animal run grass_1.wav", overrides={"Running/Animal run grass_1.wav": {"foot": "HOOF"}}),   # a person labelled the foot type
        f("Wildebeest/Herd run grass.wav"), f("Wildebeest/Herd walk grass_1.wav"),
        f("Buffalo/Buffalo run dirt_1.wav", dur=9.0), f("Running/Footsteps In Water 2.wav"),
        f("Lion/Lion roar 1.wav"), f("Nhạc epic/Africa/song.mp3"), *extra,
    ])


# ----------------------------------------------------------------------------- name vocabulary
def test_footstep_schema_from_names_only():
    t = footstep_tags("Wildebeest/Herd walk grass_1.wav")
    assert (t.foot, t.surface, t.action) == ("HOOF", "GRASS", "WALK")
    t = footstep_tags("Running/Buffalo run dirt_1.wav")
    assert (t.foot, t.surface, t.action) == ("HOOF", "SAND_DIRT", "RUN")
    t = footstep_tags("Running/Animal run grass_1.wav")
    assert (t.foot, t.surface, t.action) == ("UNKNOWN", "GRASS", "RUN") and any("foot type unknown" in r for r in t.risks)


def test_unknown_stays_unknown_and_is_flagged():
    t = footstep_tags("Running/Footsteps In Water 3.mp3")
    assert (t.foot, t.surface, t.action) == ("UNKNOWN", "WATER_MUD", "UNKNOWN")
    z = footstep_tags("zebra/Horse footstep_1.wav")
    assert (z.foot, z.surface, z.action) == ("HOOF", "UNKNOWN", "UNKNOWN") and any("surface unknown" in r for r in z.risks)
    s = footstep_tags("Running/snow footstep-2.mp3")
    assert s.surface == "UNKNOWN" and any("outside the schema" in r for r in s.risks)


def test_human_foley_is_excluded_and_conflicts_are_not_guessed():
    for rel in ("Weather/STEPS_Shoes_On_Water_Run.wav", "Horse/DT Sound - Fantasy Game - Horse Trot Stop and Neigh.aac",
                "Dirt/Matching Sound Effects - Footsteps Dirt and Gravel - Dragging Feet Scuffing .wav"):
        t = footstep_tags(rel)
        assert t.human_foley and t.excluded, rel
    both = footstep_tags("Mixed/Lion and Horse footsteps.wav")
    assert both.foot == "UNKNOWN" and any("mixes hoof words" in r for r in both.risks)
    two = footstep_tags("Mixed/walking through grass and water.wav")
    assert two.surface == "UNKNOWN" and any("several surfaces" in r for r in two.risks)


def test_folder_alone_makes_only_a_weak_candidate_and_non_footsteps_are_ignored():
    w = footstep_tags("Running/Horse water_1.wav")
    assert w.weak_candidate and (w.foot, w.surface) == ("HOOF", "WATER_MUD") and w.action == "UNKNOWN"
    assert footstep_tags("Lion/Lion roar 1.wav") is None
    assert classify("Lion/Lion roar 1.wav") == (["vocal"], "lion")
    assert classify("Nhạc epic/Africa/song.mp3")[0] == ["music"]
    assert footstep_tags("Running/Water Splash 8.mp3") is None


# ----------------------------------------------------------------------------- selection by schema
def test_find_footsteps_never_returns_contradicting_labels():
    lb = lib()
    assert [x.relpath for x, _ in lb.find_footsteps("HOOF", "GRASS", "WALK")] == ["Wildebeest/Herd walk grass_1.wav"]
    assert lb.find_footsteps("PAW", "GRASS", "WALK") == []                       # no PAW file at all
    assert lb.find_footsteps("HOOF", "WATER_MUD", "WALK") == []                  # the water file has an UNKNOWN foot: not used by default
    got = lb.find_footsteps("HOOF", "WATER_MUD", "WALK", allow_unknown_foot=True, allow_unknown_action=True)
    assert [x.relpath for x, _ in got] == ["Running/Footsteps In Water 2.wav"]


def test_exact_match_ranks_above_unknown():
    lb = SfxLibrary(Path("."), [f("Wildebeest/Herd run grass.wav"), f("Running/Animal run grass_2.mp3")])
    r = lb.find_footsteps("HOOF", "GRASS", "RUN", allow_unknown_foot=True)
    assert r[0][0].relpath == "Wildebeest/Herd run grass.wav" and r[0][1] > r[1][1]


# ----------------------------------------------------------------------------- overrides
def test_override_labels_unknowns_and_never_touches_audio(tmp_path):
    o = tmp_path / "sfx_overrides.json"
    o.write_text(json.dumps({"files": {"Running/Footsteps In Water 2.wav": {"foot": "HOOF", "action": "WALK", "note": "listened"},
                                       "Lion/Lion roar 1.wav": {"surface": "GRASS"},
                                       "Weather/STEPS_Shoes_On_Water_Run.wav": {"exclude": True},
                                       "Bad/file.wav": {"foot": "WINGS", "colour": "red"}}}), encoding="utf-8")
    ov, warn = load_overrides(o)
    assert len(warn) == 2 and "Bad/file.wav" not in ov
    x = f("Running/Footsteps In Water 2.wav", overrides=ov)
    assert (x.footstep["foot"], x.footstep["surface"], x.footstep["action"], x.footstep["source"]) == ("HOOF", "WATER_MUD", "WALK", "override")
    assert not any("foot type unknown" in r for r in x.footstep["risks"])
    made = f("Lion/Lion roar 1.wav", overrides=ov)
    assert made.footstep and made.footstep["surface"] == "GRASS" and "footsteps" in made.classes   # an override can create a candidate
    assert f("Weather/STEPS_Shoes_On_Water_Run.wav", overrides=ov).footstep["excluded"]
    rel = "Dirt/Fantasy Game footsteps dirt.wav"
    relabelled = f(rel, overrides={rel: {"foot": "HOOF"}})
    assert not relabelled.footstep["excluded"] and not relabelled.footstep["human_foley"]    # a person looked at it


# ----------------------------------------------------------------------------- cadence
def test_cadence_reliable_only_when_regular():
    sr = 16000
    x = np.zeros(sr * 12, np.float32)
    for k in range(0, 24):
        i = int(k * 0.5 * sr)
        x[i:i + 800] = np.random.default_rng(k).normal(0, 0.4, 800)
    hz, conf = cadence(x)
    assert hz is not None and abs(hz - 2.0) < 0.15 and conf >= 0.35
    noise = np.random.default_rng(1).normal(0, 0.1, sr * 12).astype(np.float32)
    assert cadence(noise)[0] is None
    assert cadence(x[: sr * 2])[0] is None                                      # too short to say


# ----------------------------------------------------------------------------- policy
def ev(**k):
    d = dict(type="footsteps", start=0.0, end=5.0, tier="REVIEW", surface="dry grass", surface_p=0.9, species="zebra", species_p=0.9)
    d.update(k)
    return Event(**d)


def test_never_places_unsupported_events():
    p = plan_events([Event("scene_cut", 5.2, 5.2, "CLEAR"), ev(type="drinking"), ev(tier="INSUFFICIENT")], lib())
    assert p.cues == [] and len(p.skipped) == 3


def test_uncertain_species_or_surface_is_skipped_not_guessed():
    for e, why in ((ev(species=None), "species"), (ev(species_p=0.2), "species"), (ev(species="bird"), "foot type"), (ev(surface_p=0.3), "surface"), (ev(surface="rocks"), "surface")):
        p = plan_events([e], lib())
        assert p.cues == [] and why in p.skipped[0]["why"]


def test_paw_species_find_nothing_until_paw_files_exist():
    p = plan_events([ev(species="lion")], lib(), PolicyConfig(paw_substitute_files=()))
    assert p.cues == [] and "no usable file for PAW/GRASS/WALK" in p.skipped[0]["why"]
    with_paw = lib([f("Lion/Lion paws walking on grass.wav")])
    q = plan_events([ev(species="lion")], with_paw, PolicyConfig(paw_substitute_files=()))
    assert q.cues and q.cues[0].sfx.startswith("Lion/Lion paws") and q.cues[0].sfx_class == "PAW/GRASS/WALK"


def test_action_mismatch_is_not_used_but_unknown_can_be_allowed():
    walk_only = SfxLibrary(Path("."), [f("Wildebeest/Herd walk grass_1.wav")])
    assert plan_events([ev(type="gallop", tier="CLEAR")], walk_only).cues == []                           # run requested, walk file: never
    unk = SfxLibrary(Path("."), [f("Wildebeest/Herd grass footsteps.wav")])                               # action unknown
    assert plan_events([ev()], unk).cues == []
    assert plan_events([ev()], unk, PolicyConfig(allow_unknown_action=True)).cues


def test_gallop_on_grass_is_deterministic_and_exact():
    e = [ev(type="gallop", tier="CLEAR", species="wildebeest", surface_p=0.98, end=10.0)]
    a, b = plan_events(e, lib(), seed="x"), plan_events(e, lib(), seed="x")
    assert a.to_dict() == b.to_dict()
    assert a.cues[0].sfx in {"Running/Animal run grass_1.wav", "Wildebeest/Herd run grass.wav"} and a.cues[0].sfx_class == "HOOF/GRASS/RUN"   # both are exact HOOF/GRASS/RUN


def test_weak_evidence_is_quieter_with_longer_fades():
    c = plan_events([ev(tier="CLEAR")], lib()).cues[0]
    w = plan_events([ev()], lib()).cues[0]
    assert w.gain_db < c.gain_db and w.fade_in > c.fade_in
    assert w.gain_db == pytest.approx(-15.0) and c.gain_db == pytest.approx(-12.0)        # walk: clear -12 dB, weak -15 dB
    old = PolicyConfig(use_default_levels=False)
    assert plan_events([ev()], lib(), old).cues[0].gain_db == pytest.approx(plan_events([ev(tier="CLEAR")], lib(), old).cues[0].gain_db - 6.0)
    assert not plan_events([ev()], lib(), PolicyConfig(place_weak_evidence=False)).cues


def test_cues_never_overlap_and_long_windows_split_into_pieces():
    lb = SfxLibrary(Path("."), [f("Wildebeest/Herd run grass.wav", dur=8.0), f("Wildebeest/Herd run_1 grass.wav", dur=9.0)])
    cues = plan_events([ev(type="gallop", tier="CLEAR", end=30.0, species="wildebeest")], lb, seed="s").cues
    assert len(cues) >= 3
    for a, b in zip(cues, cues[1:]):
        assert b.start >= a.end - 1e-6
    assert all(c.end - c.start <= 12.0 + 1e-6 for c in cues)


def test_too_short_events_and_quiet_files():
    assert "shorter" in plan_events([ev(end=0.6)], lib()).skipped[0]["why"]
    quiet = SfxLibrary(Path("."), [f("Wildebeest/Herd walk grass_1.wav", rms=-47.0)])
    assert plan_events([ev()], quiet).cues == []


# ----------------------------------------------------------------------------- measure + scan (needs ffmpeg)
def test_measure_and_scan_with_cache_and_overrides(tmp_path):
    sr = 16000
    t = np.arange(sr * 3) / sr
    x = np.where(t > 1.0, 0.5 * np.sin(2 * np.pi * 440 * t), 0.0)
    rms, peak, onset, _ = measure(x.astype(np.float32))
    assert -12 < rms < -5 and abs(onset - 1.0) < 0.05
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg not available")
    d = tmp_path / "Sound" / "Wildebeest"
    d.mkdir(parents=True)
    with wave.open(str(d / "Herd walk grass_9.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((x * 32767).astype(np.int16).tobytes())
    cache = tmp_path / "idx.json"
    lb = SfxLibrary.scan(tmp_path / "Sound", cache)
    got = lb.files[0]
    assert got.usable and abs(got.duration_s - 3.0) < 0.1 and (got.footstep["foot"], got.footstep["surface"], got.footstep["action"]) == ("HOOF", "GRASS", "WALK")
    (tmp_path / "sfx_overrides.json").write_text(json.dumps({"Wildebeest/Herd walk grass_9.wav": {"action": "RUN"}}), encoding="utf-8")
    lb2 = SfxLibrary.scan(tmp_path / "Sound", cache)                           # incremental: served from cache, new override applied
    assert lb2.files[0].footstep["action"] == "RUN" and lb2.files[0].footstep["source"] == "override"
    assert lb2.files[0].mtime_ns == got.mtime_ns and lb2.warnings == []


def test_paw_species_use_only_the_named_substitute_files_never_a_hoof_file():
    hoof = f("Wildebeest/Herd walk grass_1.wav")
    subs = [f("Running/Animal run grass_1.wav", dur=20.0), f("Running/Animal run grass_2.mp3", dur=20.0)]
    only_hoof = plan_events([ev(species="lion")], SfxLibrary(Path("."), [hoof]))
    assert only_hoof.cues == []                                                                       # a hoof file is never a stand-in for a paw
    p = plan_events([ev(species="lion", end=6.0)], SfxLibrary(Path("."), [hoof] + subs))
    assert p.cues and all(c.sfx.startswith("Running/Animal run grass") and "substitute" in c.sfx_class for c in p.cues)
    assert plan_events([ev(species="lion")], SfxLibrary(Path("."), [hoof] + subs), PolicyConfig(paw_substitute_files=())).cues == []


def test_wading_steps_work_for_every_species_with_any_water_file_but_land_steps_do_not():
    water = SfxLibrary(Path("."), [f("Running/Footsteps In Water 2.wav"), f("Running/walking in water.mp3")])
    for sp in ("buffalo", "lion", "leopard", "hyena", "elephant", "zebra", "antelope", "hippo", "rhino"):
        p = plan_events([ev(species=sp, surface="shallow water")], water)
        assert p.cues and all("water" in c.sfx.lower() for c in p.cues), sp
    for sp in ("bird", "fish", "snake", "crocodile", "frog"):                                            # no walking / running steps for these
        assert plan_events([ev(species=sp, surface="shallow water")], water).cues == [], sp
    assert plan_events([ev(species="elephant", surface="dry grass")], lib()).cues == []                  # on land an unknown foot type is still skipped
    assert not plan_events([ev(species="lion", surface="shallow water")], water, PolicyConfig(water_steps_any_species=False)).cues
    run = plan_events([ev(type="gallop", species="lion", surface="shallow water")], water)
    assert run.cues and all("walking" not in c.sfx.lower() for c in run.cues)                            # a file labelled WALK is never used for a run
