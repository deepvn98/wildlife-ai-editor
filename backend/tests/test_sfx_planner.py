import json
from pathlib import Path

import pytest

from app.sfx.ambience import AmbienceIndex, BedStats
from app.sfx.library import SfxFile, SfxLibrary, apply_labels
from app.sfx.planner import ROLES, PlannerConfig, TLClip, plan_sfx
from app.sfx.scenes import build_scenes

STEADY = BedStats(0.3, 6.0, 0.0)


def f(rel, dur=30.0, rms=-30.0):
    x = SfxFile(rel, dur, 44100, 2, rms, rms + 12, 0.0, 0.0, "bed" if dur >= 6 else "oneshot", size=int(dur), mtime_ns=1)
    apply_labels(x, {})
    return x


FILES = [
    f("Wildebeest/Herd walk grass_1.wav", 54.0), f("Wildebeest/Herd run grass.wav", 24.0), f("Running/Footsteps water.wav", 24.0), f("Running/walking in water.mp3", 45.0),
    f("Running/Animal run grass_1.wav", 17.6), f("Running/Animal run grass_2.mp3", 27.5), f("Running/Animal run grass_3.mp3", 23.5),
    f("Buffalo/buffalo cow9.wav", 2.7), f("Buffalo/buffalo cow16.mp3", 5.3), f("Lion/Lion snarl_1.aac", 4.6), f("Lion/Lion snarl_2.aac", 2.3),
    f("Cubs/LionCubRoar_NhanA_03.wav", 1.9), f("Cubs/Lion_Cub_Light_Growls_Breathing_and_Sniffing_OCP-1199-17.wav", 42.0), f("Cubs/LionCubsPlayfighti AT015201.wav", 2.3),
    f("Ambient/wind grass.mp3", 88.0), f("Ambient/Water Stream.mp3", 177.0), f("Bird/Mountain Forest Birds.wav", 178.0), f("Ambient/Summer crickets.mp3", 131.0),
]
OV = {"overrides": {
    "Ambient/wind grass.mp3": {"confirm_groups": ["DRY_SEASON", "GRASSLAND_SAVANNAH"]},
    "Ambient/Water Stream.mp3": {"groups": ["RIVER_LAKE"], "kind": "BED"},
    "Bird/Mountain Forest Birds.wav": {"confirm_groups": ["WOODLAND_BUSH", "GRASSLAND_SAVANNAH"]},
    "Ambient/Summer crickets.mp3": {"groups": ["DAYTIME", "DRY_SEASON"], "kind": "BED"},
}}


@pytest.fixture()
def world(tmp_path):
    lib = SfxLibrary(Path("."), FILES)
    ov = tmp_path / "o.json"
    ov.write_text(json.dumps(OV), encoding="utf-8")
    return lib, AmbienceIndex.build(lib, ov, stats_fn=lambda p: STEADY)


def desc(species="buffalo", group="GRASS", surface="dry grass", items=(), animals=True, p_run=0.3, event_s=2.0, species_p=0.9, cub=None, water=None, nbox=1.0):
    items = list(items)
    return {"animals": animals, "species": species, "species_p": species_p, "group": group, "surface": surface, "surface_p": 0.9, "contra": 0.0, "event_s": event_s, "gallop_s": 0.0, "clear_s": event_s,
            "items": items, "p_run": p_run, "nbox": nbox, "cub_score": cub, "water_score": water, "foot": None, "duration": 5.0}


def step(a, b, tier="CLEAR", kind="footsteps", surface="dry grass"):
    return {"type": kind, "window": [a, b], "tier": tier, "surface": surface, "surface_p": 0.9, "L": 0.6, "R": 3.0, "cad": 0.4}


def clips(n, length=5.0, start=0.0, **kw):
    return [TLClip(f"c{i}", f"clip{i}.mp4", start + i * length, start + (i + 1) * length, 0.0, length, **kw) for i in range(n)]


