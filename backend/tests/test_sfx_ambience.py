import json
from pathlib import Path

import pytest

from app.sfx.ambience import (AmbienceConfig, AmbienceIndex, BedStats, GROUPS, Scene, gap_rows, kind_of, load_overrides, plan_ambience, role_of, to_plan_file)
from app.sfx.library import SfxFile, SfxLibrary, apply_labels
from app.sfx.ambience import plan_ambience as _plan_ambience

STEADY, PEAKY = BedStats(0.3, 6.0, 0.0), BedStats(1.4, 30.0, 0.7)


def plan_ambience(scenes, index, cuts=None, cfg=None, seed=""):
    """Most tests use name-vouched files: they run with allow_name_only. The strict default has its own tests below (_plan_ambience)."""
    return _plan_ambience(scenes, index, cuts, cfg or AmbienceConfig(allow_name_only=True), seed)


def f(rel, dur=100.0, rms=-30.0):
    x = SfxFile(rel, dur, 44100, 2, rms, rms + 12, 0.0, 0.0, "bed" if dur >= 6 else "oneshot", size=int(dur), mtime_ns=1)
    apply_labels(x, {})
    return x


def stats_for(path: Path):
    n = path.as_posix().lower()
    return PEAKY if any(w in n for w in ("roar", "call", "crash")) else STEADY


FILES = [
    f("Ambient/wind grass.mp3", 88.0), f("Ambient/desert wind.mp3", 213.0), f("Bird/Mountain Forest Birds.wav", 178.0), f("Ambient/Summer cricket ambient.mp3", 111.0),
    f("Ambient/Summer crickets.mp3", 131.0), f("Ambient/night cricket2.mp3", 115.0), f("Ambient/Water Stream.mp3", 177.0), f("Forest/River Water Stream.aac", 130.0),
    f("Ambient/Sea Waves.wav", 164.0), f("Ambient/Wave Crash Over Rocks.wav", 239.0), f("Weather/rain.wav", 180.0), f("Ambient/Frog Swam ambient.mp3", 89.0),
    f("Bird/jungle ambient.mp3", 975.0, rms=-47.6), f("Bird/Crow call.wav", 7.0), f("Lion/Lion roar_1.mp3", 3.2), f("Nhạc epic/Africa/forest song.mp3", 200.0),
    f("Running/Animal run grass_1.wav", 17.0), f("Ambient/Crickets.wav", 63.0),
]
OVERRIDES = {
    "new_group": {"SEA_COAST": "sea"},
    "overrides": {
        "Ambient/Summer crickets.mp3": {"groups": ["DAYTIME"], "kind": "BED", "status": "user_confirmed"},
        "Ambient/Summer cricket ambient.mp3": {"groups": ["DAYTIME"], "kind": "BED", "status": "user_confirmed"},
        "Ambient/Crickets.wav": {"groups": ["DAYTIME", "NIGHTTIME"], "kind": "BED", "status": "user_confirmed"},
        "Bird/jungle ambient.mp3": {"groups": ["DAYTIME"], "kind": "BED", "status": "user_confirmed"},
        "Ambient/Sea Waves.wav": {"groups": ["SEA_COAST"], "kind": "BED", "status": "user_confirmed"},
        "Ambient/Wave Crash Over Rocks.wav": {"groups": ["SEA_COAST"], "kind": "BED", "status": "user_confirmed"},
        "Ambient/Water Stream.mp3": {"groups": ["RIVER_LAKE"], "kind": "BED", "status": "user_confirmed"},
    },
}


@pytest.fixture()
def idx(tmp_path):
    ov = tmp_path / "ambience_overrides.json"
    ov.write_text(json.dumps(OVERRIDES), encoding="utf-8")
    return AmbienceIndex.build(SfxLibrary(Path("."), FILES), ov, stats_fn=stats_for)


def test_only_ambience_like_files_enter_and_music_and_footsteps_stay_out(idx):
    rels = {a.relpath for a in idx.files}
    assert "Ambient/wind grass.mp3" in rels and "Bird/Crow call.wav" in rels
    assert "Nhạc epic/Africa/forest song.mp3" not in rels and "Running/Animal run grass_1.wav" not in rels


