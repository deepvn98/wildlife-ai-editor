"""The Auto SFX service end to end against fakes: a fake Premiere bridge, a fake Picture Lock, a stand-in analysis worker (a tiny script that writes the JSON the real worker would) and a real tiny
SFX library of generated wav files. They prove the order of operations and the fail-closed behaviour, not the quality of the real analysis (that is measured on the real project)."""
import asyncio
import json
import math
import struct
import sys
import time
import wave
from pathlib import Path

import pytest

from app.build.jobs import JobManager
from app.core.errors import AppError
from app.sfx.service import PREFIX, SfxService

TPS = 254016000000
PROJ = "C:/p/film.prproj"
SEQ = "seq-1"
FINGER = "f" * 64


def write_wav(path: Path, seconds: float, hz: float = 220.0, amp: float = 0.2):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(8000 * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(32767 * amp * (0.6 + 0.4 * math.sin(i / 900.0)) * math.sin(2 * math.pi * hz * i / 8000))) for i in range(n)))


LIB_FILES = {"Wildebeest/Herd walk grass_1.wav": 30.0, "Running/Footsteps water.wav": 30.0, "Ambient/wind grass.mp3.wav": 40.0, "Ambient/Water Stream.wav": 40.0, "Buffalo/buffalo cow9.wav": 2.5,
             "Bird/Mountain Forest Birds.wav": 45.0, "Ambient/Summer crickets.wav": 45.0}
OVERRIDES = {"overrides": {"Ambient/wind grass.mp3.wav": {"confirm_groups": ["DRY_SEASON", "GRASSLAND_SAVANNAH"]}, "Ambient/Water Stream.wav": {"groups": ["RIVER_LAKE"], "kind": "BED"},
                           "Bird/Mountain Forest Birds.wav": {"confirm_groups": ["WOODLAND_BUSH"]}, "Ambient/Summer crickets.wav": {"groups": ["DAYTIME", "DRY_SEASON"], "kind": "BED"}}}

WORKER = '''
import json, sys
from pathlib import Path
req = json.loads(Path(sys.argv[sys.argv.index("--request") + 1]).read_text(encoding="utf-8"))
log = Path(req["out_dir"]).parent / "worker_calls.txt"
with open(log, "a") as fh:
    fh.write(str(len(req["clips"])) + "\\n")
print("PROGRESS " + json.dumps({"event": "models_ready"}), flush=True)
for c in req["clips"]:
    water = "water" in c["path"].lower()
    d = {"key": c["key"], "analysis_version": "__VERSION__", "animals": True, "species": "buffalo", "species_p": 0.93, "species_p_": 0, "group": "WATER" if water else "GRASS", "surface": "shallow water" if water else "dry grass",
         "surface_p": 0.9, "contra": 0.0, "event_s": 3.0, "gallop_s": 0.0, "clear_s": 3.0, "p_run": 0.3, "nbox": 4.0, "cub_score": 0.0, "water_score": 0.9 if water else 0.0, "foot": "HOOF", "duration": 5.0,
         "items": [{"type": "footsteps", "window": [0.5, 4.0], "tier": "CLEAR", "surface": "shallow water" if water else "dry grass", "surface_p": 0.9, "L": 0.6, "R": 3.0, "cad": 0.4}]}
    Path(req["out_dir"], c["key"] + ".json").write_text(json.dumps(d), encoding="utf-8")
    print("PROGRESS " + json.dumps({"event": "clip_done", "key": c["key"], "seconds": 0.1}), flush=True)
print("PROGRESS " + json.dumps({"event": "done", "failed": 0, "total": len(req["clips"])}), flush=True)
'''


class FakeProjects:
    def __init__(self, root: Path):
        self.root = root

    def project_dir(self, pid: str) -> Path:
        return self.root / pid


class FakeLockStore:
    def __init__(self, lock):
        self.lock = lock

    def current(self):
        return self.lock is not None

    def load(self):
        return self.lock