def test_scenes_follow_the_movement_chain():
    d = [dict(desc(event_s=2.0), t0=i * 5.0, t1=(i + 1) * 5.0, ok=True, reversed=False) for i in range(4)]
    d.insert(2, dict(desc(event_s=0.0), t0=10.0, t1=12.0, ok=True, reversed=False))
    for k in range(len(d)):                                     # keep the clips contiguous
        d[k]["t0"] = sum(x["t1"] - x["t0"] for x in d[:k])
        d[k]["t1"] = d[k]["t0"] + (2.0 if k == 2 else 5.0)
    assert build_scenes(d) == [[0, 1, 2, 3, 4]]                                   # the quiet clip is bridged; the scene runs from the first to the last movement


def test_water_scene_gets_continuous_wading_steps_on_its_own_track(world):
    lib, amb = world
    cl = clips(3)
    an = {c.key: desc("lion", "WATER", "shallow water", [step(0, 4, surface="shallow water")], event_s=4.0) for c in cl}
    plan = plan_sfx(cl, an, lib, amb, seed="t")
    sc = plan["tracks"]["STEPS_SCENE"]
    assert sc and all("water" in c["sfx"].lower() for c in sc)                                    # a lion wades with the water files, any species allowed
    assert sc[0]["start"] == pytest.approx(0.0) and sum(c["duration"] for c in sc) == pytest.approx(15.0, abs=0.1)
    assert not plan["tracks"]["STEPS_EVENT"]                                                     # the water scene is not covered twice
    assert all(c["gain_db"] in (-12.0, -10.0) for c in sc)


def test_land_steps_are_cue_by_cue_with_paw_stand_ins_for_lions_and_hooves_for_herds(world):
    lib, amb = world
    cl = clips(2)
    an = {"c0": desc("lion", "GRASS", "dry grass", [step(1.0, 4.0)], species_p=0.93), "c1": desc("zebra", "GRASS", "dry grass", [step(0.5, 4.0)], species_p=0.9)}
    plan = plan_sfx(cl, an, lib, amb, seed="t")
    ev = plan["tracks"]["STEPS_EVENT"]
    lion = [c for c in ev if c["start"] < 5.0]
    zebra = [c for c in ev if c["start"] >= 5.0]
    assert lion and all(c["sfx"].startswith("Running/Animal run grass") for c in lion)             # PAW: only the three named stand-ins
    assert zebra and all(c["sfx"].startswith("Wildebeest/Herd") for c in zebra)
    assert not any("Herd" in c["sfx"] for c in lion)                                              # never a hoof file for a paw species


def test_reversed_clips_and_unanalysed_clips_get_no_footsteps(world):
    lib, amb = world
    cl = clips(3)
    cl[0].reversed = True
    an = {"c0": desc("zebra", items=[step(0.5, 4.0)]), "c1": None, "c2": desc("zebra", items=[step(0.5, 4.0)])}
    plan = plan_sfx(cl, an, lib, amb, seed="t")
    starts = [c["start"] for c in plan["tracks"]["STEPS_EVENT"]]
    assert starts and all(s >= 10.0 for s in starts)


def test_speed_maps_analysis_time_to_the_timeline(world):
    lib, amb = world
    c = TLClip("c0", "slow.mp4", 20.0, 30.0, 0.0, 5.0, speed=0.5)                                  # half speed: 5 s of source fill 10 s
    an = {"c0": desc("zebra", items=[step(1.0, 3.0)])}
    cues = plan_sfx([c], an, lib, amb)["tracks"]["STEPS_EVENT"]
    assert cues and cues[0]["start"] == pytest.approx(22.0, abs=0.05) and cues[0]["start"] + cues[0]["duration"] <= 30.0 + 1e-6