def test_bed_versus_event(idx):
    kinds = {a.relpath: a.kind for a in idx.files}
    assert kinds["Ambient/wind grass.mp3"] == "BED" and kinds["Weather/rain.wav"] == "BED"
    assert kinds["Bird/Crow call.wav"] == "EVENT" and kinds["Ambient/Wave Crash Over Rocks.wav"] == "BED"      # the user's override wins over the name "crash"
    assert kind_of(100.0, None, "x.wav") == "MIXED" and kind_of(5.0, None, "x.wav") == "EVENT"                # no measurement: never a bed on its own


def test_override_replaces_groups_completely_and_a_file_can_belong_to_several(idx):
    by = {a.relpath: a for a in idx.files}
    assert set(by["Ambient/Sea Waves.wav"].groups) == {"SEA_COAST"}                       # not RIVER_LAKE, not DRY_SEASON
    assert set(by["Ambient/Water Stream.mp3"].groups) == {"RIVER_LAKE"}                    # not RAINY / WETLAND
    assert set(by["Ambient/Crickets.wav"].groups) == {"DAYTIME", "NIGHTTIME"}
    assert by["Bird/jungle ambient.mp3"].very_quiet and set(by["Bird/jungle ambient.mp3"].groups) == {"DAYTIME"}


def test_audio_tags_alone_never_create_a_selectable_group():
    lib = SfxLibrary(Path("."), [f("Ambient/Sea Waves.wav", 160.0)])
    i = AmbienceIndex.build(lib, None, stats_fn=lambda p: STEADY, audio_tags={"Ambient/Sea Waves.wav": {"Wind": 0.5}})
    a = i.files[0]
    assert a.groups["DRY_SEASON"].strength == 0 and not a.selectable("DRY_SEASON")        # kept for the report, never chosen
    assert a.selectable("SEA_COAST")


def test_roles(idx):
    assert role_of("Ambient/wind grass.mp3") == "WIND" and role_of("Weather/rain.wav") == "RAIN" and role_of("Ambient/Summer crickets.mp3") == "INSECT"
    assert role_of("Bird/Mountain Forest Birds.wav") == "BIRD" and role_of("Ambient/Water Stream.mp3") == "WATER"


def test_bad_override_entries_are_reported_not_used(tmp_path):
    p = tmp_path / "o.json"
    p.write_text(json.dumps({"overrides": {"a.wav": {"groups": ["MOON"]}, "b.wav": {"kind": "LOUD"}, "c.wav": 5}}), encoding="utf-8")
    ov, warn = load_overrides(p)
    assert ov == {} and len(warn) == 3


def day_scene(a, b, **k):
    d = dict(start=a, end=b, time_of_day="DAY", habitat="GRASSLAND", season="DRY", water=None)
    d.update(k)
    return Scene(**d)


def test_day_grassland_gets_wind_insects_and_birds_at_the_fixed_levels(idx):
    plan = plan_ambience([day_scene(0, 60)], idx, cuts=[0, 20, 40, 60], seed="s")
    L = plan["layers"]
    assert L["BASE"] and {c["sfx"] for c in L["BASE"]} <= {"Ambient/desert wind.mp3", "Ambient/wind grass.mp3"} and all(c["gain_db"] == -20.0 for c in L["BASE"])
    assert L["INSECT"] and all(c["gain_db"] == -20.0 for c in L["INSECT"]) and all("cricket" in c["sfx"].lower() for c in L["INSECT"])
    assert L["BIRD"] and all(c["gain_db"] == -15.0 for c in L["BIRD"])
    assert not L["WATER"] and any(s["layer"] == "WATER" and "no water" in s["why"] for s in plan["skipped"])


def test_water_layer_picks_river_or_sea_and_never_the_other(idx):
    river = plan_ambience([day_scene(0, 30, water="RIVER")], idx)["layers"]["WATER"]
    sea = plan_ambience([day_scene(0, 30, water="SEA")], idx)["layers"]["WATER"]
    assert {c["sfx"] for c in river} <= {"Ambient/Water Stream.mp3"} | {"Forest/River Water Stream.aac"}
    assert {c["sfx"] for c in sea} <= {"Ambient/Sea Waves.wav", "Ambient/Wave Crash Over Rocks.wav"} and sea
    assert all(c["gain_db"] == -20.0 for c in river + sea)


