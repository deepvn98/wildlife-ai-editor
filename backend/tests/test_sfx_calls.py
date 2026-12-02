"""Animal calls exist for every species that has a sound folder in the library (not only the buffalo): name filters, confidence, spacing, level, and no borrowing across species."""
import math
import struct
import wave
from pathlib import Path

import pytest

from app.sfx.ambience import AmbienceIndex
from app.sfx import rules as R
from app.sfx.library import SfxLibrary
from app.sfx.planner import PlannerConfig, TLClip, plan_sfx


def write_wav(path: Path, seconds: float = 4.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(8000 * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 200 * i / 8000))) for i in range(n)))


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    root = tmp_path_factory.mktemp("Kho sound")
    for rel in ("Sound/Hyena/HYENA_LAUGH_Call.wav", "Sound/Hyena/HyenaSpottedBarksM.wav", "Sound/Hyena/Hyena_Feeding_Sloppy_Eating.wav", "Sound/Elephant/Elephant Trumpeting.wav",
                "Sound/Elephant/Elephant_Drinking_Water.wav", "Sound/Buffalo/buffalo cow4.wav", "Sound/Buffalo/buffalo cow9.wav", "Sound/Buffalo/Buffalo breath_1.wav", "Sound/Wildebeest/Wildebeest call_1.wav", "Sound/Wildebeest/Wildebeest call_2.wav", "Sound/Lion/Lion roar_1.wav", "Sound/Lion/Lion fight_1.wav", "Sound/Lion/Lion eat.wav", "Sound/Running/Animal run grass_1.wav",
                "Sound/Ambient/wind grass.wav"):
        write_wav(root / rel)
    return SfxLibrary.scan(root)


def an(species, p=0.9, dur=8.0, nbox=1.0):
    return {"animals": True, "species": species, "species_p": p, "group": "GRASS", "surface": "dry grass", "surface_p": 0.9, "contra": 0.0, "event_s": 0.0, "gallop_s": 0.0, "clear_s": 0.0,
            "items": [], "p_run": 0.0, "nbox": nbox, "water_score": None, "duration": dur, "cub_score": 0.0, "foot": "PAW"}


def plan_for(lib, species_list, p=0.9, gap=8.0, nbox=1.0):
    clips = [TLClip(f"c{i}", f"{i}.mp4", i * gap, (i + 1) * gap, 0.0, gap) for i in range(len(species_list))]
    an_ = {f"c{i}": an(s, p, gap, nbox) for i, s in enumerate(species_list)}
    return plan_sfx(clips, an_, lib, AmbienceIndex.build(lib, None, stats_fn=lambda q: None), PlannerConfig(), seed="t")


def test_each_species_uses_only_its_own_calls_and_not_the_eating_or_drinking_files(lib):
    call_files = lambda sp: sorted(R.files_for(lib.files, sp))  # noqa: E731
    names = lambda sp: {r.split("/")[-1] for r in call_files(sp)}  # noqa: E731
    assert names("hyena") == {"HYENA_LAUGH_Call.wav", "HyenaSpottedBarksM.wav"}
    assert names("elephant") == {"Elephant Trumpeting.wav"}
    assert names("lion") == {"Lion roar_1.wav"}, "fight, eat and snarl files are not calls"
    assert names("giraffe") == set() and R.is_loud("Lion/Lion roar_1.wav") and not R.is_loud("Hyena/HYENA_LAUGH_Call.wav")


def test_the_event_of_a_file_comes_from_its_name_and_only_vocalizations_are_placed(lib):
    ev = {f.relpath.split("/")[-1]: f.event for f in lib.files}
    assert ev["HYENA_LAUGH_Call.wav"] == "VOCALIZATION" and ev["Hyena_Feeding_Sloppy_Eating.wav"] == "FEEDING" and ev["Lion fight_1.wav"] == "CONTACT"
    assert ev["Elephant_Drinking_Water.wav"] == "OTHER" and ev["Animal run grass_1.wav"] == "FOOTSTEPS" and ev["wind grass.wav"] == "AMBIENCE"
    plan = plan_for(lib, ["hyena"], gap=12.0, nbox=5.0)
    assert not any("Feeding" in c["sfx"] or "fight" in c["sfx"] for c in plan["tracks"]["ANIMALS"]), "feeding and contact sounds are never placed automatically"


def test_a_new_species_and_its_files_work_through_data_only(tmp_path, monkeypatch):
    root = tmp_path / "Kho"
    for rel in ("Sound/Okapi/Okapi call_1.wav", "Sound/Okapi/Okapi call_2.wav", "Sound/Okapi/Okapi eating.wav", "Sound/Ambient/wind grass.wav"):
        write_wav(root / rel)
    user = tmp_path / "animal_rules.json"
    user.write_text('{"species_folders": {"okapi": "okapi"}}', encoding="utf-8")
    monkeypatch.setattr(R, "user_file", lambda: user)
    lib2 = SfxLibrary.scan(root)
    assert {f.relpath.split("/")[-1]: f.event for f in lib2.files if f.species == "okapi"} == {"Okapi call_1.wav": "VOCALIZATION", "Okapi call_2.wav": "VOCALIZATION", "Okapi eating.wav": "FEEDING"}
    plan = plan_for(lib2, ["okapi"])      # the planner code was not touched: the species comes from the analysis, the files from the index
    assert [c for c in plan["tracks"]["ANIMALS"] if c["cue_id"].startswith("CALL-okapi")]