def test_buffalo_calls_are_sparse_and_inside_their_clips(world):
    lib, amb = world
    cl = clips(6, length=5.0)
    an = {c.key: desc("buffalo", species_p=0.9) for c in cl}
    cues = plan_sfx(cl, an, lib, amb, seed="t")["tracks"]["ANIMALS"]
    buf = [c for c in cues if c["cue_id"].startswith("BUF")]
    assert 1 <= len(buf) <= 3 and all(b["start"] - a["start"] >= 9.9 for a, b in zip(buf, buf[1:]))
    assert all(c["gain_db"] == -12.0 for c in buf), "ANIMALS: -12 dB (-10 for a strong call), configurable"
    low = {c.key: desc("buffalo", species_p=0.6) for c in cl}
    assert not [c for c in plan_sfx(cl, low, lib, amb)["tracks"]["ANIMALS"] if c["cue_id"].startswith("BUF")]


from narr_helpers import narration  # noqa: E402


def young(cl):
    return narration(cl[-1].end, [("YOUNG", "AFFIRMED", ["lion"], 0.0, cl[-1].end)])


def test_cub_sounds_need_the_cub_score_and_stay_inside_the_clip(world):
    lib, amb = world
    cl = clips(2, length=9.0)
    an = {"c0": desc("lion", cub=0.8), "c1": desc("lion", cub=0.1)}
    cues = [c for c in plan_sfx(cl, an, lib, amb, seed="t", narration=young(cl))["tracks"]["ANIMALS"] if c["cue_id"].startswith("CUB")]
    assert cues and all(c["start"] < 9.0 and c["start"] + c["duration"] <= 9.0 + 1e-6 for c in cues) and not any(c["start"] >= 9.0 for c in cues)
    assert all(c["sfx"].startswith("Cubs/") for c in cues)


def test_lion_growl_only_where_the_open_mouth_evidence_is_strong(world):
    lib, amb = world
    cl = clips(1, length=8.0)
    strong = {"c0": desc("lion", items=[{"type": "snarl", "window": [2.0, 3.5], "tier": "REVIEW", "p": 0.7}])}
    weak = {"c0": desc("lion", items=[{"type": "snarl", "window": [2.0, 3.5], "tier": "REVIEW", "p": 0.2}])}
    assert [c for c in plan_sfx(cl, strong, lib, amb)["tracks"]["ANIMALS"] if c["cue_id"].startswith("SNARL")]
    assert not [c for c in plan_sfx(cl, weak, lib, amb)["tracks"]["ANIMALS"] if c["cue_id"].startswith("SNARL")]


def test_ambience_layers_use_only_confirmed_beds_at_the_fixed_levels(world):
    lib, amb = world
    cl = clips(4, length=30.0)
    an = {c.key: desc("zebra", "GRASS", "dry grass", event_s=0.0) for c in cl}
    an["c1"] = desc("buffalo", "WATER", "shallow water", event_s=0.0)
    t = plan_sfx(cl, an, lib, amb, seed="t")["tracks"]
    assert t["AMB_BASE"] and {c["sfx"] for c in t["AMB_BASE"]} == {"Ambient/wind grass.mp3"} and all(c["gain_db"] == -20.0 for c in t["AMB_BASE"])
    assert t["AMB_BIRD"] and all(c["gain_db"] == -15.0 for c in t["AMB_BIRD"])
    assert t["AMB_INSECT"] and all(c["gain_db"] == -20.0 for c in t["AMB_INSECT"])
    w = t["AMB_WATER"]
    assert w and w[0]["start"] == pytest.approx(30.0) and sum(c["duration"] for c in w) == pytest.approx(30.0, abs=0.01) and all(c["sfx"] == "Ambient/Water Stream.mp3" for c in w)


def test_every_track_is_overlap_free_and_deterministic(world):
    lib, amb = world
    cl = clips(8, length=6.0)
    an = {c.key: desc("lion", cub=0.7, items=[step(0.5, 5.0, "REVIEW")]) for c in cl}
    a = plan_sfx(cl, an, lib, amb, seed="same")
    b = plan_sfx(cl, an, lib, amb, seed="same")
    assert a == b
    for role in ROLES:
        cues = a["tracks"][role]
        for x, y in zip(cues, cues[1:]):
            assert y["start"] >= x["start"] + x["duration"] - 0.002, (role, x["cue_id"], y["cue_id"])
        assert all(c["duration"] > 0 and c["gain_db"] <= 0 for c in cues)


