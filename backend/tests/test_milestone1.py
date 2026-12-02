"""Milestone 1, end to end on the fake-Claude world: dynamic voice gap (scheduler), Voice Check, media reuse and the build log."""
import json
import os
import shutil
from pathlib import Path

import pytest
from test_pipeline import EXISTING, GAP, STAGES, VOICE_SECONDS, make_clip, w  # noqa: F401  (w is the shared fixture)

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe are required")


def _add_action_footage(w, n=6):
    folder = w.tp / "footage" / "one"
    for i in range(n):
        make_clip(folder / f"action{i}.mp4", 10, ["red", "blue", "gray", "white", "orange", "purple"][i % 6])


def _tl(w):
    return w.load(f"parts/{w.sid}/plans/voice_timeline.json")


def _log(w):
    return [json.loads(x) for x in (w.dir / "premiere" / "build_log.jsonl").read_text(encoding="utf8").splitlines()]


def test_a_gap_grows_for_real_action_and_the_voice_stays_intact(w):
    from app.build.voice_check import check_rendered_voice

    _add_action_footage(w)
    w.mp.setenv("FAKE_HOLD", "30")
    t = w.run()
    assert t["state"] == "done", t
    assert w.states() == {s: "done" for s in STAGES}

    pacing = w.load(f"parts/{w.sid}/plans/voice_pacing_plan.json")
    hold = pacing["holds"][0]
    assert hold["role"] == "action_hold" and hold["max_gap_seconds"] == 30.0
    assert not any("seconds" in k and "position" in k for k in hold), "Claude proposes a role and a limit, never a position"
    sched = w.load(f"parts/{w.sid}/plans/gap_schedule.json")
    d = sched["decisions"][0]
    assert sched["decided_by"] == "scheduler" and d["gap_id"] == hold["gap_id"] and d["stretched"] and not d["needs_approval"]
    assert d["base_gap_seconds"] == GAP and GAP + 1.0 < d["final_gap_seconds"] <= 30.0, "it grew, but only as far as the real action needs and never past the limit"
    assert d["final_gap_seconds"] == pytest.approx(GAP + d["needed_extra_seconds"], abs=0.05)

    tl = _tl(w)
    anchor = next(a for a in tl["anchors"] if a["gap_id"] == hold["gap_id"])
    assert anchor["role"] == "action_hold" and anchor["pause_seconds"] + EXISTING == pytest.approx(d["final_gap_seconds"], abs=0.01)
    assert tl["revision"] >= 2 and tl["render_status"] in ("final_rendered", "approved_rendered")
    assert tl["edited_duration_seconds"] == pytest.approx(VOICE_SECONDS + tl["added_seconds"])

    # the narration is untouched: same spoken stretches, same lengths, every sample equal to the source
    sp = w.load(f"parts/{w.sid}/transcription/audio_alignment.json")["speech_intervals"]
    rep = check_rendered_voice(tl, sp, 25.0, 1.0, deep=True)
    assert rep["verdict"] == "pass", rep["findings"]
    for m, s in zip(tl["speech_mappings"], sp):
        assert (m["edited_end_seconds"] - m["edited_start_seconds"]) == pytest.approx(s["end_seconds"] - s["start_seconds"], abs=0.002)

    # the pictures of the action fill the longer gap; every shot sits on the 25 fps grid
    vp = w.load(f"parts/{w.sid}/plans/visual_plan.json")
    assert vp["fps"] == 25.0
    for s in vp["shots"]:
        for k in ("start", "end"):
            assert abs(s[f"edited_part_{k}_seconds"] * 25 - round(s[f"edited_part_{k}_seconds"] * 25)) < 1e-6
    assert sum(1 for s in vp["shots"] if s["phase"] == "pursuit") >= 4
    plan = w.load("plans/draft/master_editing_plan.json")
    assert plan["timestamps_decided_by"] == "scheduler" and plan["approval_requests"] == []

    # Premiere is given exactly the approved numbers
    payload = w.premiere.requests[-1][1]
    assert payload["voices"][0]["duration_seconds"] == pytest.approx(tl["edited_duration_seconds"], abs=0.001)
    assert payload["changed"] == [], "the first build has no known changes"
    log = _log(w)
    assert len(log) == 1 and log[0]["ok"] is True and log[0]["attempt"] == 1 and log[0]["sequence_name"] == payload["sequence_name"] and log[0]["voice_check"]


