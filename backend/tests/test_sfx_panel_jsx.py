"""The panel's Auto SFX commands (anm-premiere-panel/jsx/premiere.jsx) run against the same fake Premiere that the probe's tests use (Node). They prove the commands' logic and guards,
NOT the behaviour of the real Premiere (that was measured with the probe: Volume > Level scale, frame snapping, QE add-tracks inserting at the top)."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is required")

ROOT = Path(__file__).resolve().parents[2]
MOCK = ROOT / "tools" / "premiere_probe" / "tests" / "mock_premiere.js"
PANEL = ROOT.parent / "anm-premiere-panel" / "jsx" / "premiere.jsx"
PROJ = "c:/p/film.prproj"
PFX = "ANM_SFX|"


class Fake:
    def __init__(self, opts=None):
        env = {**os.environ, "MOCK_OPTS": json.dumps({"level_premiere": True, "snap_frames": True, **(opts or {})})}
        self.p = subprocess.Popen(["node", str(MOCK)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, bufsize=1)
        self.raw("__human__:" + json.dumps({"op": "build", "path": PROJ, "n": 4, "files": ["c:/f/a.mp4"]}))
        self.raw("$.evalFile(" + json.dumps(str(PANEL).replace("\\", "/")) + ")")
        self.sid = self.raw("app.project.activeSequence.sequenceID")

    def raw(self, script):
        self.p.stdin.write(json.dumps({"script": script}) + "\n")
        self.p.stdin.flush()
        r = json.loads(self.p.stdout.readline())
        if "error" in r:
            raise OSError(r["error"])
        return r["value"]

    def call(self, name, args=None, guarded=True):
        a = {"project_path": PROJ, "sequence_id": self.sid, "prefix": PFX, **(args or {})} if guarded else (args or {})
        return json.loads(self.raw(f"ANM.call({json.dumps(name)}, {json.dumps(json.dumps(a))})"))

    def tracks(self):
        return self.call("sfxReadTracks")["data"]["tracks"]

    def close(self):
        self.p.kill()


@pytest.fixture()
def fake():
    made = []

    def make(opts=None):
        f = Fake(opts)
        made.append(f)
        return f
    yield make
    for f in made:
        f.close()


def cue(i, start, dur=2.0, gain=-12.0, off=1.0, sfx="c:/lib/sfx/steps.wav"):
    return {"cue_id": f"c{i}", "sfx": sfx, "start": start, "duration": dur, "src_offset": off, "gain_db": gain}


def test_unguarded_or_wrongly_targeted_calls_are_refused(fake):
    f = fake()
    for name in ("sfxReadTracks", "sfxEnsureTracks", "sfxPlace", "sfxRemove"):
        r = f.call(name, {"project_path": None})
        assert not r["ok"] and "GUARD" in r["error"], name
    wrong = f.call("sfxReadTracks", {"project_path": "c:/other/x.prproj"})
    assert not wrong["ok"] and "not the target project" in wrong["error"]
    wrong = f.call("sfxReadTracks", {"sequence_id": "seq-nope"})
    assert not wrong["ok"] and "not the target sequence" in wrong["error"]


def test_a_new_track_per_role_is_added_at_the_top_and_the_old_tracks_are_checked(fake):
    f = fake({"qe_top": True})
    before = f.call("sfxReadTracks")["data"]
    assert before["audio_track_count"] == 3 and before["tracks"][0]["foreign"] == 1                       # the voice
    r = f.call("sfxEnsureTracks", {"roles": ["AMB_BASE", "ANIMALS"]})["data"]
    assert r["created"] == 2 and r["map"] == {"AMB_BASE": 0, "ANIMALS": 1} and r["audio_track_count"] == 5
    after = f.tracks()
    assert after[2]["foreign"] == 1 and after[0]["clips"] == 0 and after[1]["clips"] == 0              # the voice moved down by two, the new tracks are empty


def test_new_tracks_at_the_bottom_are_found_too(fake):
    f = fake({"qe_top": False})
    r = f.call("sfxEnsureTracks", {"roles": ["AMB_BASE"]})["data"]
    assert r["created"] == 1 and r["map"] == {"AMB_BASE": 3}


def test_a_track_that_did_not_come_out_as_expected_stops_everything(fake):
    f = fake({"qe_noop": True})
    r = f.call("sfxEnsureTracks", {"roles": ["AMB_BASE"]})
    assert not r["ok"] and "TRACKS_UNEXPECTED" in r["error"]


def test_cues_are_placed_on_the_frame_grid_named_and_leveled(fake):
    f = fake({"qe_top": True})
    tr = f.call("sfxEnsureTracks", {"roles": ["STEPS_EVENT"]})["data"]["map"]["STEPS_EVENT"]
    r = f.call("sfxPlace", {"track_index": tr, "role": "STEPS_EVENT", "cues": [cue(1, 10.013), cue(2, 20.0, gain=-15.0)]})
    assert r["ok"], r
    res = r["data"]["results"]
    assert all(x["placed"] for x in res) and res[0]["name"] == "ANM_SFX|STEPS_EVENT|c1"
    assert abs(res[0]["start"] - 10.0) < 0.03                                                          # snapped to a 25 fps frame
    assert res[0]["gain"]["set"] and res[0]["gain"]["after_db"] == pytest.approx(-12.0, abs=0.05) and res[1]["gain"]["after_db"] == pytest.approx(-15.0, abs=0.05)
    assert f.tracks()[tr]["roles"] == ["STEPS_EVENT"]


def test_a_cue_that_would_overlap_another_is_refused_not_overwritten(fake):
    f = fake({"qe_top": True})
    tr = f.call("sfxEnsureTracks", {"roles": ["ANIMALS"]})["data"]["map"]["ANIMALS"]
    r = f.call("sfxPlace", {"track_index": tr, "role": "ANIMALS", "cues": [cue(1, 10.0, 3.0), cue(2, 11.0, 2.0), cue(3, 14.0, 1.0)]})["data"]["results"]
    assert [x["placed"] for x in r] == [True, False, True] and r[1]["reason"] == "DESTINATION_NOT_EMPTY"


def test_a_track_with_somebody_elses_clips_is_never_written_to(fake):
    f = fake({"qe_top": True})
    r = f.call("sfxPlace", {"track_index": 0, "role": "AMB_BASE", "cues": [cue(1, 30.0)]})            # the build puts the voice on A1
    assert not r["ok"] and "TRACK_NOT_FREE" in r["error"]
    assert f.tracks()[0]["ours"] == 0


def test_a_second_run_reuses_the_tracks_that_hold_its_role_and_adds_only_the_missing_one(fake):
    f = fake({"qe_top": True})
    m1 = f.call("sfxEnsureTracks", {"roles": ["AMB_BASE", "ANIMALS"]})["data"]["map"]
    for role, tr in m1.items():
        assert f.call("sfxPlace", {"track_index": tr, "role": role, "cues": [cue(1, 5.0)]})["ok"]
    r = f.call("sfxEnsureTracks", {"roles": ["AMB_BASE", "ANIMALS", "AMB_BIRD"]})["data"]
    assert r["created"] == 1 and r["audio_track_count"] == 6
    tracks = f.tracks()
    assert tracks[r["map"]["AMB_BASE"]]["roles"] == ["AMB_BASE"] and tracks[r["map"]["ANIMALS"]]["roles"] == ["ANIMALS"] and tracks[r["map"]["AMB_BIRD"]]["clips"] == 0


def test_remove_takes_out_only_the_apps_own_clips(fake):
    f = fake({"qe_top": True})
    m = f.call("sfxEnsureTracks", {"roles": ["AMB_BASE", "ANIMALS"]})["data"]["map"]
    for role, tr in m.items():
        f.call("sfxPlace", {"track_index": tr, "role": role, "cues": [cue(1, 5.0), cue(2, 9.0)]})
    assert f.call("sfxRemove", {"role": "ANIMALS"})["data"]["removed"] == 2
    assert f.call("sfxRemove")["data"]["removed"] == 2
    tracks = f.tracks()
    assert sum(t["ours"] for t in tracks) == 0 and sum(t["foreign"] for t in tracks) == 1                # the voice is still there


def test_the_narration_level_is_set_by_source_file_found_live_and_read_back(fake):
    f = fake({"qe_top": True})
    r = f.call("sfxSetClipLevels", {"items": [{"media": r"C:\X\Voice.wav", "gain_db": 10.0}]})["data"]["results"][0]                      # no start: every clip of that file; path spelling does not matter
    assert r["found"] == 1 and r["set"] and r["clips"][0]["before_db"] == pytest.approx(0.0, abs=0.05) and r["clips"][0]["after_db"] == pytest.approx(10.0, abs=0.05)
    back = f.call("sfxSetClipLevels", {"items": [{"media": "c:/x/voice.wav", "start": r["clips"][0]["start"], "gain_db": 0.0}]})["data"]["results"][0]          # restore one clip by its start
    assert back["clips"][0]["before_db"] == pytest.approx(10.0, abs=0.05) and back["clips"][0]["after_db"] == pytest.approx(0.0, abs=0.05)


def test_a_clip_that_is_not_found_is_reported_and_the_apps_own_sfx_clips_are_never_touched(fake):
    f = fake({"qe_top": True})
    r = f.call("sfxSetClipLevels", {"items": [{"media": "c:/x/voice.wav", "start": 50.0, "gain_db": 10.0}, {"media": "c:/x/other.wav", "start": 0.0, "gain_db": 10.0}]})["data"]["results"]
    assert [x["found"] for x in r] == [0, 0] and not any(x["set"] for x in r)
    tr = f.call("sfxEnsureTracks", {"roles": ["ANIMALS"]})["data"]["map"]["ANIMALS"]
    f.call("sfxPlace", {"track_index": tr, "role": "ANIMALS", "cues": [cue(1, 20.0, sfx="c:/x/voice.wav", gain=-12.0)]})                  # an SFX clip that happens to use the same file
    again = f.call("sfxSetClipLevels", {"items": [{"media": "c:/x/voice.wav", "gain_db": 10.0}]})["data"]["results"][0]
    assert again["found"] == 1 and again["clips"][0]["start"] < 1.0                                                                                                         # never touches ANM_SFX| clips


def test_set_levels_is_guarded_like_every_other_command(fake):
    f = fake()
    r = f.call("sfxSetClipLevels", {"project_path": "c:/other/x.prproj", "items": []})
    assert not r["ok"] and "not the target project" in r["error"]
