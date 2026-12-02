"""Crowd beds: a long group recording on ANIMALS through a herd scene, the prominent calls on top of it on ANIMALS_2 / ANIMALS_3. Only with a fitting recording and herd evidence, never across an unrelated cut,
never the same stretch twice at the same time, never more than three tracks, and everything configurable."""
import json

import pytest
from narr_helpers import narration
from test_sfx_calls import write_wav
from test_sfx_layers import an

from app.sfx import levels
from app.sfx import rules as R
from app.sfx.ambience import AmbienceIndex
from app.sfx.animals import _drop_twins
from app.sfx.library import SfxLibrary
from app.sfx.planner import PlannerConfig, TLClip, plan_sfx

ROLES3 = ("ANIMALS", "ANIMALS_2", "ANIMALS_3")


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    root = tmp_path_factory.mktemp("Kho sound")
    for rel in ("Sound/Hyena/HYENA_LAUGH_Call.wav", "Sound/Hyena/HyenaSpottedBarksM.wav", "Sound/Hyena/Hyena JBA04_27_1.wav", "Sound/Hyena/Hyena JBA04_27_2.wav",
                "Sound/Wildebeest/Wildebeest call_1.wav", "Sound/Wildebeest/Wildebeest call_2.wav", "Sound/Wildebeest/Wildebeest sceam.wav", "Sound/Ambient/wind grass.wav"):
        write_wav(root / rel, 6.0)
    write_wav(root / "Sound/Hyena/Hyenas_Constant_Small_Pack_Barking.wav", 40.0)    # the NAME says it is a group: it can be a bed
    write_wav(root / "Sound/Zebra/Zebra call_1.wav", 30.0)                          # a long recording whose name says nothing about a group: a bed all the same (its length decides)
    write_wav(root / "Sound/Antelope/Antelope call_long.wav", 20.0)                 # shorter than bed.min_file_s and no group in the name: not a bed
    return SfxLibrary.scan(root)


def run(lib, kinds, length=14.0, gap=0.0, nbox=6.0, narr=None):
    """kinds: one species per clip, clips in a row (`gap` seconds between them)."""
    clips, an_by = [], {}
    for i, sp in enumerate(kinds):
        t = i * (length + gap)
        clips.append(TLClip(f"c{i}", f"{i}.mp4", t, t + length, 0.0, length))
        an_by[f"c{i}"] = an(sp, dur=length, nbox=nbox)
    return plan_sfx(clips, an_by, lib, AmbienceIndex.build(lib, None, stats_fn=lambda p: None), PlannerConfig(), seed="t", narration=narr)


def beds(p):
    return [c for c in p["tracks"]["ANIMALS"] if c.get("bed")]


def calls(p):
    return [c for r in ROLES3 for c in p["tracks"][r] if not c.get("bed")]


def test_a_bed_runs_through_the_scene_with_the_calls_on_top_of_it(lib):
    p = run(lib, ["hyena"] * 3)
    b = beds(p)
    assert len(b) == 1 and "Constant_Small_Pack" in b[0]["sfx"] and b[0]["role"] == "ANIMALS"
    assert b[0]["start"] < 1.0 and b[0]["start"] + b[0]["duration"] > 36.0, "the bed runs on through the touching clips (the recording is 40 s)"
    assert b[0]["gain_db"] == levels.bed_level() == -12.0
    on_top = calls(p)
    assert on_top and {c["role"] for c in on_top} <= {"ANIMALS_2", "ANIMALS_3"}, "while the bed plays, the prominent calls are on ANIMALS_2 / ANIMALS_3"
    assert all("Constant_Small_Pack" not in c["sfx"] for c in on_top), "the bed's own recording is not also used as a call"
    assert not [c for c in p["tracks"]["ANIMALS"] if not c.get("bed")]