class FakeLock:
    def __init__(self, tmp_path: Path):
        footage = tmp_path / "footage"
        footage.mkdir(exist_ok=True)
        self.clips = []
        for i, name in enumerate(["buffalo-dry-1.mp4", "buffalo-water-2.mp4", "buffalo-dry-3.mp4", "buffalo-dry-4.mp4"]):
            f = footage / name
            f.write_bytes(b"x" * (100 + i))
            self.clips.append({"kind": "V", "track": 0, "clip_class": "footage", "disabled": False, "visible": True, "name": name, "media": str(f).replace("\\", "/").lower(), "media_display": str(f).replace("\\", "/"),
                               "in_ticks": "0", "out_ticks": str(int(5 * TPS)), "start_ticks": str(int(5 * i * TPS)), "end_ticks": str(int(5 * (i + 1) * TPS)), "speed": 1.0, "reversed": False})
        self.doc = {"lock_version": 1, "fingerprint": {"value": FINGER}, "project": {"path": PROJ}, "sequence": {"id": SEQ}, "clips": self.clips,
                    "audio_inventory": {"tracks": [{"index": 0, "clips": [{"name": "edited_voice.wav", "media": "c:/p/voice.wav", "start_ticks": int(0.9 * TPS), "app_voice": True, "app_sfx": False},
                                                                           {"name": "edited_voice.wav", "media": "c:/p/voice.wav", "start_ticks": int(98.4 * TPS), "app_voice": True, "app_sfx": False},
                                                                           {"name": "music.wav", "media": "c:/p/music.wav", "start_ticks": 0, "app_voice": False, "app_sfx": False}]}]}}
        self.result = "VALID"
        self.verifies = 0

    def store(self, pid):
        return FakeLockStore(self.doc)

    async def verify_current(self, pid, expected_version=None, with_audio=False):
        self.verifies += 1
        res = {"result": self.result, "reasons": [{"code": "changed", "message": "a clip moved"}] if self.result != "VALID" else []}
        if with_audio:
            res["audio_inventory"] = {"tracks": []}          # no voice readable: the narration falls back to the picture alone
        return res


