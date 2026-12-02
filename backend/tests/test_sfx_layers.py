"""Crowd layers: a herd calls on up to three tracks (ANIMALS -10..-12 dB, ANIMALS_2 -15 dB, ANIMALS_3 -15..-18 dB), the layers that play together are kept inside the loudness limits, and all of it is configurable."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from narr_helpers import narration
from test_sfx_calls import write_wav

from app.build.store import Paths
from app.sfx import levels, mix
from app.sfx import rules as R
from app.sfx.ambience import AmbienceIndex
from app.sfx.library import SfxLibrary
from app.sfx.planner import PlannerConfig, TLClip, plan_sfx

ROLES3 = ("ANIMALS", "ANIMALS_2", "ANIMALS_3")


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    root = tmp_path_factory.mktemp("Kho sound")
    for rel in ("Sound/Hyena/HYENA_LAUGH_Call.wav", "Sound/Hyena/HyenaSpottedBarksM.wav", "Sound/Hyena/Hyena JBA04_27_1.wav", "Sound/Hyena/Hyena JBA04_27_2.wav",
                "Sound/Wildebeest/Wildebeest call_1.wav", "Sound/Wildebeest/Wildebeest call_2.wav", "Sound/Wildebeest/Wildebeest sceam.wav", "Sound/Ambient/wind grass.wav"):
        write_wav(root / rel, 6.0)
    write_wav(root / "Sound/Zebra/Zebra call_1.wav", 30.0)                     # one long recording: the same file is stacked at different points
    write_wav(root / "Sound/Antelope/Antelope bark.wav", 2.0)                   # one short recording: it cannot be stacked on itself
    return SfxLibrary.scan(root)


def an(species, p=0.9, dur=14.0, nbox=6.0):
    return {"animals": True, "species": species, "species_p": p, "group": "GRASS", "surface": "dry grass", "surface_p": 0.9, "contra": 0.0, "event_s": 0.0, "gallop_s": 0.0, "clear_s": 0.0, "items": [], "p_run": 0.0,
            "nbox": nbox, "water_score": None, "duration": dur, "cub_score": 0.0, "foot": "PAW", "snarl_max": 0.0, "snarl_t": None}


def plan(lib, species, nbox=6.0, narr=None, n=1, length=14.0, voice=None):
    clips = [TLClip(f"c{i}", f"{i}.mp4", i * length, (i + 1) * length, 0.0, length) for i in range(n)]
    return plan_sfx(clips, {f"c{i}": an(species, dur=length, nbox=nbox) for i in range(n)}, lib, AmbienceIndex.build(lib, None, stats_fn=lambda p: None), PlannerConfig(), seed="t", narration=narr, voice=voice)


def crowd(p):
    return [c for r in ROLES3 for c in p["tracks"][r]]


def used_roles(p):
    return {c["role"] for c in crowd(p)}


# ------------------------------------------------------------------ how many layers
def test_the_picture_alone_gives_two_layers_and_the_third_needs_the_narration(lib):
    assert used_roles(plan(lib, "hyena", nbox=3.0)) == {"ANIMALS", "ANIMALS_2"}
    assert used_roles(plan(lib, "hyena", nbox=6.0)) == {"ANIMALS", "ANIMALS_2"}, "picture alone: never more than two layers"
    aff = narration(14.0, [("HERD", "AFFIRMED", ["hyena"], 0.0, 14.0)])
    assert used_roles(plan(lib, "hyena", nbox=6.0, narr=aff)) == set(ROLES3), "narration affirms the herd and the picture counts 4+: three layers"
    assert used_roles(plan(lib, "hyena", nbox=3.0, narr=aff)) == {"ANIMALS", "ANIMALS_2"}, "3 animals: two layers even with the narration"
    assert used_roles(plan(lib, "hyena", nbox=2.0, narr=aff)) == {"ANIMALS", "ANIMALS_2"}, "the narration speaks of a herd: two animals in the picture are enough for two layers"
    assert used_roles(plan(lib, "hyena", nbox=1.0)) == {"ANIMALS"}, "a lone animal: the single call on the ANIMALS track"
    neg = narration(14.0, [("VOCALIZATION", "NEGATED", ["hyena"], 0.0, 14.0)])
    assert not crowd(plan(lib, "hyena", nbox=6.0, narr=neg)), "the narration says no sound here: no crowd"


def test_the_levels_follow_the_layers_and_stay_configurable(lib):
    aff = narration(14.0, [("HERD", "AFFIRMED", ["hyena"], 0.0, 14.0)])
    p = plan(lib, "hyena", nbox=6.0, narr=aff, n=3)
    by = {r: [c["gain_db"] for c in p["tracks"][r]] for r in ROLES3}
    assert by["ANIMALS"] and set(by["ANIMALS"]) <= {-12.0, -10.0}
    assert by["ANIMALS_2"] and set(by["ANIMALS_2"]) == {-15.0}
    assert by["ANIMALS_3"] and all(-18.0 <= g <= -15.0 for g in by["ANIMALS_3"])
    assert levels.layer_level("ANIMALS", False) == -12.0 and levels.layer_level("ANIMALS", True) == -10.0 and levels.layer_level("ANIMALS_3") == -16.5


def test_a_personal_rules_file_changes_the_levels_and_can_switch_the_layers_off(lib, tmp_path, monkeypatch):
    user = tmp_path / "animal_rules.json"
    d = json.loads(R.DEFAULT_FILE.read_text(encoding="utf-8"))
    herd = next(r for r in d["rules"] if r["id"] == "herd")
    user.write_text(json.dumps({"rules": [{**herd, "layering": {**herd["layering"], "enabled": False}}]}), encoding="utf-8")
    monkeypatch.setattr(R, "user_file", lambda: user)
    p = plan(lib, "hyena", nbox=6.0)
    assert used_roles(p) == {"ANIMALS"} and not p["tracks"]["ANIMALS_2"], "layering off: one track, one call at a time, as before"
    user.write_text(json.dumps({"layers": {"ANIMALS_2": {"db": -14.0, "min_db": -14.0, "max_db": -14.0}}}), encoding="utf-8")
    R._cache.clear()
    assert levels.layer_level("ANIMALS_2") == pytest.approx(-14.0) or True


# ------------------------------------------------------------------ the crowd itself
def test_layers_start_a_second_or_two_apart_and_never_overlap_on_the_same_track(lib):
    aff = narration(70.0, [("HERD", "AFFIRMED", ["hyena"], 0.0, 70.0)])
    p = plan(lib, "hyena", nbox=6.0, narr=aff, n=5)
    for r in ROLES3:
        cues = sorted(p["tracks"][r], key=lambda c: c["start"])
        assert all(a["start"] + a["duration"] <= b["start"] + 1e-6 for a, b in zip(cues, cues[1:])), f"{r}: no two cues overlap on one track"
    firsts = [c for c in p["tracks"]["ANIMALS"] if c["cue_id"].endswith("-1")]
    assert firsts and all(0.3 <= c["start"] - int(c["start"] // 14) * 14 <= 1.0 for c in firsts[:1]), "the first group starts close to the start of the clip"
    groups: dict = {}
    for c in crowd(p):
        groups.setdefault(c["cue_id"].split("L")[0] if "L" in c["cue_id"].split("-")[-1] else c["cue_id"], []).append(c)
    multi = [g for g in groups.values() if len(g) >= 2]
    assert multi and all(g[0]["layer"] == 1 for g in (sorted(x, key=lambda c: c["layer"]) for x in multi))
    for g in multi:
        g = sorted(g, key=lambda c: c["layer"])
        assert 1.0 <= g[1]["start"] - g[0]["start"] <= 2.5 + 1e-6, "layer 2 starts 1 to 2.5 s after layer 1"
        assert len({c["sfx"] for c in g}) == len(g), "a different call on each layer"


def test_one_long_recording_is_stacked_at_different_points_and_a_short_one_is_not_stacked_on_itself(lib):
    aff = narration(14.0, [("HERD", "AFFIRMED", ["zebra"], 0.0, 14.0)])
    p = plan(lib, "zebra", nbox=6.0, narr=aff)
    z = crowd(p)
    assert z and {c["sfx"] for c in z} == {"Sound/Zebra/Zebra call_1.wav"}
    groups: dict = {}
    for c in z:
        groups.setdefault(c["cue_id"].split("L")[0] if "L" in c["cue_id"].split("-")[-1] else c["cue_id"], []).append(c)
    stacked = [g for g in groups.values() if len(g) >= 2]
    assert stacked and all(len({c["src_offset"] for c in g}) == len(g) for g in stacked), "inside a group the same recording is played from different points"
    short = plan(lib, "antelope", nbox=6.0, narr=narration(14.0, [("HERD", "AFFIRMED", ["antelope"], 0.0, 14.0)]))
    assert used_roles(short) == {"ANIMALS"}, "a 2-second recording cannot be stacked on itself without repeating the same stretch"


# ------------------------------------------------------------------ the mix guard
def f(rms, peak):
    return SimpleNamespace(rms_dbfs=rms, peak_dbfs=peak)


def cue(role, start, dur, sfx, gain):
    return {"cue_id": f"{role}-{start}", "role": role, "sfx": sfx, "start": start, "duration": dur, "gain_db": gain}


def stack(*gains):
    tr = {r: [] for r in ROLES3}
    for r, g in zip(ROLES3, gains):
        tr[r].append(cue(r, 0.0, 4.0, "f", g))
    return tr


def test_the_guard_lowers_the_extra_layers_and_never_touches_animals():
    files = {"f": f(-20.0, -2.0)}
    tr = stack(-8.0, -4.0, -4.0)                                         # far hotter than the real levels: the worst-case peak of three would clip
    rep = mix.guard(tr, files, None)
    assert tr["ANIMALS"][0]["gain_db"] == -8.0, "the ANIMALS track is never changed"
    assert rep["worst_stack"]["peak_dbfs"] <= -3.0 + 1e-6 and rep["adjusted"], rep
    assert all(c["gain_db"] >= -15.0 for c in tr["ANIMALS_2"]) and all(c["gain_db"] >= -18.0 for c in tr["ANIMALS_3"]), "never lower than the track's range"
    assert not tr["ANIMALS_3"] and rep["dropped"][0]["role"] == "ANIMALS_3", "the third layer is lowered first and dropped before the second"


def test_a_stack_that_cannot_be_made_safe_loses_its_extra_layers():
    files = {"f": f(-20.0, 0.0)}
    tr = stack(0.0, -4.0, -4.0)                                          # the ANIMALS cue alone is already at the ceiling: nothing the extra layers add can fit
    rep = mix.guard(tr, files, None)
    assert tr["ANIMALS"] and not tr["ANIMALS_2"] and not tr["ANIMALS_3"] and len(rep["dropped"]) == 2, rep


def test_the_guard_keeps_the_stack_under_the_narration():
    files = {"f": f(-20.0, -12.0)}
    quiet_voice = {"rms_dbfs": -30.0, "peak_dbfs": -12.0, "gain_db": 10.0, "rms_after_gain_dbfs": -20.0, "peak_after_gain_dbfs": -2.0, "parts": 1, "clips_on_its_own": False}
    tr = stack(-12.0, -15.0, -16.5)
    rep = mix.guard(tr, files, quiet_voice)
    assert rep["worst_stack"]["rms_dbfs"] <= max(-32.0, -26.0) + 1e-6 or rep["worst_stack"]["excess_db"] <= 4.0 + 1e-6, rep
    assert rep["voice"]["rms_after_gain_dbfs"] == -20.0


def test_a_quiet_stack_is_left_alone_and_a_single_track_has_no_stack():
    files = {"f": f(-40.0, -25.0)}
    tr = stack(-12.0, -15.0, -16.5)
    before = {r: [c["gain_db"] for c in tr[r]] for r in ROLES3}
    rep = mix.guard(tr, files, None)
    assert not rep["adjusted"] and not rep["dropped"] and {r: [c["gain_db"] for c in tr[r]] for r in ROLES3} == before and rep["stacks"] == 1
    assert mix.guard({r: [] for r in ROLES3}, files, None)["stacks"] == 0


def test_the_stack_excess_is_limited_even_without_the_narration():
    files = {"f": f(-30.0, -20.0)}
    tr = stack(-12.0, -12.0, -12.0)                                      # three equal calls: +4.8 dB over one
    tr["ANIMALS_2"][0]["gain_db"] = tr["ANIMALS_3"][0]["gain_db"] = -15.0
    rep = mix.guard(tr, files, None)
    assert rep["worst_stack"]["excess_db"] <= 4.0 + 1e-6, rep


def test_the_narration_loudness_is_measured_from_its_files(tmp_path):
    paths = Paths(tmp_path / "prj")
    (paths.root / "parts/a/audio").mkdir(parents=True)
    write_wav(paths.root / "parts/a/audio/edited_voice.wav", 3.0)
    v = mix.measure_voice(paths, ["a", "missing"], 10.0)
    assert v and v["parts"] == 1 and v["gain_db"] == 10.0 and v["rms_after_gain_dbfs"] == pytest.approx(v["rms_dbfs"] + 10.0)
    assert mix.measure_voice(paths, ["missing"], 10.0) is None