def test_unknown_time_of_day_skips_the_day_night_layers_and_says_why(idx):
    plan = plan_ambience([day_scene(0, 30, time_of_day=None)], idx)
    assert not plan["layers"]["INSECT"] and not plan["layers"]["BIRD"] and plan["layers"]["BASE"]
    assert {s["why"] for s in plan["skipped"] if s["layer"] in ("INSECT", "BIRD")} == {"time of day unknown"}
    assumed = plan_ambience([day_scene(0, 30, time_of_day=None)], idx, cfg=AmbienceConfig(assume_daytime=True))
    assert assumed["layers"]["INSECT"] and assumed["layers"]["BIRD"]


def test_night_uses_night_beds_and_no_birds(idx):
    plan = plan_ambience([day_scene(0, 60, time_of_day="NIGHT")], idx)
    assert plan["layers"]["INSECT"] and all(c["group"] == "NIGHTTIME" for c in plan["layers"]["INSECT"])
    assert not plan["layers"]["BIRD"]


def test_a_missing_group_is_a_gap_not_a_wrong_stand_in(idx):
    plan = plan_ambience([day_scene(0, 30, season=None, habitat="WETLAND")], idx)            # no WETLAND bed except the frog bed, which is a night / bird-role file
    base = plan["layers"]["BASE"]
    assert all(c["group"] == "WETLAND" for c in base)
    lonely = AmbienceIndex.build(SfxLibrary(Path("."), [f("Ambient/Summer crickets.mp3", 130.0)]), None, stats_fn=lambda p: STEADY)
    p2 = plan_ambience([day_scene(0, 30)], lonely)
    assert not p2["layers"]["BASE"] and p2["gaps"] and any("GRASSLAND_SAVANNAH" in g["need"] for g in p2["gaps"])


def test_events_are_never_used_as_beds(idx):
    plan = plan_ambience([day_scene(0, 120)], idx, cuts=[0, 60, 120])
    used = {c["sfx"] for ls in plan["layers"].values() for c in ls}
    assert not used & {"Bird/Crow call.wav", "Lion/Lion roar_1.mp3"}


def test_pieces_cover_the_stretch_without_holes_and_seams_follow_cuts(idx):
    cuts = [0.0, 70.0, 140.0, 210.0, 267.0]
    plan = plan_ambience([day_scene(0, 267)], idx, cuts=cuts, seed="film")
    for layer, cues in plan["layers"].items():
        if not cues:
            continue
        cues = sorted(cues, key=lambda c: c["start"])
        assert cues[0]["start"] == pytest.approx(0.0) and cues[-1]["start"] + cues[-1]["duration"] == pytest.approx(267.0, abs=0.01)
        for a, b in zip(cues, cues[1:]):
            assert b["start"] == pytest.approx(a["start"] + a["duration"], abs=0.002)
    birds = sorted(plan["layers"]["BIRD"], key=lambda c: c["start"])
    assert len(birds) >= 2 and any(abs(c["start"] - 140.0) < 1e-6 for c in birds[1:])          # the joint between two pieces of the bird bed sits on the nearest picture cut (140 s)


def test_consecutive_scenes_with_the_same_choice_become_one_stretch(idx):
    plan = plan_ambience([day_scene(0, 20), day_scene(20.1, 40), day_scene(40.1, 60, season="RAINY")], idx)
    bases = sorted(plan["layers"]["BASE"], key=lambda c: c["start"])
    assert bases[0]["group"] != "RAINY_SEASON" and bases[0]["start"] == 0 and bases[0]["start"] + bases[0]["duration"] == pytest.approx(40.0, abs=0.01)
    assert bases[-1]["group"] == "RAINY_SEASON"


def test_deterministic_and_a_quiet_bed_is_flagged(idx):
    a = plan_ambience([day_scene(0, 90)], idx, seed="x")
    b = plan_ambience([day_scene(0, 90)], idx, seed="x")
    assert a == b
    quiet = [c for ls in a["layers"].values() for c in ls if "jungle" in c["sfx"]]
    assert all("VERY QUIET" in c["note"] for c in quiet)


def test_coverage_and_gap_rows_list_what_the_library_lacks(idx):
    cov = {r["group"]: r for r in idx.coverage()}
    assert set(cov) == set(GROUPS)
    assert cov["SEA_COAST"]["beds"] == 2 and cov["DAYTIME"]["confirmed_beds"] >= 3
    gaps = {g["group"]: g for g in gap_rows(idx)}
    assert "WETLAND" in gaps or cov["WETLAND"]["status"] == "OK"
    assert all(g["envato_search"].startswith("https://elements.envato.com/") for g in gaps.values())


