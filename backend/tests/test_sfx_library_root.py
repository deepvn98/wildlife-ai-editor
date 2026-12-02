"""The SFX library is ONE folder picked by the person; every sub-folder is used, music folders are skipped, and nothing that names a file depends on the folder level that was picked."""
import json
import math
import struct
import wave
from pathlib import Path

import pytest

from app.sfx import paths as P
from app.sfx.ambience import AmbienceIndex
from app.sfx.library import SfxLibrary
from app.sfx.planner import PlannerConfig, TLClip, plan_sfx
from app.sfx.policy import Event, plan_events


def write_wav(path: Path, seconds: float = 25.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(8000 * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(6000 * (0.6 + 0.4 * math.sin(i / 700.0)) * math.sin(2 * math.pi * 200 * i / 8000))) for i in range(n)))


@pytest.fixture(scope="module")
def kho(tmp_path_factory):
    root = tmp_path_factory.mktemp("Kho sound")
    for rel in ("Sound/Running/Animal run grass_1.wav", "Sound/Running/Animal run grass_2.wav", "Sound/Wildebeest/Herd walk grass_1.wav", "Sound/Ambient/wind grass.wav",
                "Sound/Buffalo/buffalo cow9.wav", "Sound/Cubs/LionCubRoar_NhanA_03.wav", "Nhạc epic/Africa/forest song.wav", "Music/theme.wav"):
        write_wav(root / rel, 3.0 if "cow9" in rel or "Cub" in rel else 25.0)
    return root


def test_path_helpers_match_the_tail_whichever_folder_was_picked():
    assert P.tails("a/b/c.wav") == ["a/b/c.wav", "b/c.wav", "c.wav"]
    assert P.matches("Sound/Running/Animal run grass_1.wav", "Running/Animal run grass_1.wav") and P.matches("running/animal run grass_1.WAV", "Running/Animal run grass_1.wav")
    assert not P.matches("Sound/Running/Animal run grass_10.wav", "Running/Animal run grass_1.wav") and not P.matches("MyRunning/Animal run grass_1.wav", "Running/Animal run grass_1.wav")
    assert P.lookup({"Ambient/wind grass.mp3": 1}, "Sound/Ambient/wind grass.mp3") == 1 and P.lookup({"Ambient/wind grass.mp3": 1}, "Ambient/wind grass.mp3") == 1
    assert P.lookup({"ambient/WIND grass.mp3": 2}, "Sound/Ambient/wind grass.mp3") == 2 and P.lookup({"x.wav": 1}, "Sound/y.wav") is None
    assert P.tail_startswith("Sound/Buffalo/buffalo cow9.wav", "buffalo/buffalo cow") and P.in_any_folder("Sound/Cubs/x.wav", ("cubs",))
    assert P.is_music("Nhạc epic/Africa/x.wav") and P.is_music("Sound/Music/x.wav") and not P.is_music("Sound/Ambient/wind grass.wav")


def test_picking_the_parent_folder_uses_every_sub_folder_and_skips_the_music_ones(kho):
    lib = SfxLibrary.scan(kho)
    rels = {f.relpath for f in lib.files}
    assert "Sound/Ambient/wind grass.wav" in rels and "Sound/Running/Animal run grass_1.wav" in rels and "Sound/Buffalo/buffalo cow9.wav" in rels
    assert not [r for r in rels if "Nhạc" in r or r.startswith("Music/")]                      # music folders are never scanned
    inner = SfxLibrary.scan(kho / "Sound")
    assert "Ambient/wind grass.wav" in {f.relpath for f in inner.files} and len(inner.files) == len(lib.files)     # the same files, one level up


@pytest.mark.parametrize("level", ["parent", "inner"])
def test_the_persons_override_files_work_at_either_folder_level(kho, tmp_path, level):
    lib = SfxLibrary.scan(kho if level == "parent" else kho / "Sound")
    ov = tmp_path / "o.json"
    ov.write_text(json.dumps({"overrides": {"Ambient/wind grass.wav": {"confirm_groups": ["DRY_SEASON"], "preferred_for": ["BASE"]}}}), encoding="utf-8")
    amb = AmbienceIndex.build(lib, ov, stats_fn=lambda p: __import__("app.sfx.ambience", fromlist=["BedStats"]).BedStats(0.3, 6.0, 0.0))
    f = next(a for a in amb.files if a.relpath.endswith("Ambient/wind grass.wav"))
    assert f.groups["DRY_SEASON"].user_confirmed and "BASE" in f.preferred_for


@pytest.mark.parametrize("level", ["parent", "inner"])
def test_the_pawed_stand_in_files_are_found_at_either_folder_level(kho, level):
    lib = SfxLibrary.scan(kho if level == "parent" else kho / "Sound")
    ev = Event("footsteps", 0.0, 6.0, "CLEAR", "dry grass", 0.9, "lion", 0.9, False)
    plan = plan_events([ev], lib, seed="t")
    assert plan.cues and all(P.matches(c.sfx, "Running/Animal run grass_1.wav") or P.matches(c.sfx, "Running/Animal run grass_2.wav") for c in plan.cues)


def test_animal_call_folders_are_found_at_either_folder_level(kho):
    lib = SfxLibrary.scan(kho)
    clips = [TLClip("c0", "a.mp4", 0.0, 8.0, 0.0, 8.0), TLClip("c1", "b.mp4", 8.0, 16.0, 0.0, 8.0)]
    base = {"animals": True, "species_p": 0.9, "group": "GRASS", "surface": "dry grass", "surface_p": 0.9, "contra": 0.0, "event_s": 0.0, "gallop_s": 0.0, "clear_s": 0.0, "items": [], "p_run": 0.0,
            "nbox": 1.0, "water_score": None, "duration": 8.0}
    an = {"c0": {**base, "species": "buffalo", "foot": "HOOF", "cub_score": 0.0}, "c1": {**base, "species": "lion", "foot": "PAW", "cub_score": 0.9}}
    from narr_helpers import narration

    plan = plan_sfx(clips, an, lib, AmbienceIndex.build(lib, None, stats_fn=lambda p: None), PlannerConfig(), seed="t", narration=narration(16.0, [("YOUNG", "AFFIRMED", ["lion"], 8.0, 16.0)]))
    names = {c["sfx"] for c in plan["tracks"]["ANIMALS"]}
    assert any("buffalo cow" in n for n in names) and any("Cubs/" in n for n in names)