def test_missing_library_pieces_are_reported_not_filled_in():
    lib = SfxLibrary(Path("."), [f("Wildebeest/Herd walk grass_1.wav", 54.0)])
    amb = AmbienceIndex.build(lib, None, stats_fn=lambda p: STEADY)
    cl = clips(2)
    an = {"c0": desc("buffalo", species_p=0.9), "c1": desc("lion", cub=0.9)}
    plan = plan_sfx(cl, an, lib, amb)
    assert not plan["tracks"]["ANIMALS"] and not plan["tracks"]["AMB_BASE"]
    assert any("no buffalo call" in n for n in plan["notes"]) and any("cub" in n for n in plan["notes"]) and plan["gaps"]


def test_the_wind_bed_does_not_change_at_every_cut_season_is_decided_for_the_whole_film(world):
    lib, amb = world
    cl = clips(4, length=30.0)
    surfaces = ["dry grass", "green grass", "dry grass", "dry grass"]
    an = {c.key: desc("zebra", "GRASS", surfaces[i], event_s=0.0) for i, c in enumerate(cl)}
    base = plan_sfx(cl, an, lib, amb, seed="t")["tracks"]["AMB_BASE"]
    assert len({c["note"].split("[")[0] for c in base}) == 1 and base[0]["start"] == pytest.approx(0.0) and base[-1]["start"] + base[-1]["duration"] == pytest.approx(120.0, abs=0.01)


def test_the_same_cub_sound_is_not_repeated_back_to_back(world):
    lib, amb = world
    cl = clips(6, length=4.0)
    an = {c.key: desc("lion", cub=0.9) for c in cl}
    cubs = [c for c in plan_sfx(cl, an, lib, amb, seed="t", narration=young(cl))["tracks"]["ANIMALS"] if c["cue_id"].startswith("CUB")]
    assert len(cubs) >= 4 and all(a["sfx"] != b["sfx"] for a, b in zip(cubs, cubs[1:]))


# ---------------------------------------------------------------------------------------------- scene-level species / surface
def _lion(surface, surface_p, species="lion", species_p=0.92, event_s=3.0, items=None):
    if items is None:
        items = [dict(step(0.5, 4.5, "REVIEW", surface=surface), surface_p=surface_p)]               # the event carries the surface the analysis measured over its window
    d = desc(species, "GRASS", surface, items, event_s=event_s, species_p=species_p)
    d["surface_p"] = surface_p
    return d


def test_a_weak_surface_is_taken_from_the_scene_it_belongs_to(world):
    lib, amb = world
    cl = clips(2)
    an = {"c0": _lion("dry grass", 0.8), "c1": _lion("sand", 0.42)}                                  # the second clip alone is 'sand 0.42': below the policy's 0.6
    off = plan_sfx(cl, an, lib, amb, PlannerConfig(scene_inference=False), seed="t")["tracks"]["STEPS_EVENT"]
    on = plan_sfx(cl, an, lib, amb, seed="t")
    assert not [c for c in off if c["start"] >= 5.0]
    got = [c for c in on["tracks"]["STEPS_EVENT"] if c["start"] >= 5.0]
    assert got and all(c["sfx"].startswith("Running/Animal run grass") and "taken from the scene" in c["note"] for c in got) and on["stats"]["steps_from_scene_inference"] >= 1


def test_a_weak_scene_surface_is_not_forced(world):
    lib, amb = world
    cl = clips(2)
    an = {"c0": _lion("sand", 0.5), "c1": _lion("sand", 0.45)}                                       # the scene itself only reaches 0.47: nothing is inferred, nothing is placed
    assert not plan_sfx(cl, an, lib, amb, seed="t")["tracks"]["STEPS_EVENT"]