def test_action_beyond_the_maximum_is_capped_and_waits_for_the_users_approval(w):
    _add_action_footage(w)
    w.mp.setenv("FAKE_HOLD", "8")
    w.mp.setenv("FAKE_HOLD_OVERFILL", "1")  # Claude fills more than the 8 s limit allows
    assert w.run()["state"] == "done"
    d = w.load(f"parts/{w.sid}/plans/gap_schedule.json")["decisions"][0]
    assert d["needs_approval"] and d["final_gap_seconds"] == pytest.approx(8.0, abs=0.05) and d["requested_gap_seconds"] > 10.0
    plan = w.load("plans/draft/master_editing_plan.json")
    assert plan["approval_requests"] and plan["approval_requests"][0]["capped_at_seconds"] == pytest.approx(8.0, abs=0.05)
    report = w.load("plans/draft/review_report.json")
    assert any(c["id"].startswith("gap_needs_approval") and c["status"] == "warn" for c in report["checks"]), "not a hard block: a warning that asks for approval"
    assert report["summary"]["failed"] == 0


def test_no_hold_grows_without_real_action_footage(w):
    w.mp.setenv("FAKE_HOLD", "30")  # Claude proposes a hold, but the footage is only 15 s: nothing overflows the window
    assert w.run()["state"] == "done"
    sched = w.load(f"parts/{w.sid}/plans/gap_schedule.json")
    assert sched["decisions"] and not sched["decisions"][0]["stretched"] and sched["decisions"][0]["final_gap_seconds"] == GAP
    pacing = w.load(f"parts/{w.sid}/plans/voice_pacing_plan.json")
    assert _tl(w)["added_seconds"] == pytest.approx(pacing["proposed_added_duration_seconds"]) and _tl(w)["render_status"] != "final_rendered"


def test_a_second_build_reuses_the_media_already_in_premiere(w):
    assert w.run()["state"] == "done"
    first = w.premiere.requests[-1][1]
    assert first["changed"] == []
    media = {first["voices"][0]["path"]} | {s["path"] for s in first["shots"]}
    assert w.run(force="execute")["state"] == "done"
    second = w.premiere.requests[-1][1]
    assert second["changed"] == [], "every file is unchanged, so none is refreshed or imported again"
    voice = Path(first["voices"][0]["path"])  # a file that changed on disk is not reused
    os.utime(voice, ns=(voice.stat().st_atime_ns, voice.stat().st_mtime_ns + 5_000_000_000))
    assert w.run(force="execute")["state"] == "done"
    third = w.premiere.requests[-1][1]
    assert third["changed"] == [str(voice)], "only the file that really changed on disk is listed"
    log = _log(w)
    assert [x["attempt"] for x in log] == [1, 2, 3] and all(x["ok"] for x in log)


def test_a_damaged_voice_stops_the_build_and_the_failure_is_logged_verbatim(w):
    assert w.run()["state"] == "done"
    builds = w.premiere.commands.count("buildSequence")
    wav = w.dir / "parts" / w.sid / "audio" / "edited_voice.wav"
    data = bytearray(wav.read_bytes())
    for i in range(40000, 40400):  # damage a stretch of narration, keep the length
        data[i] ^= 0x55
    wav.write_bytes(bytes(data))
    t = w.run(force="execute")
    assert t["state"] == "failed" and t["error"]["code"] == "voice_check_failed"
    assert w.premiere.commands.count("buildSequence") == builds, "nothing was sent to Premiere"
    log = _log(w)
    assert log[-1]["ok"] is False and log[-1]["error"]["code"] == "voice_check_failed" and log[-1]["error"]["message"] == t["error"]["message"]


def test_a_build_that_premiere_cannot_finish_is_logged_with_its_error(w):
    w.premiere.drop_clips = 2
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "premiere_incomplete"
    log = _log(w)
    assert len(log) == 1 and log[0]["ok"] is False and log[0]["error"]["code"] == "premiere_incomplete" and "clips" in log[0]["error"]["message"]
    assert not (w.dir / "premiere" / "media_registry.json").exists(), "a failed build does not mark media as already imported"


def test_the_positions_premiere_reports_are_checked_against_the_plan_in_frames():
    from app.build.stages.execute import verify_positions

    shots = [{"shot_id": "s1", "start_seconds": 10.0, "end_seconds": 14.0}, {"shot_id": "s2", "start_seconds": 14.0, "end_seconds": 20.0}]
    payload = {"shots": shots, "voices": [{"part_id": "p", "global_start_seconds": 0.0}]}
    ok = {"video_positions": [{"start": 10.0, "end": 14.0}, {"start": 14.0, "end": 20.0}], "audio_positions": [{"start": 0.0, "end": 60.0}]}
    assert verify_positions(payload, ok, 25.0, 1.0)["ok"]
    late = {**ok, "video_positions": [{"start": 10.0, "end": 14.0}, {"start": 14.1, "end": 20.0}]}  # 2.5 frames late at 25 fps
    r = verify_positions(payload, late, 25.0, 1.0)
    assert not r["ok"] and r["drifts"][0]["label"] == "s2 start"
    assert verify_positions(payload, {"clips_placed": 2}, 25.0, 1.0) is None, "an older panel that reports no positions is not an error"