def test_a_hyena_clip_gets_a_hyena_call_at_the_animal_level(lib):
    plan = plan_for(lib, ["hyena"])
    cue = next(c for c in plan["tracks"]["ANIMALS"] if c["cue_id"].startswith("CALL-hyena"))
    assert cue["sfx"].split("/")[-1] in {"HYENA_LAUGH_Call.wav", "HyenaSpottedBarksM.wav"} and -15.0 <= cue["gain_db"] <= -10.0 and cue["tier"] == "REVIEW"
    assert 0 < cue["start"] < 8.0 and cue["duration"] > 0.8


def test_every_species_with_a_folder_gets_calls_and_one_without_gets_a_note(lib):
    plan = plan_for(lib, ["hyena", "elephant", "giraffe"])
    got = {c["cue_id"].split("-")[1] for c in plan["tracks"]["ANIMALS"] if c["cue_id"].startswith("CALL-")}
    assert got == {"hyena", "elephant"}
    assert any("giraffe" in n for n in plan["notes"]), "a species with no call files is reported, never given another species' sound"


def test_an_unsure_species_gets_no_call_and_calls_keep_their_distance(lib):
    assert not [c for c in plan_for(lib, ["hyena"], p=0.65)["tracks"]["ANIMALS"] if c["cue_id"].startswith("CALL-")]
    plan = plan_for(lib, ["hyena", "hyena", "hyena", "hyena"], gap=3.5)           # four short clips, 3.5 s apart: the 10 s spacing allows one or two calls
    calls = [c for c in plan["tracks"]["ANIMALS"] if c["cue_id"].startswith("CALL-hyena")]
    assert 1 <= len(calls) <= 2 and all(b["start"] - a["start"] >= 10.0 - 1e-6 for a, b in zip(calls, calls[1:]))


def animals_of(p):
    return [c for r in ("ANIMALS", "ANIMALS_2", "ANIMALS_3") for c in p["tracks"][r]]


def test_a_herd_gets_a_crowd_on_several_tracks_a_lone_animal_one_call(lib):
    lone = [c for c in animals_of(plan_for(lib, ["wildebeest"], gap=12.0, nbox=1.0)) if "wildebeest" in c["cue_id"]]
    herd = [c for c in animals_of(plan_for(lib, ["wildebeest"], gap=12.0, nbox=6.0)) if "wildebeest" in c["cue_id"]]
    assert len(lone) == 1 and lone[0]["role"] == "ANIMALS"
    assert len(herd) >= 2 and all(c["cue_id"].startswith("HERD-") for c in herd) and {c["role"] for c in herd} >= {"ANIMALS", "ANIMALS_2"}, "the picture shows a herd: two layers"
    assert len({c["sfx"] for c in herd}) >= 2, "a different call on each layer"
    assert all(-18.0 <= c["gain_db"] <= -10.0 for c in herd)


def test_a_buffalo_herd_calls_with_the_cow_files_and_the_lone_buffalo_rule_is_unchanged(lib):
    herd = [c for c in animals_of(plan_for(lib, ["buffalo"], gap=12.0, nbox=5.0)) if "buffalo" in c["cue_id"].lower()]
    assert len(herd) >= 2 and all("buffalo cow" in c["sfx"] for c in herd)
    lone = [c for c in animals_of(plan_for(lib, ["buffalo"], gap=12.0, nbox=1.0)) if c["cue_id"].startswith("BUF-")]
    assert len(lone) == 1, "one lone buffalo: the approved single call"


def test_a_pack_of_hyenas_calls_more_than_one_hyena(lib):
    assert len([c for c in animals_of(plan_for(lib, ["hyena"], gap=12.0, nbox=5.0)) if c["cue_id"].startswith("HERD-hyena")]) >= 2
    assert len([c for c in animals_of(plan_for(lib, ["hyena"], gap=12.0, nbox=1.0)) if c["cue_id"].startswith("CALL-hyena")]) == 1


def test_the_persons_override_can_relabel_the_event_of_a_file(tmp_path):
    root = tmp_path / "Kho"
    for rel in ("Sound/Hyena/Hyena JBA04_27_1.wav", "Sound/Hyena/HYENA_LAUGH_Call.wav"):
        write_wav(root / rel)
    ov = tmp_path / "sfx_overrides.json"
    ov.write_text('{"Hyena/Hyena JBA04_27_1.wav": {"event": "OTHER"}}', encoding="utf-8")
    lib2 = SfxLibrary.scan(root, overrides_path=ov)
    ev = {f.relpath.split("/")[-1]: f.event for f in lib2.files}
    assert ev == {"Hyena JBA04_27_1.wav": "OTHER", "HYENA_LAUGH_Call.wav": "VOCALIZATION"}