class FakeBridge:
    """Just enough of the panel: audio tracks as lists of clip names. Records every command."""

    def __init__(self, fail_on_place_after=None, tracks=3):
        self.tracks = [["voice"]] + [[] for _ in range(tracks - 1)]
        self.calls = []
        self.fail_on_place_after = fail_on_place_after
        self.placed_count = 0
        self.voice_levels = {}
        self.old_voice_command = False

    async def request(self, cmd, args=None, timeout=15.0):
        self.calls.append((cmd, args))
        if cmd == "sfxReadTracks":
            return {"audio_track_count": len(self.tracks), "tracks": [{"index": i, "clips": len(t), "ours": sum(1 for c in t if c.startswith(PREFIX)), "foreign": sum(1 for c in t if not c.startswith(PREFIX)),
                                                                       "roles": sorted({c.split("|")[1] for c in t if c.startswith(PREFIX)})} for i, t in enumerate(self.tracks)]}
        if cmd == "sfxRemove":
            n = 0
            for t in self.tracks:
                for c in [c for c in t if c.startswith(PREFIX)]:
                    t.remove(c)
                    n += 1
            return {"removed": n}
        if cmd == "sfxEnsureTracks":
            roles = args["roles"]
            have = {}
            for i, t in enumerate(self.tracks):                                                   # a track that holds this role's clips (and nothing else) is reused
                rs = {c.split("|")[1] for c in t if c.startswith(PREFIX)}
                if len(rs) == 1 and all(c.startswith(PREFIX) for c in t):
                    have[next(iter(rs))] = i
            new = [r for r in roles if r not in have]
            self.tracks = [[] for _ in new] + self.tracks                                         # new tracks on top
            m = {r: i for i, r in enumerate(new)}
            m.update({r: i + len(new) for r, i in have.items() if r in roles})
            return {"map": m, "created": len(new), "audio_track_count": len(self.tracks)}
        if cmd == "sfxPlace":
            out = []
            for c in args["cues"]:
                if self.fail_on_place_after is not None and self.placed_count >= self.fail_on_place_after:
                    raise AppError("premiere_timeout", "Premiere did not answer 'sfxPlace' in time.", 504)
                self.tracks[args["track_index"]].append(f"{PREFIX}{args['role']}|{c['cue_id']}")
                self.placed_count += 1
                out.append({"cue_id": c["cue_id"], "placed": True, "gain": {"set": True, "after_db": c["gain_db"]}})
            return {"results": out, "left_on_track": len(self.tracks[args["track_index"]])}
        if cmd == "sfxSetClipLevels":
            if self.old_voice_command:
                raise AppError("premiere_error", "Lệnh không tồn tại: sfxSetClipLevels", 502)
            out = []
            for it in args["items"]:
                # live clips of that file: the two the person has (the second one was moved after the lock: 0.87 instead of 0.9)
                starts = [it["start"]] if "start" in it else [0.87, 98.4]
                clips = []
                for st in starts:
                    key = (it["media"], round(st, 1))
                    before = self.voice_levels.get(key, 0.0)
                    self.voice_levels[key] = it["gain_db"]
                    clips.append({"start": st, "set": True, "before_db": before, "after_db": it["gain_db"]})
                out.append({"media": it["media"], "found": len(clips), "set": True, "clips": clips})
            return {"results": out}
        raise AssertionError(cmd)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "boot"))
    lib = tmp_path / "Sound"
    for rel, secs in LIB_FILES.items():
        write_wav(lib / rel, secs)
    data = tmp_path / "boot" / "sfx"
    data.mkdir(parents=True)
    (data / "ambience_overrides.json").write_text(json.dumps(OVERRIDES), encoding="utf-8")
    worker = tmp_path / "fake_worker.py"
    from app.sfx.vision.defs import ANALYSIS_VERSION
    worker.write_text(WORKER.replace("__VERSION__", ANALYSIS_VERSION), encoding="utf-8")
    yolo = tmp_path / "yolov8s.pt"
    yolo.write_bytes(b"w")
    settings = {"sfx": {"library_path": str(lib), "analysis_python": sys.executable, "yolo_weights": str(yolo)}}
    jobs = JobManager()
    lock = FakeLock(tmp_path)
    bridge = FakeBridge()
    svc = SfxService(FakeProjects(tmp_path / "projects"), bridge, lock, jobs, settings_loader=lambda: settings)
    svc.worker_override = worker
    (tmp_path / "projects" / "p1").mkdir(parents=True)
    return svc, lock, bridge, jobs, tmp_path


def run(coro):
    return asyncio.run(coro)


def analyse(svc, jobs, pid="p1"):
    job = run(svc.start_analysis(pid))
    t0 = time.time()
    while job.active and time.time() - t0 < 120:
        time.sleep(0.05)
    return job


def test_the_analysis_makes_a_plan_for_the_locked_timeline_and_reuses_stored_results(world):
    svc, lock, bridge, jobs, tmp = world
    job = analyse(svc, jobs)
    assert job.state == "done", job.error
    plan = svc.store("p1").load_plan()
    assert plan["lock_fingerprint"] == FINGER and plan["stats"]["clips_analysed"] == 4 and plan["stats"]["analysis_failed"] == 0
    assert plan["tracks"]["STEPS_SCENE"] or plan["tracks"]["STEPS_EVENT"]
    assert plan["tracks"]["AMB_BASE"] and all(c["gain_db"] == -20.0 for c in plan["tracks"]["AMB_BASE"])
    assert not bridge.calls                                                                       # planning never touches Premiere
    calls = (tmp / "projects" / "p1" / "sfx" / "worker_calls.txt").read_text().split()
    assert calls == ["4"]
    job2 = analyse(svc, jobs)
    assert job2.state == "done"
    assert (tmp / "projects" / "p1" / "sfx" / "worker_calls.txt").read_text().split() == ["4"]    # nothing was analysed again