def test_no_bed_without_a_recording_that_fits_or_for_a_single_call(lib):
    assert not beds(run(lib, ["wildebeest"] * 3)), "no group recording for wildebeest: the layered calls only"
    assert not beds(run(lib, ["antelope"] * 3)), "a 20 s recording with no group in its name is not long enough to be a bed"
    short = run(lib, ["hyena"], length=6.0)
    assert not beds(short), "a scene shorter than bed.min_run_s: no bed"
    assert not beds(run(lib, ["hyena"] * 3, nbox=1.0)), "no herd in the picture: no crowd, no bed"
    neg = narration(42.0, [("VOCALIZATION", "NEGATED", ["hyena"], 0.0, 42.0)])
    assert not beds(run(lib, ["hyena"] * 3, narr=neg)), "the narration says no sound here: no bed"


def test_the_bed_never_reaches_across_an_unrelated_cut(lib):
    p = run(lib, ["hyena", "hyena", "wildebeest", "hyena", "hyena"])
    b = sorted(beds(p), key=lambda c: c["start"])
    assert len(b) == 2, "two scenes of hyenas, split by a wildebeest clip: two beds"
    assert b[0]["start"] + b[0]["duration"] <= 28.0 + 1e-6, "the first bed stops at the end of its own scene (the clip right after is another species)"
    assert b[1]["start"] >= 42.0 - 1e-6
    gap = run(lib, ["hyena", "hyena"], gap=3.0)                         # a 3 s hole between the clips: not one scene
    g = sorted(beds(gap), key=lambda c: c["start"])
    assert len(g) == 2 and g[0]["start"] + g[0]["duration"] <= 14.0 + 1e-6 and g[1]["start"] >= 17.0, "a gap between clips ends the scene: one bed each, none across the hole"


def test_a_long_recording_is_a_bed_even_when_its_name_does_not_say_group(lib, tmp_path, monkeypatch):
    b = beds(run(lib, ["zebra"] * 3))
    assert len(b) == 1 and "Zebra call_1" in b[0]["sfx"], "a 30 s zebra recording: long enough, so it can be a bed"
    herd = next(r for r in R.load()["rules"] if r["id"] == "herd")
    user = tmp_path / "animal_rules.json"
    user.write_text(json.dumps({"rules": [{**herd, "layering": {**herd["layering"], "bed": {**herd["layering"]["bed"], "exclude": ["Zebra call_1"]}}}]}), encoding="utf-8")
    monkeypatch.setattr(R, "user_file", lambda: user)
    assert not beds(run(lib, ["zebra"] * 3)), "bed.exclude removes a recording from the candidates"
    user.write_text(json.dumps({"rules": [{**herd, "layering": {**herd["layering"], "bed": {**herd["layering"]["bed"], "min_file_s": 15.0}}}]}), encoding="utf-8")
    assert beds(run(lib, ["antelope"] * 3)), "the length that counts as long is configurable"


def test_preferred_recordings_are_used_first(tmp_path):
    root = tmp_path / "Kho sound"
    for n in (1, 2, 3):                                                             # call_1 / call_2 are preferred as a wildebeest bed, call_3 only when they are missing
        write_wav(root / f"Sound/Wildebeest/Wildebeest call_{n}.wav", 30.0)
    write_wav(root / "Sound/Ambient/wind grass.wav", 6.0)
    lib2 = SfxLibrary.scan(root)
    for kinds in (["wildebeest"] * 3, ["wildebeest"] * 5):
        b = beds(run(lib2, kinds))
        assert b and all(("call_1" in c["sfx"] or "call_2" in c["sfx"]) for c in b), "wildebeest beds come from call_1 / call_2, never call_3 while they exist"
    only3 = tmp_path / "only3"
    write_wav(only3 / "Sound/Wildebeest/Wildebeest call_3.wav", 30.0)
    write_wav(only3 / "Sound/Ambient/wind grass.wav", 6.0)
    assert any("call_3" in c["sfx"] for c in beds(run(SfxLibrary.scan(only3), ["wildebeest"] * 3))), "without call_1 / call_2 the other long recording is still used"


def test_calls_may_run_to_the_end_of_the_scene_not_only_of_the_clip(lib):
    p = run(lib, ["wildebeest"] * 3)
    ends = [c["start"] + c["duration"] for c in calls(p)]
    assert max(ends) <= 42.0 + 1e-6, "nothing runs past the scene"
    for c in calls(p):
        assert c["duration"] <= 6.0 + 1e-6, "a call keeps its own length (a short recording plays whole), a stretch of a long one is about 2.5-5 s"