def test_plan_file_format_matches_the_premiere_tool(idx):
    cues = plan_ambience([day_scene(0, 30, water="RIVER")], idx)["layers"]["WATER"]
    pf = to_plan_file(cues, Path("C:/lib/Sound"), {"sequence_id": "x"})
    c = pf["cues"][0]
    assert c["sfx"].startswith("C:/lib/Sound/") and {"cue_id", "start", "duration", "src_offset", "gain_db", "note"} <= set(c) and "layer" not in c


def test_stats_are_cached_and_reused(tmp_path):
    calls = []

    def fn(p):
        calls.append(p)
        return STEADY

    lib = SfxLibrary(Path("."), [f("Ambient/wind grass.mp3", 90.0)])
    cache = tmp_path / "stats.json"
    AmbienceIndex.build(lib, None, stats_cache=cache, stats_fn=fn)
    AmbienceIndex.build(lib, None, stats_cache=cache, stats_fn=fn)
    assert len(calls) == 1


def test_a_user_confirmed_bed_is_preferred_and_rotation_stays_within_equally_good_files(tmp_path):
    files = [f("Ambient/Water Stream.mp3", 177.0), f("Ambient/waterfall.wav", 180.0), f("Ambient/river ambient.wav", 115.0)]
    ov = tmp_path / "o.json"
    ov.write_text(json.dumps({"overrides": {"Ambient/Water Stream.mp3": {"groups": ["RIVER_LAKE"], "kind": "BED"}}}), encoding="utf-8")
    i = AmbienceIndex.build(SfxLibrary(Path("."), files), ov, stats_fn=lambda p: STEADY)
    cues = plan_ambience([day_scene(0, 400, water="RIVER")], i, cuts=[0, 100, 200, 300, 400])["layers"]["WATER"]
    assert cues and {c["sfx"] for c in cues} == {"Ambient/Water Stream.mp3"}              # the confirmed file only, the louder waterfall is not mixed in


def test_a_very_quiet_bed_is_chosen_only_when_nothing_else_fits(idx):
    assert idx.beds("DAYTIME", "BIRD")[0].relpath != "Bird/jungle ambient.mp3" and idx.beds("DAYTIME", "BIRD")[-1].relpath == "Bird/jungle ambient.mp3"


def test_scenes_known_to_have_no_birds_get_no_bird_bed(idx):
    plan = plan_ambience([day_scene(0, 60, birds=False)], idx)
    assert not plan["layers"]["BIRD"] and any(s["why"] == "scene marked without birds" for s in plan["skipped"])


def test_groups_resting_on_name_evidence_only_are_reported_as_unconfirmed(idx):
    cov = {r["group"]: r["status"] for r in idx.coverage()}
    assert cov["DAYTIME"] == "CONFIRMED_NOT_LISTENED" and cov["SEA_COAST"] == "CONFIRMED_NOT_LISTENED" and cov["DRY_SEASON"] == "UNCONFIRMED" and cov["RAINY_SEASON"] == "THIN"
    assert {g["group"] for g in gap_rows(idx)} >= {"DRY_SEASON", "RAINY_SEASON"} and "DAYTIME" not in {g["group"] for g in gap_rows(idx)}


# ---------------------------------------------------------------------------------------------- step 2b: evidence, overrides, independent axes
def build(files, overrides=None, tmp=None):
    ov = None
    if overrides is not None:
        ov = tmp / "o.json"
        ov.write_text(json.dumps({"overrides": overrides}), encoding="utf-8")
    return AmbienceIndex.build(SfxLibrary(Path("."), files), ov, stats_fn=lambda p: STEADY)


def test_a_folder_name_is_never_evidence_for_an_environment(tmp_path):
    i = build([f("Forest/Felix Blume - Livestock - Donkeys Braying Horses Lips Flapping.aac", 100.0), f("Forest/River Water Stream.aac", 130.0), f("Tree/Rustle.mp3", 60.0)])
    by = {a.relpath: a for a in i.files}
    assert by["Forest/Felix Blume - Livestock - Donkeys Braying Horses Lips Flapping.aac"].groups == {}          # 'Forest' folder: no WOODLAND_BUSH
    assert "WOODLAND_BUSH" not in by["Forest/River Water Stream.aac"].groups and "RIVER_LAKE" in by["Forest/River Water Stream.aac"].groups
    assert "WOODLAND_BUSH" not in by["Tree/Rustle.mp3"].groups