def test_the_analysis_is_refused_when_the_picture_is_not_verified(world):
    svc, lock, bridge, jobs, tmp = world
    lock.result = "CHANGED"
    with pytest.raises(AppError) as e:
        run(svc.start_analysis("p1"))
    assert e.value.code == "picture_not_verified" and svc.store("p1").load_plan() is None


def test_missing_settings_are_reported_by_name(world, tmp_path):
    svc, lock, bridge, jobs, tmp = world
    svc._settings = lambda: {"sfx": {"library_path": str(tmp / "nope"), "analysis_python": None, "yolo_weights": None}}
    with pytest.raises(AppError) as e:
        run(svc.start_analysis("p1"))
    assert e.value.code == "sfx_library_missing"
    st = svc.status("p1")
    assert not st["ready"] and {p["code"] for p in st["problems"]} >= {"sfx_library_missing"}


def test_apply_writes_one_track_per_role_with_the_apps_prefix_and_verifies(world):
    svc, lock, bridge, jobs, tmp = world
    assert analyse(svc, jobs).state == "done"
    lock.verifies = 0
    r = run(svc.apply("p1"))
    assert r["ok"] and lock.verifies >= 2                                                         # verified before AND after the writing
    names = [c for t in bridge.tracks for c in t if c.startswith(PREFIX)]
    plan = svc.store("p1").load_plan()
    assert len(names) == sum(len(v) for v in plan["tracks"].values()) and r["applied"]["clips_in_premiere"] == len(names)
    order = [c[0] for c in bridge.calls]
    assert order[:3] == ["sfxReadTracks", "sfxEnsureTracks", "sfxRemove"] and order[-2:] == ["sfxReadTracks", "sfxSetClipLevels"]
    assert [t for t in bridge.tracks if "voice" in t] == [["voice"]]                              # the voice track was never touched
    assert svc.status("p1")["applied"]["saved"] is False


def test_applying_twice_replaces_the_first_run_it_does_not_stack_clips_or_tracks(world):
    svc, lock, bridge, jobs, tmp = world
    analyse(svc, jobs)
    first = run(svc.apply("p1"))
    n1, tracks1 = sum(1 for t in bridge.tracks for c in t if c.startswith(PREFIX)), len(bridge.tracks)
    second = run(svc.apply("p1"))
    assert sum(1 for t in bridge.tracks for c in t if c.startswith(PREFIX)) == n1
    assert len(bridge.tracks) == tracks1 and second["applied"]["created_tracks"] == 0 and first["applied"]["created_tracks"] > 0       # found on the real Premiere: the old tracks must be reused


def test_nothing_is_written_when_the_picture_changed_or_the_plan_is_old(world):
    svc, lock, bridge, jobs, tmp = world
    analyse(svc, jobs)
    lock.result = "CHANGED"
    with pytest.raises(AppError) as e:
        run(svc.apply("p1"))
    assert e.value.code == "picture_not_verified" and not bridge.calls
    lock.result = "VALID"
    lock.doc["fingerprint"] = {"value": "e" * 64}
    with pytest.raises(AppError) as e2:
        run(svc.apply("p1"))
    assert e2.value.code == "plan_outdated" and not bridge.calls


def test_nothing_is_written_when_a_library_file_has_disappeared(world):
    svc, lock, bridge, jobs, tmp = world
    analyse(svc, jobs)
    (tmp / "Sound" / "Ambient" / "wind grass.mp3.wav").unlink()
    with pytest.raises(AppError) as e:
        run(svc.apply("p1"))
    assert e.value.code == "sfx_files_missing" and not bridge.calls


