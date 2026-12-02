"""The panel (ExtendScript) must not import media that is already in the Premiere project. Run against an in-memory fake of Premiere's objects with Node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is required")

JSX = Path(__file__).resolve().parents[2].parent / "anm-premiere-panel" / "jsx" / "premiere.jsx"
MOCK = Path(__file__).with_name("jsx_mock.js")
VOICE = "C:/p/audio/edited_voice.wav"
CLIPS = [f"C:/footage/1-{i}.mp4" for i in range(1, 4)]


def payload(changed=None):
    p = {"sequence_name": "S", "bin": "ANM Auto Edit", "keep_clip_audio": False, "markers": [],
         "voices": [{"part_id": "p1", "path": VOICE, "global_start_seconds": 0.0, "duration_seconds": 60.0}],
         "shots": [{"shot_id": f"s{i}", "path": c, "source_in_seconds": 0.0, "source_out_seconds": 4.0, "start_seconds": 4.0 * i, "end_seconds": 4.0 * i + 4.0} for i, c in enumerate(CLIPS)]}
    if changed is not None:
        p["changed"] = changed
    return p


def run(tmp_path, existing, changed, refresh=False):
    f = tmp_path / "scenario.json"
    f.write_text(json.dumps({"existing": existing, "refresh": refresh, "payload": payload(changed)}))
    out = subprocess.run(["node", str(MOCK), str(JSX), str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr + out.stdout
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_new_project_imports_every_file_once(tmp_path):
    r = run(tmp_path, [], [])
    assert r["result"]["ok"], r
    d = r["result"]["data"]
    assert d["imported"] == 4 and d["reused"] == 0 and len(r["calls"]["importFiles"]) == 1
    assert sorted(r["calls"]["importFiles"][0]) == sorted([VOICE] + CLIPS)
    assert d["clips_placed"] == 3 and d["voices_placed"] == 1


def test_media_already_in_the_project_is_reused_and_nothing_is_imported_again(tmp_path):
    r = run(tmp_path, [VOICE] + CLIPS, [])
    d = r["result"]["data"]
    assert r["result"]["ok"] and d["imported"] == 0 and d["reused"] == 4 and d["refreshed"] == 0
    assert r["calls"]["importFiles"] == [], "importFiles must not be called at all"
    assert d["clips_placed"] == 3 and d["voices_placed"] == 1


def test_only_the_missing_files_are_imported(tmp_path):
    r = run(tmp_path, [VOICE, CLIPS[0]], [])
    d = r["result"]["data"]
    assert d["imported"] == 2 and d["reused"] == 2 and sorted(r["calls"]["importFiles"][0]) == sorted(CLIPS[1:])


def test_path_spelling_does_not_cause_a_duplicate_import(tmp_path):
    r = run(tmp_path, [VOICE.replace("/", "\\").upper()] + [c.replace("/", "\\") for c in CLIPS], [])
    assert r["result"]["data"]["imported"] == 0 and r["calls"]["importFiles"] == []


def test_a_file_known_to_have_changed_is_refreshed_in_place_when_premiere_can_and_imported_again_when_it_cannot(tmp_path):
    r = run(tmp_path, [VOICE] + CLIPS, [VOICE], refresh=True)  # the voice changed on disk
    d = r["result"]["data"]
    assert d["refreshed"] == 1 and d["imported"] == 0 and d["reused"] == 3 and r["calls"]["refresh"] == [VOICE] and r["calls"]["importFiles"] == []
    r = run(tmp_path, [VOICE] + CLIPS, [VOICE], refresh=False)
    d = r["result"]["data"]
    assert d["imported"] == 1 and r["calls"]["importFiles"] == [[VOICE]] and any("nhập lại" in w for w in d["warnings"])


def test_a_file_the_backend_knows_nothing_about_is_reused_not_refreshed_or_imported(tmp_path):
    """The first build into a project that already holds the footage from an earlier session: no list of changed files, so nothing is touched."""
    r = run(tmp_path, [VOICE] + CLIPS, None, refresh=True)
    d = r["result"]["data"]
    assert d["imported"] == 0 and d["refreshed"] == 0 and d["reused"] == 4 and r["calls"]["importFiles"] == [] and r["calls"]["refresh"] == []


def test_the_panel_reports_where_it_placed_everything(tmp_path):
    d = run(tmp_path, [VOICE] + CLIPS, [])["result"]["data"]
    assert d["video_positions"] == [{"start": 4.0 * i, "end": 4.0 * i + 4.0} for i in range(3)]
    assert d["audio_positions"][0]["start"] == 0.0


# ------------------------------------------------------------------ scale to fill the frame, exact ends, the seed clip
def scenario(tmp_path, shots, seq_size=(1920, 1080), seq=None, **extra):
    p = payload([])
    p["shots"] = shots
    if seq:
        p["sequence"] = seq
    f = tmp_path / "scenario.json"
    f.write_text(json.dumps({"existing": [VOICE] + sorted({s["path"] for s in shots}), "refresh": False, "payload": p, "seqSize": list(seq_size), **extra}))
    out = subprocess.run(["node", str(MOCK), str(JSX), str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr + out.stdout
    return json.loads(out.stdout.strip().splitlines()[-1])


def shot(i, w, h, length=4.0):
    return {"shot_id": f"s{i}", "path": f"C:/footage/{i}.mp4", "source_in_seconds": 0.0, "source_out_seconds": length, "start_seconds": 4.0 * i, "end_seconds": 4.0 * i + length, "width": w, "height": h}


def test_a_smaller_picture_is_scaled_to_cover_the_frame_and_a_matching_one_is_left_alone(tmp_path):
    r = scenario(tmp_path, [shot(0, 1920, 1080), shot(1, 1280, 720), shot(2, 4096, 1716)], seq_size=(3840, 2160))
    d = r["result"]["data"]
    by_path = {c["path"]: c["value"] for c in r["calls"]["scales"]}
    assert by_path["C:/footage/1.mp4"] == pytest.approx(300.0) and by_path["C:/footage/0.mp4"] == pytest.approx(200.0), "1080p in a 4K frame: 200%; 720p: 300%"
    assert by_path["C:/footage/2.mp4"] == pytest.approx(max(3840 / 4096, 2160 / 1716) * 100), "a wide picture is scaled by its height and the sides are cropped by the frame: never stretched"
    assert d["scale_applied"] == 3 and d["scale_skipped"] == 0 and d["sequence_size"] == {"width": 3840, "height": 2160}


def test_a_picture_the_size_of_the_frame_is_not_touched_and_a_bigger_one_is_scaled_down_to_cover(tmp_path):
    r = scenario(tmp_path, [shot(0, 1920, 1080), shot(1, 3840, 2160)], seq_size=(1920, 1080))
    d = r["result"]["data"]
    assert d["scale_native"] == 1 and d["scale_applied"] == 1
    assert {c["path"]: c["value"] for c in r["calls"]["scales"]}["C:/footage/1.mp4"] == pytest.approx(50.0)


def test_a_shot_without_a_picture_size_is_skipped_not_guessed(tmp_path):
    r = scenario(tmp_path, [shot(0, None, None)])
    d = r["result"]["data"]
    assert d["scale_skipped"] == 1 and d["scale_applied"] == 0 and not r["calls"]["scales"]


def test_the_end_of_a_shot_that_premiere_cut_short_is_set_back_to_the_plan(tmp_path):
    r = scenario(tmp_path, [shot(0, 1920, 1080), shot(1, 1920, 1080)], shorten=0.0667, seq=None)
    d = r["result"]["data"]
    ends = [round(p["end"], 3) for p in d["video_positions"]]
    assert ends == [4.0, 8.0] and d["ends_trimmed"] == 2 and d["ends_trim_failed"] == 0


def test_when_the_end_cannot_be_set_the_panel_says_so_instead_of_pretending(tmp_path):
    r = scenario(tmp_path, [shot(0, 1920, 1080)], shorten=0.0667, noTrim=True)
    d = r["result"]["data"]
    assert d["ends_trim_failed"] == 1 and d["ends_trimmed"] == 0 and any("end" in w.lower() or "ket thuc" in w for w in d["warnings"])


def test_the_sequence_is_made_from_the_clip_the_plan_names(tmp_path):
    r = scenario(tmp_path, [shot(0, 1920, 1080), shot(1, 3840, 2160)], seq={"fps": 30, "width": 3840, "height": 2160, "seed_path": "C:/footage/1.mp4"})
    assert r["calls"]["seedPaths"] == ["C:/footage/1.mp4"], "not simply the first shot: its frame rate and size give the sequence its settings"