def test_running_the_picture_step_again_does_not_add_the_extra_gap_twice(w):
    """The rendered voice of an earlier run already holds the longer gap: the step must measure against the BASE voice, never against that one."""
    _add_action_footage(w)
    w.mp.setenv("FAKE_HOLD", "30")
    assert w.run()["state"] == "done"
    first_tl, first_gap = _tl(w), w.load(f"parts/{w.sid}/plans/gap_schedule.json")["decisions"][0]
    assert first_gap["stretched"]
    assert w.run(force="visual_plan")["state"] == "done"
    assert w.states() == {s: "done" for s in STAGES}, "validation still passes"
    again_tl, again_gap = _tl(w), w.load(f"parts/{w.sid}/plans/gap_schedule.json")["decisions"][0]
    assert again_gap["stretched"] and again_gap["final_gap_seconds"] == pytest.approx(first_gap["final_gap_seconds"], abs=0.02)
    assert again_tl["edited_duration_seconds"] == pytest.approx(first_tl["edited_duration_seconds"], abs=0.02), "the part is not longer after the second run"
    assert again_tl["added_seconds"] == pytest.approx(first_tl["added_seconds"], abs=0.02)


def test_an_old_project_without_holds_keeps_its_voice_untouched_by_the_picture_step(w):
    """A project made before holds existed (no `holds` in the pacing plan): the scheduler never changes or re-renders its voice."""
    assert w.run()["state"] == "done"
    plan_path = w.dir / "parts" / w.sid / "plans" / "voice_pacing_plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    plan.pop("holds", None)  # exactly what an older plan looks like
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    before = _tl(w)
    old_anchors = [{k: v for k, v in a.items() if k not in ("gap_id", "role")} for a in before["anchors"]]  # and an older rendered timeline
    before["anchors"] = old_anchors
    (w.dir / "parts" / w.sid / "plans" / "voice_timeline.json").write_text(json.dumps(before), encoding="utf-8")
    assert w.run(force="visual_plan")["state"] == "done"
    after = _tl(w)
    assert after["revision"] == before["revision"] and after["added_seconds"] == pytest.approx(before["added_seconds"]), "no second pass over the gaps"
    assert after["edited_duration_seconds"] == pytest.approx(before["edited_duration_seconds"])


def test_a_build_whose_positions_cannot_be_verified_is_not_reported_as_a_success(w):
    w.premiere.report_positions = False  # an older panel, or Premiere that did not return the data
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "timestamp_unverified"
    assert "could not be verified" in t["error"]["message"]
    record = w.load("premiere/execution.json")
    assert record["status"] == "built_unverified" and record["timestamp_check"]["ok"] is None
    log = _log(w)
    assert log[-1]["ok"] is False and log[-1]["status"] == "built_unverified" and log[-1]["error"]["code"] == "timestamp_unverified"


def test_a_build_with_a_drifting_position_fails_with_the_numbers(w):
    orig = w.premiere.request

    async def drifting(cmd, args=None, timeout=15):
        out = await orig(cmd, args, timeout)
        if cmd == "buildSequence":
            out["video_positions"][0]["start"] += 0.2  # 5 frames at 25 fps
        return out

    w.app.state.bridge.request = drifting
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "timestamp_drift"
    assert _log(w)[-1]["error"]["code"] == "timestamp_drift"


def test_an_old_plan_without_fps_takes_the_frame_rate_of_its_footage(w):
    from types import SimpleNamespace

    from app.build.stages.execute import plan_fps

    assert w.run()["state"] == "done"
    paths = SimpleNamespace(footage_analysis=lambda part_id: w.dir / "parts" / part_id / "analysis" / "footage_analysis.json")
    old_plan = {k: v for k, v in w.load("plans/approved/master_editing_plan.json").items() if k != "fps"}
    assert plan_fps(paths, old_plan, w.sid) == 25.0  # the test clips are 25 fps
    assert plan_fps(paths, {"fps": {w.sid: 30.0}}, w.sid) == 30.0


