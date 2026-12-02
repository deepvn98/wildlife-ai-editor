"""Step 13: the Out point on the source's frame grid (the 1-2 frame drift of the real build), exact comparison, scale to fill the frame, bars inside the footage."""
import math
import shutil
import subprocess

import pytest
from test_pipeline import w, m2  # noqa: F401  (the shared worlds)
from test_milestone2 import set_range

from app.build.stages import execute as ex


# ------------------------------------------------------------------ the real shots of the build that failed (clip fps, planned Out in the file, planned length in sequence frames)
REAL = [("sh028 (Own, 30 fps, 163 frames)", 5.433, 30.0, 5.433, 163), ("sh011 (23.976 fps)", 5.0, 23.976, 10.928, 150), ("sh006 (29.97 fps)", 8.733, 29.97, 11.345, 262),
        ("sh007 (25 fps)", 9.5, 25.0, 20.0, 285), ("sh024 (23.976 fps)", 4.033, 23.976, 10.928, 121), ("sh013 (50 fps)", 12.0, 50.0, 22.62, 360)]


@pytest.mark.parametrize("name,out,fps,dur,planned_frames", REAL)
def test_the_out_point_lands_on_a_source_frame_so_premiere_keeps_every_planned_sequence_frame(name, out, fps, dur, planned_frames):
    o = ex.source_out_on_grid(out, fps, dur)
    assert o >= out - 1e-9, "never shorter than planned"
    assert math.floor(o * 30 + 1e-9) == planned_frames, f"{name}: Premiere rounds down, so the shot keeps {planned_frames} frames"
    assert o <= dur + 0.001 + 1e-9, "never past the clip"


def test_without_a_frame_rate_the_out_point_is_left_as_planned():
    assert ex.source_out_on_grid(5.0, None, 10.0) == 5.0


def test_a_planned_time_that_is_a_frame_boundary_to_a_hundredth_of_a_frame_is_compared_as_that_boundary_but_a_real_frame_is_not_hidden():
    # the failed build: planned 39.6667 (stored with 4 decimals), Premiere put the end on frame 1189 = 39.6333 -> exactly ONE frame, not 1.001
    d = ex.verify_positions({"shots": [{"shot_id": "a", "start_seconds": 0.0, "end_seconds": 39.6667}], "voices": [{"part_id": "p", "global_start_seconds": 0.0}]},
                            {"video_positions": [{"start": 0.0, "end": 39.6333333}], "audio_positions": [{"start": 0.0}]}, 30.0, 1.0)
    assert d["ok"] and d["max_error_frames"] == pytest.approx(1.0, abs=0.01)
    bad = ex.verify_positions({"shots": [{"shot_id": "a", "start_seconds": 0.0, "end_seconds": 69.5667}], "voices": [{"part_id": "p", "global_start_seconds": 0.0}]},
                              {"video_positions": [{"start": 0.0, "end": 69.5}], "audio_positions": [{"start": 0.0}]}, 30.0, 1.0)
    assert not bad["ok"] and bad["drifts"][0]["label"] == "a end" and bad["drifts"][0]["error_frames"] == pytest.approx(2.0, abs=0.01), "two frames is still an error"


def test_the_drift_report_names_the_item_the_frames_and_the_cause():
    payload = {"shots": [{"shot_id": "x_sh011", "fps": 23.976, "source_out_seconds": 5.0154, "width": 1920, "height": 1080}, {"shot_id": "x_sh028", "fps": 30.0, "source_out_seconds": 5.433}]}
    out = ex.explain_drifts([{"label": "x_sh011 end", "planned": 69.5667, "actual": 69.5, "error_frames": 2.001}, {"label": "x_sh028 end", "planned": 173.1667, "actual": 173.1333, "error_frames": 1.001}], payload, 30.0)
    assert out[0]["item"] == "x_sh011" and out[0]["frames_off"] == pytest.approx(-2.0, abs=0.01) and out[0]["direction"] == "early" and "23.976 fps" in out[0]["cause"] and "sequence at 30" in out[0]["cause"]
    assert out[1]["edge"] == "end" and "Out point" in out[1]["cause"]


# ------------------------------------------------------------------ scale to fill the frame
def test_fill_percent_keeps_the_aspect_ratio_and_covers_the_frame():
    assert ex.fill_percent(1920, 1080, 3840, 2160) == 200.0
    assert ex.fill_percent(1920, 1080, 1920, 1080) == 100.0
    assert ex.fill_percent(4096, 1716, 1920, 1080) == pytest.approx(62.937, abs=0.001), "wider than the frame: scaled by the height, the sides are cropped"
    assert ex.fill_percent(1080, 1920, 1920, 1080) == pytest.approx(177.778, abs=0.001), "a portrait picture is scaled by the width; the top and bottom are cropped"
    assert ex.fill_percent(None, 1080, 1920, 1080) is None


def test_the_sequence_is_made_from_a_clip_with_the_plans_frame_rate_and_the_most_common_size():
    shots = [{"path": "a", "fps": 25.0, "width": 3840, "height": 2160}, {"path": "b", "fps": 30.0, "width": 1280, "height": 720}, {"path": "c", "fps": 30.0, "width": 1920, "height": 1080},
             {"path": "d", "fps": 30.0, "width": 1920, "height": 1080}, {"path": "e", "fps": 29.97, "width": 1920, "height": 1080}]
    s = ex.choose_sequence(shots, 30.0)
    assert (s["fps"], s["width"], s["height"], s["seed_path"]) == (30.0, 1920, 1080, "c")
    assert ex.choose_sequence([], 30.0) == {"fps": 30.0}


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")
def test_black_bars_that_are_part_of_the_picture_are_reported_and_a_clean_picture_is_not(tmp_path):
    bars, clean = tmp_path / "bars.mp4", tmp_path / "clean.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:r=25:d=4", "-vf", "drawbox=x=0:y=0:w=640:h=60:color=black:t=fill,drawbox=x=0:y=300:w=640:h=60:color=black:t=fill", "-pix_fmt", "yuv420p", str(bars)], check=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:r=25:d=4", "-pix_fmt", "yuv420p", str(clean)], check=True)
    r = ex.detect_bars(str(bars), 640, 360)
    assert r and r["top"] >= 50 and r["bottom"] >= 50 and r["left"] == 0 and r["right"] == 0, r
    assert ex.detect_bars(str(clean), 640, 360) is None


# ------------------------------------------------------------------ in the pipeline
def test_the_payload_carries_sizes_the_seed_clip_and_an_out_point_that_never_cuts_a_planned_frame(m2):
    o = m2
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    pay = o.premiere.requests[-1][1]
    assert pay["sequence"]["seed_path"] in {s["path"] for s in pay["shots"]} and pay["sequence"]["width"] == 320 and pay["sequence"]["height"] == 180
    assert all(s["width"] == 320 and s["height"] == 180 and s["fps"] == 25.0 and s["scale_percent"] == 100.0 for s in pay["shots"])
    assert all(s["source_out_seconds"] >= s["planned_source_out_seconds"] - 1e-9 for s in pay["shots"])
    rec = o.load("premiere/execution.json")
    assert rec["status"] == "completed" and "footage_notes" in rec and rec["footage_notes"] == []