def test_an_unknown_species_inside_a_scene_is_taken_from_two_agreeing_sure_neighbours(world):
    lib, amb = world
    cl = clips(4)
    still = lambda sp: dict(_lion("dry grass", 0.9, species=sp, event_s=0.0, items=[]), contra=0.0)  # noqa: E731
    an = {"c0": still("lion"), "c1": _lion("dry grass", 0.9, species=None, species_p=0.36), "c2": _lion("dry grass", 0.9, species=None, species_p=0.38), "c3": still("lion")}
    cues = plan_sfx(cl, an, lib, amb, seed="t")["tracks"]["STEPS_EVENT"]
    assert cues and all(c["sfx"].startswith("Running/Animal run grass") and "neighbouring clips" in c["note"] for c in cues)
    an["c3"] = still("zebra")                                                                        # the neighbours disagree: the species stays unknown, nothing is placed
    assert not plan_sfx(cl, an, lib, amb, seed="t")["tracks"]["STEPS_EVENT"]


def test_a_clip_outside_every_scene_is_never_inferred(world):
    lib, amb = world
    cl = clips(3)
    an = {"c0": _lion("dry grass", 0.9, event_s=0.0, items=[]), "c1": _lion("sand", 0.42, event_s=0.8), "c2": _lion("dry grass", 0.9, event_s=0.0, items=[])}   # one movement clip is no scene (needs two)
    assert not plan_sfx(cl, an, lib, amb, seed="t")["tracks"]["STEPS_EVENT"]


def test_cub_sounds_are_one_per_started_four_seconds_and_stay_inside_the_clip(world):
    lib, amb = world
    for length, expect in ((3.0, 1), (4.5, 1), (8.0, 2), (12.0, 3)):
        cl = clips(1, length=length)
        cues = [c for c in plan_sfx(cl, {"c0": desc("lion", cub=0.7)}, lib, amb, seed="t", narration=young(cl))["tracks"]["ANIMALS"] if c["cue_id"].startswith("CUB")]
        assert len(cues) == expect, (length, cues)
        assert all(0.0 <= c["start"] and c["start"] + c["duration"] <= length + 1e-6 for c in cues)


def test_the_cub_threshold_with_narration_support_is_035_and_without_it_no_cub_is_placed(world):
    lib, amb = world
    cl = clips(2, length=5.0)
    an = {"c0": desc("lion", cub=0.4), "c1": desc("lion", cub=0.3)}
    cubs = lambda **kw: [c for c in plan_sfx(cl, an, lib, amb, seed="t", **kw)["tracks"]["ANIMALS"] if c["cue_id"].startswith("CUB")]  # noqa: E731
    with_narration = cubs(narration=young(cl))
    assert with_narration and all(c["start"] < 5.0 for c in with_narration), "0.40 is enough when the narration mentions young animals; 0.30 is not"
    assert not cubs(), "no narration: no verified young-animal detector, so no cub sound"
    sure = {"c0": desc("lion", cub=0.97), "c1": desc("lion", cub=0.95)}
    assert not [c for c in plan_sfx(cl, sure, lib, amb, seed="t")["tracks"]["ANIMALS"] if c["cue_id"].startswith("CUB")], "even a very high picture score alone is not trusted"


def test_a_growl_window_too_short_for_the_analysis_is_still_found_through_the_stored_peak(world):
    lib, amb = world
    cl = clips(1, length=8.0)
    d = desc("lion", items=[])
    d.update({"snarl_max": 0.30, "snarl_t": 3.0})
    cues = [c for c in plan_sfx(cl, {"c0": d}, lib, amb)["tracks"]["ANIMALS"] if c["cue_id"].startswith("SNARL")]
    assert cues and abs(cues[0]["start"] - 2.875) < 0.01 and cues[0]["gain_db"] == -10.0
    d.update({"snarl_max": 0.2})
    assert not [c for c in plan_sfx(cl, {"c0": d}, lib, amb)["tracks"]["ANIMALS"] if c["cue_id"].startswith("SNARL")]