# ------------------------------------------------------------------ regression: duplicate part_id, lost shots, and approval of a plan with no picture
def test_every_step_refuses_a_part_that_appears_twice_before_it_becomes_a_dict():
    from app.build.stages.action import validate_sequences
    from app.build.stages.pacing import validate_grouped
    from app.build.stages.story import validate_story
    from app.build.stages.visual import validate_visual

    dup = {"parts": [{"part_id": "p", "beats": [], "grouped": [], "sequences": []}, {"part_id": "p", "beats": [], "grouped": [], "sequences": []}]}
    calls = [lambda: validate_visual(dup, {"p": {}}, {"p": {}}), lambda: validate_sequences(dup, {"p": set()}, {"p": {}}),
             lambda: validate_grouped(dup, {"p": set()}, {"sentence_gap_seconds": 5.5}), lambda: validate_story(dup, {"p": []})]
    for call in calls:
        with pytest.raises(ValueError, match="more than once"):
            call()
    ok = {"parts": [{"part_id": "p", "beats": []}]}
    validate_visual(ok, {"p": {}}, {"p": {}})  # one entry per part is still accepted


def test_the_integrity_report_tells_a_full_window_from_a_lost_shot():
    from app.build.stages.visual import integrity_report

    full = {"beat_id": "b1", "claude": 3, "placed": 2, "room_left": 0.3}  # the window is full: the third shot legitimately did not fit
    lost = {"beat_id": "b2", "claude": 2, "placed": 0, "room_left": 14.0}  # nothing placed although the window was free
    r = integrity_report({"beats": 2, "shots": 5}, {"beats": 2, "shots": 5}, [full, lost], 1.0)
    assert [d["beat_id"] for d in r["dropped_for_timeline_limit"]] == ["b1"] and [x["beat_id"] for x in r["lost"]] == ["b2"]
    assert r["claude_shots"] == 5 and r["placed_shots"] == 2
    r = integrity_report({"beats": 13, "shots": 22}, {"beats": 1, "shots": 2}, [], 1.0)  # the 20-of-22 case
    assert r["lost"][0]["type"] == "overwritten" and "22 shots in 13" in r["lost"][0]["detail"]
    assert integrity_report({"beats": 1, "shots": 2}, {"beats": 1, "shots": 2}, [{"beat_id": "b", "claude": 2, "placed": 2, "room_left": 4.0}], 1.0)["lost"] == []


def test_claude_splitting_the_parts_is_sent_back_and_no_shot_is_lost(w):
    w.mp.setenv("FAKE_SPLIT_PARTS", "1")
    t = w.run()
    assert t["state"] == "done", t
    visual_calls = [x for x in w.log() if x["stage"] == "visual_plan"]
    assert len(visual_calls) == 2 and visual_calls[1]["correction"] is True, "the first answer was refused and Claude was asked again"
    vp = w.load(f"parts/{w.sid}/plans/visual_plan.json")
    assert vp["integrity"]["lost"] == [] and vp["integrity"]["claude_shots"] == vp["integrity"]["placed_shots"] + sum(d["shots"] for d in vp["integrity"]["dropped_for_timeline_limit"])
    assert len(vp["shots"]) == 3  # the three test clips, each once


def test_even_if_the_validator_missed_it_the_plan_is_not_saved_with_lost_shots(w, monkeypatch):
    from app.build.stages import common

    monkeypatch.setattr(common, "reject_duplicate_parts", lambda data: None)  # the first line of defence is switched off
    w.mp.setenv("FAKE_SPLIT_PARTS", "1")
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "visual_plan_integrity"
    assert "kept" in t["error"]["message"] or "returned" in t["error"]["message"]
    assert w.premiere.commands == [] and w.states()["review"] != "done" and w.states()["execute"] != "done"


def test_a_plan_with_almost_no_picture_is_not_approved_automatically(w):
    w.mp.setenv("FAKE_NO_SHOTS", "1")
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "coverage_too_low"
    assert w.stage("review")["error"]["details"]["coverage_percent"] < 10.0 and w.states()["execute"] != "done"
    assert w.premiere.commands == [], "nothing was sent to Premiere"
    assert not (w.dir / "plans" / "approved" / "approval.json").exists()
    # the project's own setting can lower the bar (the user knowingly builds with footage missing)
    settings = w.dir / "settings.json"
    cfg = json.loads(settings.read_text(encoding="utf-8"))
    cfg.setdefault("build", {})["min_auto_approve_coverage_percent"] = 0
    settings.write_text(json.dumps(cfg), encoding="utf-8")
    assert w.run(force="review")["state"] == "done" and (w.dir / "plans" / "approved" / "approval.json").exists()