def test_mountain_wind_is_wind_not_a_bird_and_a_mountain_bird_still_is():
    mw = "Dirt/Tone Glow Libraries - Mountain Wind - Strong Wind Rushing Through Dead Winter Grass.wav"
    assert role_of(mw) == "WIND" and role_of("Bird/Mountain Forest Birds.wav") == "BIRD"
    from app.sfx.levels import ambience_level
    assert ambience_level(mw)[1] == "FALLBACK" and ambience_level("Bird/Mountain Forest Birds.wav")[:2] == (-15.0, "MOUNTAIN_BIRD")
    assert role_of("Ambient/Ivo Vicic - Winter Textures - Harsh Wind Blowing Storm.wav") == "WIND"                     # 'storm' alone is not rain
    assert role_of("Forest/refocus - Cow bells ringing on the mountain .aac") != "BIRD"


def test_override_verbs_confirm_deny_pending_and_priority_over_the_name(tmp_path):
    files = [f("Ambient/desert wind.mp3", 200.0), f("Ambient/Underwater Bubbles.wav", 180.0), f("Ambient/Harsh Wind Storm.wav", 100.0), f("Ambient/wind grass.mp3", 90.0)]
    i = build(files, {
        "Ambient/desert wind.mp3": {"confirm_groups": ["DRY_SEASON", "GRASSLAND_SAVANNAH"], "heard": False},
        "Ambient/Underwater Bubbles.wav": {"deny_groups": ["WETLAND", "RIVER_LAKE"]},
        "Ambient/Harsh Wind Storm.wav": {"pending_groups": ["RAINY_SEASON"], "deny_groups": ["DRY_SEASON"]},
        "Ambient/wind grass.mp3": {"deny_groups": ["DRY_SEASON"]},                                              # the name says dry; the user says no: the user wins
    }, tmp_path)
    by = {a.relpath: a for a in i.files}
    assert set(by["Ambient/desert wind.mp3"].environments) == {"DRY_SEASON", "GRASSLAND_SAVANNAH"} and by["Ambient/desert wind.mp3"].groups["DRY_SEASON"].user_confirmed
    assert "WETLAND" not in by["Ambient/Underwater Bubbles.wav"].groups
    assert "DRY_SEASON" not in by["Ambient/wind grass.mp3"].groups and not [f for f in i.beds("DRY_SEASON") if f.relpath == "Ambient/wind grass.mp3"]
    pend = by["Ambient/Harsh Wind Storm.wav"].groups["RAINY_SEASON"]
    assert pend.pending and not by["Ambient/Harsh Wind Storm.wav"].selectable("RAINY_SEASON") and i.beds("RAINY_SEASON") == []


def test_kind_override_takes_a_file_out_of_the_beds_but_keeps_its_groups(tmp_path):
    i = build([f("Ambient/rain storm ambience thunders.wav", 35.0), f("Weather/rain.wav", 180.0)], {"Ambient/rain storm ambience thunders.wav": {"kind": "MIXED"}}, tmp_path)
    by = {a.relpath: a for a in i.files}
    assert by["Ambient/rain storm ambience thunders.wav"].kind == "MIXED" and "RAINY_SEASON" in by["Ambient/rain storm ambience thunders.wav"].groups
    assert [a.relpath for a in i.beds("RAINY_SEASON")] == ["Weather/rain.wav"]


def test_environment_time_and_kind_are_independent_axes(tmp_path):
    i = build([f("Ambient/Summer crickets.mp3", 131.0), f("Ambient/night cricket2.mp3", 115.0)], {
        "Ambient/Summer crickets.mp3": {"groups": ["DAYTIME", "DRY_SEASON"], "kind": "BED"}}, tmp_path)
    by = {a.relpath: a for a in i.files}
    day = by["Ambient/Summer crickets.mp3"]
    assert day.times == ["DAY"] and day.environments == ["DRY_SEASON"] and day.kind == "BED"
    night = by["Ambient/night cricket2.mp3"]
    assert night.times == ["NIGHT"] and night.environments == []                                              # a night bed does not imply any environment
    plan = plan_ambience([Scene(0, 60, "DAY", "GRASSLAND", "DRY", None)], i)["layers"]["INSECT"]
    assert plan and all(c["sfx"] == "Ambient/Summer crickets.mp3" for c in plan)                              # day insect layer: time axis only