def test_the_persons_preferred_file_wins_its_layer_and_nothing_else_is_mixed_in(tmp_path):
    files = FILES + [f("Ambient/desert wind.mp3", 213.0, rms=-31.6), f("Ambient/Summer cricket ambient.mp3", 111.0, rms=-38.0), f("Ambient/Crickets.wav", 63.0, rms=-28.1),
                     f("Bird/Beautiful Birds.aac", 160.0, rms=-28.7)]
    ov = {"overrides": {**OV["overrides"], "Ambient/desert wind.mp3": {"confirm_groups": ["DRY_SEASON"]}, "Ambient/Crickets.wav": {"groups": ["DAYTIME", "NIGHTTIME"], "kind": "BED"},
                        "Ambient/Summer cricket ambient.mp3": {"groups": ["DAYTIME", "DRY_SEASON"], "kind": "BED", "preferred_for": ["INSECT"]},
                        "Ambient/wind grass.mp3": {"confirm_groups": ["DRY_SEASON", "GRASSLAND_SAVANNAH"], "preferred_for": ["BASE"]},
                        "Bird/Mountain Forest Birds.wav": {"confirm_groups": ["WOODLAND_BUSH"], "preferred_for": ["BIRD"]},
                        "Bird/Beautiful Birds.aac": {"confirm_groups": ["WOODLAND_BUSH"]}}}
    p = tmp_path / "o.json"
    p.write_text(json.dumps(ov), encoding="utf-8")
    lib = SfxLibrary(Path("."), files)
    amb = AmbienceIndex.build(lib, p, stats_fn=lambda q: STEADY)
    cl = clips(4, length=30.0)
    an = {c.key: desc("zebra", "GRASS", "dry grass", event_s=0.0) for c in cl}
    t = plan_sfx(cl, an, lib, amb, seed="t")["tracks"]
    assert {c["sfx"] for c in t["AMB_BASE"]} == {"Ambient/wind grass.mp3"}
    assert {c["sfx"] for c in t["AMB_INSECT"]} == {"Ambient/Summer cricket ambient.mp3"}
    assert {c["sfx"] for c in t["AMB_BIRD"]} == {"Bird/Mountain Forest Birds.wav"}
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"overrides": {"Ambient/wind grass.mp3": {"preferred_for": ["SKY"]}}}), encoding="utf-8")
    assert AmbienceIndex.build(lib, bad, stats_fn=lambda q: STEADY).warnings


def test_the_preferred_wading_file_is_used_for_water_scenes_when_it_fits(world):
    lib, amb = world
    cl = clips(3)
    an = {c.key: desc("lion", "WATER", "shallow water", [step(0, 4, surface="shallow water")], event_s=4.0) for c in cl}
    sc = plan_sfx(cl, an, lib, amb, seed="t")["tracks"]["STEPS_SCENE"]
    assert sc and {c["sfx"] for c in sc} == {"Running/Footsteps water.wav"}                       # not 'walking in water', which scores higher on its WALK label


def test_a_growl_is_kept_when_a_cub_sound_would_overlap_it(world):
    lib, amb = world
    cl = clips(1, length=8.0)
    d = desc("lion", cub=0.9, items=[{"type": "snarl", "window": [1.0, 2.5], "tier": "REVIEW", "p": 0.4}])
    cues = plan_sfx(cl, {"c0": d}, lib, amb, seed="t", narration=young(cl))["tracks"]["ANIMALS"]
    snarls = [c for c in cues if c["cue_id"].startswith("SNARL")]
    assert snarls and snarls[0]["duration"] >= 0.8
    for c in cues:
        if c is not snarls[0]:
            assert c["start"] >= snarls[0]["start"] + snarls[0]["duration"] or c["start"] + c["duration"] <= snarls[0]["start"]