def test_the_same_recording_is_never_stacked_in_step(lib):
    p = run(lib, ["zebra"] * 2)                                          # one 30 s recording, three layers: it must be other stretches / other moments
    cs = [c for r in ROLES3 for c in p["tracks"][r]]
    for i, a in enumerate(cs):
        for b in cs[i + 1:]:
            if a["sfx"] == b["sfx"] and a["start"] < b["start"] + b["duration"] and b["start"] < a["start"] + a["duration"]:
                assert abs((a["start"] - a["src_offset"]) - (b["start"] - b["src_offset"])) >= 1.0, (a["cue_id"], b["cue_id"])
    twin_a = {"cue_id": "a", "sfx": "x.wav", "start": 10.0, "duration": 4.0, "src_offset": 0.0, "role": "ANIMALS"}
    twin_b = {"cue_id": "b", "sfx": "x.wav", "start": 10.3, "duration": 4.0, "src_offset": 0.3, "role": "ANIMALS_2"}     # the same stretch, at the same time
    other = {"cue_id": "c", "sfx": "x.wav", "start": 10.5, "duration": 4.0, "src_offset": 12.0, "role": "ANIMALS_3"}      # another stretch of the recording: allowed
    rep = {"dropped": []}
    kept = _drop_twins([twin_a, twin_b, other], rep)
    assert [c["cue_id"] for c in kept] == ["a", "c"] and rep["dropped"][0]["rule"] == "layering"


def test_never_more_than_three_tracks_and_the_levels_are_configurable(lib, tmp_path, monkeypatch):
    aff = narration(42.0, [("HERD", "AFFIRMED", ["hyena"], 0.0, 42.0)])
    p = run(lib, ["hyena"] * 3, narr=aff)
    assert set(p["tracks"]) >= set(ROLES3) and not any(r in p["tracks"] for r in ("ANIMALS_4", "ANIMALS_5"))
    assert {c["role"] for c in beds(p) + calls(p)} <= set(ROLES3)
    herd = next(r for r in R.load()["rules"] if r["id"] == "herd")
    user = tmp_path / "animal_rules.json"
    user.write_text(json.dumps({"rules": [{**herd, "layering": {**herd["layering"], "bed": {**herd["layering"]["bed"], "enabled": False}}}]}), encoding="utf-8")
    monkeypatch.setattr(R, "user_file", lambda: user)
    off = run(lib, ["hyena"] * 3)
    assert not beds(off) and any(c["role"] == "ANIMALS" for c in calls(off)), "bed.enabled=false: the layered calls as before"


def test_the_guard_may_lower_a_bed_but_never_the_calls_on_the_first_track(lib):
    from app.sfx import mix
    lo, hi = levels.bed_range()
    assert (lo, hi) == (-18.0, -12.0)
    f = lambda rms, peak: type("F", (), {"rms_dbfs": rms, "peak_dbfs": peak})()
    files = {"bed.wav": f(-10.0, -1.0), "call.wav": f(-10.0, -1.0)}
    tracks = {"ANIMALS": [{"cue_id": "bed", "sfx": "bed.wav", "start": 0.0, "duration": 20.0, "gain_db": -12.0, "role": "ANIMALS", "bed": True}], "ANIMALS_2": [], "ANIMALS_3": []}
    tracks["ANIMALS_2"] = [{"cue_id": "x", "sfx": "call.wav", "start": 2.0, "duration": 4.0, "gain_db": -15.0, "role": "ANIMALS_2"}]
    voice = {"rms_after_gain_dbfs": -28.0, "peak_after_gain_dbfs": -10.0}
    rep = mix.guard(tracks, files, voice)
    assert rep["adjusted"] or rep["dropped"], "a loud stack under a quiet narration is lowered"
    assert tracks["ANIMALS"] and all(c["gain_db"] >= -18.0 for c in tracks["ANIMALS"])