def test_a_failure_in_the_middle_removes_what_was_written(world):
    svc, lock, bridge, jobs, tmp = world
    analyse(svc, jobs)
    bridge.fail_on_place_after = 3
    with pytest.raises(AppError) as e:
        run(svc.apply("p1"))
    assert "removed" in e.value.message
    assert not [c for t in bridge.tracks for c in t if c.startswith(PREFIX)] and svc.store("p1").load_applied() is None


def test_remove_takes_out_the_apps_clips_and_forgets_the_manifest(world):
    svc, lock, bridge, jobs, tmp = world
    analyse(svc, jobs)
    run(svc.apply("p1"))
    r = run(svc.remove("p1"))
    assert r["ok"] and r["removed"] > 0 and svc.store("p1").load_applied() is None
    assert not [c for t in bridge.tracks for c in t if c.startswith(PREFIX)] and sum(1 for t in bridge.tracks for c in t if c == "voice") == 1


def test_status_reports_what_exists_without_asking_premiere(world):
    svc, lock, bridge, jobs, tmp = world
    st = svc.status("p1")
    assert st["ready"] and st["locked"] and st["lock"]["footage_clips"] == 4 and st["lock"]["analysed_clips"] == 0 and "plan" not in st
    analyse(svc, jobs)
    st = svc.status("p1")
    assert st["lock"]["analysed_clips"] == 4 and st["plan"]["current"] and st["plan"]["stats"]["clips"] == 4 and not bridge.calls


def test_an_old_panel_without_the_commands_is_reported_and_nothing_is_written(world):
    svc, lock, bridge, jobs, tmp = world
    analyse(svc, jobs)

    async def old_panel(cmd, args=None, timeout=15.0):
        bridge.calls.append((cmd, args))
        raise AppError("premiere_error", "Lệnh không tồn tại: " + cmd, 502)
    bridge.request = old_panel
    with pytest.raises(AppError) as e:
        run(svc.apply("p1"))
    assert e.value.code == "panel_outdated" and [c[0] for c in bridge.calls] == ["sfxReadTracks"]


def _settings(svc, voice):
    lib, yolo = str(svc.paths().library), str(svc.paths().yolo_weights)               # read once: the new loader must not call back into itself
    return lambda: {"sfx": {"library_path": lib, "analysis_python": sys.executable, "yolo_weights": yolo, "voice_gain_db": voice}}


def test_the_narration_is_set_to_plus_ten_db_by_default_found_live_by_file_and_restored_when_the_sfx_are_removed(world):
    svc, lock, bridge, jobs, tmp = world
    analyse(svc, jobs)
    r = run(svc.apply("p1"))
    v = r["applied"]["voice"]
    assert v["enabled"] and v["gain_db"] == 10.0 and v["clips"] == 2 and not v["failed"]                    # the app's voice FILE only, not the music file
    assert bridge.voice_levels == {("c:/p/voice.wav", 0.9): 10.0, ("c:/p/voice.wav", 98.4): 10.0} or bridge.voice_levels == {("c:/p/voice.wav", 0.9): 10.0, ("c:/p/voice.wav", 98.4): 10.0}
    rem = run(svc.remove("p1"))
    assert rem["voice"]["restored"] == 2 and set(bridge.voice_levels.values()) == {0.0}


def test_the_narration_level_can_be_switched_off_and_a_panel_without_the_command_does_not_stop_the_sfx(world):
    svc, lock, bridge, jobs, tmp = world
    analyse(svc, jobs)
    svc._settings = _settings(svc, None)
    assert run(svc.apply("p1"))["applied"]["voice"] == {"enabled": False} and not bridge.voice_levels
    svc._settings = _settings(svc, 10.0)
    bridge.old_voice_command = True
    ap = run(svc.apply("p1"))["applied"]
    assert ap["clips_in_premiere"] == ap["clips_expected"] and ap["voice"]["clips"] == 0 and "NOT changed" in ap["voice"]["note"]