def test_decisions_made_from_names_are_never_counted_as_listened(tmp_path):
    i = build([f("Ambient/desert wind.mp3", 200.0), f("Weather/rain.wav", 180.0), f("Ambient/Harsh Wind Storm.wav", 100.0), f("Bird/sparrows forest.wav", 90.0)], {
        "Ambient/desert wind.mp3": {"confirm_groups": ["DRY_SEASON"]},
        "Weather/rain.wav": {"confirm_groups": ["RAINY_SEASON"], "heard": True},
        "Ambient/Harsh Wind Storm.wav": {"pending_groups": ["RAINY_SEASON"]},
    }, tmp_path)
    rows = {(r["relpath"], r["group"]): r["reasons"] for r in i.review_list()}
    assert any("NOT LISTENED" in x for x in rows[("Ambient/desert wind.mp3", "DRY_SEASON")])
    assert ("Weather/rain.wav", "RAINY_SEASON") not in rows                                                      # only this one was heard
    assert any("PENDING" in x for x in rows[("Ambient/Harsh Wind Storm.wav", "RAINY_SEASON")])
    assert any("NAME ONLY" in x for x in rows[("Bird/sparrows forest.wav", "WOODLAND_BUSH")])
    cov = {r["group"]: r for r in i.coverage()}
    assert cov["DRY_SEASON"]["confirmed_beds"] == 1 and cov["DRY_SEASON"]["heard_beds"] == 0 and cov["RAINY_SEASON"]["heard_beds"] == 1


def test_a_file_in_several_groups_has_one_base_classification(tmp_path):
    i = build([f("Ambient/wind grass.mp3", 90.0)], {"Ambient/wind grass.mp3": {"confirm_groups": ["DRY_SEASON", "GRASSLAND_SAVANNAH"]}}, tmp_path)
    a = i.files[0]
    assert len(i.files) == 1 and a.kind == "BED" and a.role == "WIND" and set(a.environments) == {"DRY_SEASON", "GRASSLAND_SAVANNAH"}
    assert [x.relpath for x in i.beds("DRY_SEASON")] == [x.relpath for x in i.beds("GRASSLAND_SAVANNAH")] == ["Ambient/wind grass.mp3"]


def test_strict_default_places_only_beds_the_person_confirmed_and_reports_the_rest_as_gaps(tmp_path):
    files = [f("Ambient/desert wind.mp3", 200.0), f("Ambient/wind grass.mp3", 90.0), f("Ambient/Summer crickets.mp3", 131.0)]
    i = build(files, {"Ambient/desert wind.mp3": {"confirm_groups": ["DRY_SEASON"]}}, tmp_path)
    sc = [day_scene(0, 60, time_of_day="DAY")]
    strict = _plan_ambience(sc, i, cuts=[0, 60])
    assert {c["sfx"] for c in strict["layers"]["BASE"]} == {"Ambient/desert wind.mp3"}                    # 'wind grass' is name-only: not chosen
    assert not strict["layers"]["INSECT"] and any("DAYTIME" in g["need"] for g in strict["gaps"])        # crickets: name-only too
    loose = _plan_ambience(sc, i, cuts=[0, 60], cfg=AmbienceConfig(allow_name_only=True))
    assert loose["layers"]["INSECT"]


def test_an_audible_option_wins_over_an_option_that_has_only_a_very_quiet_bed(tmp_path):
    files = [f("Bird/jungle ambient.mp3", 900.0, rms=-47.6), f("Bird/Mountain Forest Birds.wav", 178.0)]
    i = build(files, {"Bird/jungle ambient.mp3": {"groups": ["DAYTIME"], "kind": "BED"}, "Bird/Mountain Forest Birds.wav": {"confirm_groups": ["WOODLAND_BUSH"]}}, tmp_path)
    birds = _plan_ambience([day_scene(0, 60)], i, cuts=[0, 60])["layers"]["BIRD"]
    assert birds and all(c["sfx"] == "Bird/Mountain Forest Birds.wav" for c in birds)                      # not the -47.6 dBFS jungle file


def test_a_confirmed_group_keeps_its_name_based_other_groups_as_unconfirmed(tmp_path):
    i = build([f("Bird/Mountain Forest Birds.wav", 178.0)], {"Bird/Mountain Forest Birds.wav": {"confirm_groups": ["GRASSLAND_SAVANNAH"]}}, tmp_path)
    g = i.files[0].groups
    assert g["GRASSLAND_SAVANNAH"].user_confirmed and not g["WOODLAND_BUSH"].user_confirmed and not g["DAYTIME"].user_confirmed
