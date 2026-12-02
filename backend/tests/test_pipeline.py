import json
import math
import os
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.ai import claude_runner
from app.build import asr
from app.build.stages import footage as footage_stage
from app.premiere.bridge import PremiereBridge

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe are required")

FAKE = Path(__file__).with_name("fake_claude.py")
RATE = 16000
SENTENCES = 10  # each: 3.0 s of speech + 0.5 s of silence  ->  35.0 s of voice
VOICE_SECONDS = SENTENCES * 3.5
STAGES = ["transcribe", "story_map", "pacing_pass_a", "footage_index", "pacing_pass_b", "voice_timeline", "action_sequence", "visual_plan", "sequence_review", "validate", "review", "execute"]
GAP = 5.5  # the user's rule: seconds between two sentences
EXISTING = 0.6  # the recorded voice already has 0.6 s between sentences


# ------------------------------------------------------------------ test world
def make_wav(path: Path, sentences: int = SENTENCES, tone_hz: int = 440) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = bytearray()
    for _ in range(sentences):
        frames += b"".join(int(0.5 * 32767 * math.sin(2 * math.pi * tone_hz * i / RATE)).to_bytes(2, "little", signed=True) for i in range(int(RATE * 3.0)))
        frames += b"\x00\x00" * int(RATE * 0.5)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return path


def make_clip(path: Path, seconds: float, color: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=25:d={seconds}", "-pix_fmt", "yuv420p", str(path)], check=True)


def speech_script(sentences: int = SENTENCES):
    out = []
    for i in range(sentences):
        s = i * 3.5
        words = [SimpleNamespace(start=s + 0.05, end=s + 0.95, word=" The", probability=0.95), SimpleNamespace(start=s + 1.05, end=s + 1.95, word=" lion", probability=0.95),
                 SimpleNamespace(start=s + 2.05, end=s + 2.95, word=" rests.", probability=0.95)]
        out.append(SimpleNamespace(start=s + 0.05, end=s + 2.95, text=" The lion rests.", avg_logprob=-0.1, no_speech_prob=0.01, words=words))
    return out


class FakeAsr:
    def __init__(self):
        self.calls = 0

    def transcribe(self, path, language="en"):
        self.calls += 1
        return iter(speech_script()), SimpleNamespace(duration=VOICE_SECONDS, language="en", language_probability=0.99)

    def provenance(self):
        return {"engine": "fake-asr", "version": "0", "model": "fake", "device": "cpu", "compute_type": "int8"}


class FakePremiere:
    def __init__(self):
        self.requests: list[tuple[str, dict]] = []
        self.block_open = False
        self.drop_clips = 0
        self.report_positions = True

    async def request(self, cmd, args=None, timeout=15):
        self.requests.append((cmd, args))
        if cmd == "openOrCreateProject":
            if self.block_open:
                return {"state": "blocked", "openProject": "Other.prproj"}
            self.open_path = args["path"]
            return {"state": "created", "path": args["path"]}
        if cmd == "ping":
            return {"app": "Premiere Pro", "version": "25.1", "project": Path(getattr(self, "open_path", "")).name, "sequence": None}
        if cmd == "buildSequence":
            out = {"clips_placed": len(args["shots"]) - self.drop_clips, "voices_placed": len(args["voices"]), "markers_added": len(args["markers"]), "warnings": [], "imported": 0, "reused": 0}
            if self.report_positions:
                out["video_positions"] = [{"start": s["start_seconds"], "end": s["end_seconds"]} for s in sorted(args["shots"], key=lambda x: x["start_seconds"])]
                out["audio_positions"] = [{"start": v["global_start_seconds"], "end": v["global_start_seconds"] + v["duration_seconds"]} for v in args["voices"]]
            return out
        raise AssertionError(cmd)

    @property
    def commands(self):
        return [c for c, _ in self.requests]


class World:
    pass


@pytest.fixture()
def w(tmp_path, monkeypatch):
    """The world of an older project: it keeps the behaviour from before milestone 2 (mode legacy)."""
    yield from _world(tmp_path, monkeypatch, milestone2=False)


@pytest.fixture()
def m2(tmp_path, monkeypatch):
    """The same world as a milestone-2 project (what a new project is): Own / Stock sources and a climax guide."""
    yield from _world(tmp_path, monkeypatch, milestone2=True)


def _world(tmp_path, monkeypatch, milestone2):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude.cmd").write_text(f'@echo off\r\n"{sys.executable}" "{FAKE}" %*\r\n')
    home = tmp_path / "home"
    home.mkdir()
    for k, v in {"USERPROFILE": home, "LOCALAPPDATA": home / "local", "APPDATA": home / "roaming"}.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), str(Path(shutil.which("ffmpeg")).parent), os.path.join(os.environ.get("SystemRoot", "C:/Windows"), "System32")]))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "claude.log"))
    monkeypatch.setenv("FAKE_CLAUDE_STATE", str(tmp_path / "claude.state"))
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "boot"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", None)
    monkeypatch.setattr(claude_runner, "BACKOFF_BASE", 0.0)

    asr_engine = FakeAsr()
    monkeypatch.setattr(asr, "engine_installed", lambda: True)
    monkeypatch.setattr(asr, "get_engine", lambda progress=None: asr_engine)
    premiere = FakePremiere()
    monkeypatch.setattr(PremiereBridge, "connected", property(lambda self: True))

    from app.main import create_app

    app = create_app()
    monkeypatch.setattr(app.state.bridge, "request", premiere.request)
    with TestClient(app) as c:
        o = World()
        o.c, o.app, o.tp, o.mp, o.asr, o.premiere = c, app, tmp_path, monkeypatch, asr_engine, premiere
        c.post("/api/v1/workspace/select", json={"path": str(tmp_path / "ws")})
        o.pid = c.post("/api/v1/projects", json={"name": "Savuti"}).json()["project"]["project_id"]
        assert c.put("/api/v1/claude", json={"mode": "cli"}).json()["status"]["state"] == "online"

        def add_part(name="one"):
            folder = tmp_path / "footage" / name
            for i, (secs, color) in enumerate([(4, "green"), (6, "yellow"), (5, "brown")]):
                make_clip(folder / f"clip{i}.mp4", secs, color)
            voice = make_wav(tmp_path / "voice" / f"{name}.wav")
            r = c.post(f"/api/v1/projects/{o.pid}/segments", json={"footage_folder": str(folder), "voice_over": str(voice)})
            assert r.status_code == 200
            sid = r.json()["segments"][-1]["segment_id"]
            # a new project works in milestone 2: every part needs a climax guide before the pipeline may run
            assert c.put(f"/api/v1/projects/{o.pid}/segments/{sid}/climax", json={"description": "The pride stalks, closes in and takes down the prey."}).status_code == 200
            return voice, sid

        o.add_part = add_part
        o.voice, o.sid = add_part()
        if not milestone2:  # an older project: the part list was saved before milestone 2 existed
            mf = tmp_path / "ws" / "projects" / o.pid / "media.json"
            raw = json.loads(mf.read_text(encoding="utf-8"))
            raw["mode"] = "legacy"
            mf.write_text(json.dumps(raw), encoding="utf-8")
        o.dir = tmp_path / "ws" / "projects" / o.pid

        def run(force=None, timeout=90):
            r = c.post(f"/api/v1/projects/{o.pid}/build/run", json={"force_stage": force} if force else {})
            assert r.status_code == 200, r.text
            return wait(r.json()["id"], timeout)

        def wait(task_id, timeout=90):
            end = time.time() + timeout
            while time.time() < end:
                t = c.get(f"/api/v1/tasks/{task_id}").json()
                if t["state"] not in ("queued", "running"):
                    return t
                time.sleep(0.05)
            raise AssertionError("pipeline did not finish")

        def states():
            return {s["id"]: s["state"] for s in c.get(f"/api/v1/projects/{o.pid}/build/pipeline").json()["stages"]}

        def stage(sid):
            return next(s for s in c.get(f"/api/v1/projects/{o.pid}/build/pipeline").json()["stages"] if s["id"] == sid)

        def log():
            p = tmp_path / "claude.log"
            return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

        def counts():
            out = {}
            for x in log():
                out[x["stage"]] = out.get(x["stage"], 0) + 1
            return out

        def load(rel):
            return json.loads((o.dir / rel).read_text(encoding="utf-8"))

        o.run, o.wait, o.states, o.stage, o.log, o.counts, o.load = run, wait, states, stage, log, counts, load
        yield o


# ------------------------------------------------------------------ the whole flow
def test_full_pipeline_end_to_end(w):
    t = w.run()
    assert t["state"] == "done" and t["result"] == {"completed": True}
    assert w.states() == {s: "done" for s in STAGES}

    # --- Claude was driven with the chosen model/effort; tools only for the footage stage
    assert w.counts() == {"story_map": 1, "story_sfx_tags": 1, "pacing_pass_a": 1, "footage_index": 1, "pacing_pass_b": 1, "action_sequence": 1, "visual_plan": 1, "sequence_review": 2}  # the whole-cut review and the picture check of the cuts
    for call in w.log():
        a = call["args"]
        # Settings say Medium, but the picture-planning steps never run below High
        assert a[a.index("--model") + 1] == "claude-sonnet-5-5"
        assert a[a.index("--effort") + 1] == ("high" if call["stage"] in ("action_sequence", "visual_plan") else "medium")
        reads = a[a.index("--tools") + 1] == "Read"
        if call["stage"] == "footage_index":
            assert reads
        elif call["stage"] != "sequence_review":  # the review reads pictures only in its cut check
            assert not reads
    assert any((w.dir / "ai" / "calls").glob("story_map_*.json")), "every Claude call must be saved"

    # --- story: beats cover the transcript completely and in order
    beats = w.load(f"parts/{w.sid}/analysis/narrative_beats.json")["beats"]
    assert [b["beat_id"] for b in beats] == ["b01", "b02", "b03", "b04", "b05"]
    assert beats[0]["source_audio_start_seconds"] == pytest.approx(0.05) and beats[-1]["source_audio_end_seconds"] == pytest.approx(VOICE_SECONDS - 0.55)
    assert w.load("analysis/master_story_map.json")["logline"].startswith("A pride")

    # --- pauses: the sentence rule. Every sentence boundary is 5.5 s apart except the 3 supporting-sentence groups Claude chose
    plan_a, plan = w.load(f"parts/{w.sid}/plans/pacing_pass_a.json"), w.load(f"parts/{w.sid}/plans/voice_pacing_plan.json")
    al = w.load(f"parts/{w.sid}/transcription/audio_alignment.json")
    safe = {g["gap_id"] for g in al["gaps"] if g["silence_confirmed"]}
    assert plan_a["pass"] == "A" and plan["pass"] == "B" and plan["revision"] == 2
    assert all(p["gap_id"] in safe for p in plan["pauses"]) and len(plan["pauses"]) == 9
    grouped = {g["gap_id"]: g for g in plan["grouped_boundaries"]}
    assert len(grouped) == 3 and {g["gap_id"] for g in plan_a["grouped_boundaries"]} == set(grouped), "pass B retunes the same groups, it does not change them"
    full = [p for p in plan["pauses"] if p["gap_id"] not in grouped]
    assert len(full) == 6 and all(p["kind"] == "sentence" and p["resulting_gap_seconds"] == pytest.approx(GAP) for p in full)
    assert all(p["kind"] == "grouped" and p["resulting_gap_seconds"] < GAP for p in plan["pauses"] if p["gap_id"] in grouped)
    assert plan_a["proposed_added_duration_seconds"] == pytest.approx(6 * (GAP - EXISTING) + 3 * 0.4)
    assert plan["proposed_added_duration_seconds"] == pytest.approx(6 * (GAP - EXISTING) + 0.9 + 0.4 + 0.4)  # pass B lengthened the first group by 0.5
    assert all(p["acoustic_safety"] == "safe" and p["locked"] is False for p in plan["pauses"])
    ADDED = 6 * (GAP - EXISTING) + 1.7
    EDITED = VOICE_SECONDS + ADDED

    # --- footage: real ffprobe facts + Claude's description of sampled frames
    fa = w.load(f"parts/{w.sid}/analysis/footage_analysis.json")
    assert fa["totals"]["clips"] == 3 and fa["totals"]["analyzed"] == 3 and fa["evidence_type"] == "sampled_frames"
    clip0 = fa["clips"][0]["analysis"]
    assert [m["phase"] for m in clip0["moments"]] == ["approach", "pursuit"] and clip0["moments"][0]["moment_id"].endswith(".m1") and len(clip0["usable_segments"]) == 1
    assert len(fa["clips"][0]["frame_times_seconds"]) >= 4, "footage is sampled densely enough to follow the action"
    assert sorted(round(c["duration_seconds"]) for c in fa["clips"]) == [4, 5, 6] and all(c["width"] == 320 and c["fps"] == 25 for c in fa["clips"])
    assert fa["totals"]["usable_seconds"] == pytest.approx(12.0, abs=0.2)

    # --- edited voice: new WAV, exactly source + pauses, narration untouched
    tl = w.load(f"parts/{w.sid}/plans/voice_timeline.json")
    assert tl["source_duration_seconds"] == pytest.approx(35.0) and tl["edited_duration_seconds"] == pytest.approx(EDITED)
    assert tl["verification"] == {"duration_matches": True, "narration_bit_exact": True, "expected_frames": round(EDITED * RATE), "written_frames": round(EDITED * RATE)}
    assert tl["render_status"] == "approved_rendered"
    with wave.open(str(w.dir / "parts" / w.sid / "audio" / "edited_voice.wav")) as r:
        assert r.getnframes() == round(EDITED * RATE) and r.getframerate() == RATE
    with wave.open(str(w.voice)) as r:
        assert r.getnframes() == int(35.0 * RATE)  # the original is untouched
    assert w.load("plans/draft/master_voice_timeline.json")["total_duration_seconds"] == pytest.approx(EDITED)

    # --- picture: real clips only, no reuse, leftovers are explicit empty slots
    vp = w.load(f"parts/{w.sid}/plans/visual_plan.json")
    assert vp["shots"] and vp["unfilled_slots"]
    used = set()
    for s in vp["shots"]:
        assert Path(s["media_path"]).is_file() and s["evidence_type"] == "sampled_frames"
        assert s["media_id"] not in used, "a clip file was used twice"  # the user's rule: every clip once in the whole film
        used.add(s["media_id"])
    filled = sum(s["edited_part_end_seconds"] - s["edited_part_start_seconds"] for s in vp["shots"])
    empty = sum(u["duration_seconds"] for u in vp["unfilled_slots"])
    assert filled == pytest.approx(12.0, abs=0.25) and filled + empty == pytest.approx(EDITED, abs=0.5)
    assert all(u["type"] == "unfilled_visual_slot" and u["desired_visual"] for u in vp["unfilled_slots"])
    assert w.load("plans/draft/missing_footage.json")["slots"] == vp["unfilled_slots"]

    # --- the visual expert: action sequences first, then shots that follow them, then a review of the whole cut
    aq = w.load(f"parts/{w.sid}/plans/action_sequences.json")
    assert aq["skill"] == "wildlife-visual-sequence-planner" and len(aq["sequences"]) == 1 and aq["sequences"][0]["event_verification"] == "same_event_likely"
    assert [st["phase"] for st in aq["sequences"][0]["steps"]] == ["approach", "pursuit"] and len(aq["sequences"][0]["steps"][1]["moment_ids"]) == 4 and aq["sequences"][0]["missing_phases"][0]["phase"] == "outcome"
    assert set(aq["moment_index"]) == {m["moment_id"] for c in fa["clips"] for m in c["analysis"]["moments"]} and aq["unassigned_moment_ids"] == []
    ranks = ["approach", "pursuit"]
    phases = [ranks.index(s["phase"]) for s in sorted(vp["shots"], key=lambda x: x["edited_part_start_seconds"])]
    assert phases == sorted(phases), "the event only moves forward in the finished cut"
    assert all(s["sequence_id"] == "s1" and s["sequence_role"] == "main_action" and s["screen_direction"] == "left_to_right" and s["moment_id"] for s in vp["shots"])
    assert vp["shots"][0]["continuity_with_previous"] == "first shot" and vp["unfilled_slots"][0]["missing_phases"] == [{"sequence_id": "s1", "phase": "outcome", "note": "no kill was filmed"}]
    sr = w.load("plans/draft/sequence_review.json")
    assert sr["verdict"] == "acceptable" and sr["counts"] == {"major": 0, "warn": 0, "info": 2} and {i["source"] for i in sr["issues"]} == {"code", "claude"}
    assert {i["type"] for i in sr["issues"]} == {"pacing", "missing_bridge"}

    # --- validation and the recorded automatic approval
    report = w.load("plans/draft/review_report.json")
    assert report["summary"]["failed"] == 0 and report["status"] == "completed"
    checks = {c["id"]: c for c in report["checks"]}
    assert checks[f"sentence_gap_rule_{w.sid}"]["status"] == "pass" and checks["sequence_review"]["status"] == "pass"
    approval = w.load("plans/approved/approval.json")
    assert approval["approved_by"] == "auto_policy" and approval["review_state"] == "auto_approved"
    assert (w.dir / "plans" / "approved" / "master_editing_plan.json").exists()

    # --- Premiere got the approved plan
    assert w.premiere.commands == ["openOrCreateProject", "ping", "buildSequence"]  # open the project, make sure the panel is back on it, then build
    payload = w.premiere.requests[-1][1]
    assert len(payload["voices"]) == 1 and payload["voices"][0]["path"].endswith("edited_voice.wav") and payload["voices"][0]["global_start_seconds"] == 0
    assert len(payload["shots"]) == len(vp["shots"]) and payload["keep_clip_audio"] is False
    names = [m["name"] for m in payload["markers"]]
    assert names.count("EMPTY - add footage") == len(vp["unfilled_slots"]) and names.count("Narration pause") == 9
    assert [s["start_seconds"] for s in payload["shots"]] == sorted(s["start_seconds"] for s in payload["shots"])
    ex = w.load("premiere/execution.json")
    assert ex["status"] == "completed" and ex["clips_placed"] == len(vp["shots"]) and ex["sequence_name"].startswith("Savuti - ")


def test_second_run_reuses_everything_and_spends_nothing(w):
    w.run()
    calls, asr_calls, requests = w.counts(), w.asr.calls, len(w.premiere.requests)
    t = w.run()
    assert t["state"] == "done" and w.counts() == calls and w.asr.calls == asr_calls and len(w.premiere.requests) == requests
    assert w.states() == {s: "done" for s in STAGES}


# ------------------------------------------------------------------ stop at the failure, resume from it
def test_failure_stops_the_flow_and_retry_continues_from_that_step(w):
    w.mp.setenv("FAKE_CLAUDE_FAIL", json.dumps({"footage_index": {"times": 1, "kind": "usage_limit"}}))
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "claude_usage_limit"
    st = w.states()
    assert [st[s] for s in STAGES[:3]] == ["done", "done", "done"] and st["footage_index"] == "failed"
    assert all(st[s] == "pending" for s in STAGES[4:]), "steps that were never reached must not run"
    assert "pacing_pass_b" in st and w.counts().get("pacing_pass_b") is None and w.counts().get("visual_plan") is None
    err = w.stage("footage_index")["error"]
    assert err["code"] == "claude_usage_limit" and w.stage("footage_index")["attempts"] == 1
    assert w.premiere.requests == []

    before = w.counts()
    w.mp.delenv("FAKE_CLAUDE_FAIL")
    t = w.run()  # the "run again" button: continues from the failed step, to the very end
    assert t["state"] == "done" and w.states() == {s: "done" for s in STAGES}
    after = w.counts()
    assert after["story_map"] == before["story_map"] == 1 and after["pacing_pass_a"] == 1, "finished steps must not be redone"
    assert after["footage_index"] == 2 and after["pacing_pass_b"] == 1 and w.stage("footage_index")["attempts"] == 2
    assert w.stage("footage_index")["error"] is None and w.asr.calls == 1


def test_clip_level_resume_keeps_clips_already_analysed(w):
    w.mp.setattr(footage_stage, "BATCH_SIZE", 1)
    w.mp.setenv("FAKE_CLAUDE_FAIL", json.dumps({"footage_index": {"after": 1, "times": 1, "kind": "usage_limit"}}))
    assert w.run()["state"] == "failed"
    cached = [json.loads(p.read_text())["status"] for p in (w.dir / "parts" / w.sid / "analysis" / "clips").glob("*.json")]
    assert sorted(cached) == ["analyzed", "probed", "probed"]
    w.mp.delenv("FAKE_CLAUDE_FAIL")
    assert w.run()["state"] == "done"
    assert w.counts()["footage_index"] == 4  # 1 ok + 1 failed + the 2 remaining clips (not 3)
    assert w.load(f"parts/{w.sid}/analysis/footage_analysis.json")["totals"]["analyzed"] == 3


def test_claude_corrects_a_rejected_answer_once_then_it_is_accepted(w):
    w.mp.setenv("FAKE_CLAUDE_FAIL", json.dumps({"story_map": {"times": 1, "kind": "invalid"}}))
    assert w.run()["state"] == "done"
    story_calls = [x for x in w.log() if x["stage"] == "story_map"]
    assert len(story_calls) == 2 and story_calls[1]["correction"] is True
    rejected = [json.loads(p.read_text()) for p in (w.dir / "ai" / "calls").glob("story_map_*_a1.json")]
    assert rejected and "cover" in rejected[0]["rejected_reason"].lower()


def test_persistently_invalid_answers_fail_the_step_with_the_reason_and_can_be_retried(w):
    w.mp.setenv("FAKE_CLAUDE_FAIL", json.dumps({"story_map": {"times": 3, "kind": "invalid"}}))
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "claude_invalid_output"
    assert w.counts()["story_map"] == 3 and w.states()["story_map"] == "failed" and w.states()["pacing_pass_a"] == "pending"
    assert "stopped" not in json.dumps(w.stage("story_map")["error"]) and "reason" in w.stage("story_map")["error"]["details"]
    w.mp.delenv("FAKE_CLAUDE_FAIL")
    assert w.run()["state"] == "done"


def test_transient_overload_is_retried_inside_the_call(w):
    w.mp.setenv("FAKE_CLAUDE_FAIL", json.dumps({"story_map": {"times": 2, "kind": "overloaded"}}))
    assert w.run()["state"] == "done"
    assert w.counts()["story_map"] == 3 and w.stage("story_map")["attempts"] == 1  # one stage attempt, three CLI invocations


# ------------------------------------------------------------------ stale detection, redo
def test_changing_a_voice_file_makes_that_work_stale(w):
    w.run()
    make_wav(w.voice, tone_hz=550)  # same length, different audio
    st = w.states()
    assert st["transcribe"] == "stale" and all(st[s] == "stale" for s in STAGES[1:] if s != "footage_index")
    assert st["footage_index"] == "done", "footage analysis does not depend on the voice"
    before = w.counts()
    assert w.run()["state"] == "done"
    assert w.asr.calls == 2 and w.counts()["story_map"] == before["story_map"] + 1 and w.counts()["footage_index"] == before["footage_index"]


def test_changing_the_claude_model_makes_claude_work_stale_but_not_transcription(w):
    w.run()
    assert w.c.put("/api/v1/claude", json={"mode": "cli", "model": "claude-opus-5-5", "effort": "high"}).json()["model"] == "claude-opus-5-5"
    st = w.states()
    assert st["transcribe"] == "done" and st["story_map"] == "stale" and st["footage_index"] == "stale" and st["voice_timeline"] == "stale"
    w.run()
    assert w.asr.calls == 1
    last = [x for x in w.log() if x["stage"] == "story_map"][-1]["args"]
    assert last[last.index("--model") + 1] == "claude-opus-5-5" and last[last.index("--effort") + 1] == "high"


def test_redo_with_identical_result_leaves_later_steps_untouched(w):
    w.run()
    calls, reqs = w.counts(), len(w.premiere.requests)
    assert w.run(force="pacing_pass_a")["state"] == "done"
    after = w.counts()
    assert after["pacing_pass_a"] == calls["pacing_pass_a"] + 1
    assert all(after[s] == calls[s] for s in calls if s != "pacing_pass_a") and len(w.premiere.requests) == reqs


def test_redo_with_a_different_result_makes_dependents_stale_and_reruns_them_to_the_end(w):
    w.run()
    calls, reqs, first_seq = w.counts(), len(w.premiere.requests), w.premiere.requests[-1][1]["sequence_name"]
    w.mp.setenv("FAKE_PAUSE_SECONDS", "1.4")  # a different proposal for the supporting sentences
    assert w.run(force="pacing_pass_a")["state"] == "done"
    after = w.counts()
    assert after["pacing_pass_a"] == calls["pacing_pass_a"] + 1 and after["pacing_pass_b"] == calls["pacing_pass_b"] + 1
    assert after["action_sequence"] == calls["action_sequence"] + 1 and after["visual_plan"] == calls["visual_plan"] + 1
    assert after["story_map"] == calls["story_map"] and after["footage_index"] == calls["footage_index"]
    assert len(w.premiere.requests) == reqs + 3, "the Premiere step had to run again (open, ping, build)"
    assert w.load(f"parts/{w.sid}/plans/voice_pacing_plan.json")["proposed_added_duration_seconds"] == pytest.approx(6 * (GAP - EXISTING) + 1.3 + 0.8 + 0.8)
    assert w.load("premiere/execution.json")["sequence_name"] >= first_seq


# ------------------------------------------------------------------ interruption, cancel, blocked tools
def test_a_step_left_running_by_a_closed_app_shows_as_interrupted_not_done(w):
    w.run()
    p = w.dir / "pipeline.json"
    data = json.loads(p.read_text())
    data["stages"]["visual_plan"]["state"] = "running"
    p.write_text(json.dumps(data))
    assert w.states()["visual_plan"] == "interrupted"
    t = w.run()
    assert t["state"] == "done" and w.states()["visual_plan"] == "done"


def test_cancel_stops_before_the_next_step(w):
    w.mp.setenv("FAKE_SLEEP", "1.5")
    task = w.c.post(f"/api/v1/projects/{w.pid}/build/run", json={}).json()
    time.sleep(1.0)
    w.c.post(f"/api/v1/tasks/{task['id']}/cancel")
    t = w.wait(task["id"])
    assert t["state"] == "cancelled"
    st = w.states()
    assert st["transcribe"] == "done" and st["pacing_pass_a"] == "pending" and w.counts().get("pacing_pass_a") is None


def test_unlinked_claude_stops_at_the_first_claude_step_and_can_resume(w):
    w.c.put("/api/v1/claude", json={"mode": "none"})
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "capability_missing"
    st = w.states()
    assert st["transcribe"] == "done" and st["story_map"] == "failed" and st["pacing_pass_a"] in ("pending", "blocked")
    assert w.counts() == {} and w.premiere.requests == []  # nothing after the blocked step ran
    w.c.put("/api/v1/claude", json={"mode": "cli"})
    assert w.run()["state"] == "done" and w.asr.calls == 1


def test_api_key_mode_is_refused_honestly_for_the_pipeline(w):
    w.c.put("/api/v1/claude", json={"mode": "api"})
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] in ("capability_missing", "claude_mode_unsupported")


# ------------------------------------------------------------------ Premiere
def test_premiere_with_another_project_open_fails_only_that_step_and_retry_finishes_it(w):
    w.premiere.block_open = True
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "premiere_other_project_open"
    assert w.stage("execute")["error"]["details"]["open_project"] == "Other.prproj"
    assert [s for s, v in w.states().items() if v != "done"] == ["execute"]
    claude_before = w.counts()
    w.premiere.block_open = False
    assert w.run()["state"] == "done" and w.counts() == claude_before
    assert w.premiere.commands.count("buildSequence") == 1


def test_premiere_placing_fewer_clips_than_planned_is_not_reported_as_success(w):
    w.premiere.drop_clips = 1
    t = w.run()
    assert t["state"] == "failed" and t["error"]["code"] == "premiere_incomplete"
    assert w.states()["execute"] == "failed" and not (w.dir / "premiere" / "execution.json").exists()


# ------------------------------------------------------------------ several parts, and the saved state survives a restart
def test_two_parts_get_cumulative_global_offsets(w):
    _, sid2 = w.add_part("two")
    assert w.run()["state"] == "done"
    master = w.load("plans/draft/master_voice_timeline.json")
    assert [p["part_id"] for p in master["parts"]] == [w.sid, sid2]
    assert master["parts"][0]["global_start_seconds"] == 0 and master["parts"][1]["global_start_seconds"] == pytest.approx(master["parts"][0]["global_end_seconds"])
    plan = w.load("plans/draft/master_editing_plan.json")
    starts = [s["project_start_seconds"] for s in plan["shots"]]
    assert starts == sorted(starts) and {s["part_id"] for s in plan["shots"]} == {w.sid, sid2}
    assert master["total_duration_seconds"] == pytest.approx(sum(p["edited_part_duration_seconds"] for p in master["parts"]))
    assert len(w.premiere.requests[-1][1]["voices"]) == 2


def test_state_comes_from_files_so_a_new_server_sees_finished_work(w):
    w.run()
    from app.main import create_app

    app2 = create_app()
    app2.state.bridge.request = w.premiere.request
    with TestClient(app2) as c2:
        stages = c2.get(f"/api/v1/projects/{w.pid}/build/pipeline").json()["stages"]
        assert {s["id"]: s["state"] for s in stages} == {s: "done" for s in STAGES}
        out = c2.get(f"/api/v1/projects/{w.pid}/build/stages/story_map/output").json()
        assert out["story_map"]["logline"].startswith("A pride") and c2.get(f"/api/v1/projects/{w.pid}/build/stages/nope/output").status_code == 404


def test_run_with_no_parts_is_a_clear_error(w):
    pid2 = w.c.post("/api/v1/projects", json={"name": "Empty"}).json()["project"]["project_id"]
    r = w.c.post(f"/api/v1/projects/{pid2}/build/run", json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_parts"


# ------------------------------------------------------------------ pure logic
def test_story_validation_demands_full_ordered_coverage():
    from app.build.stages.story import validate_story

    segs = {"p": [{"segment_id": f"s{i}"} for i in range(1, 5)]}
    beat = lambda bid, a, z: {"beat_id": bid, "start_segment": a, "end_segment": z, "tension_level": 3}  # noqa: E731
    ok = {"parts": [{"part_id": "p", "beats": [beat("b1", "s1", "s2"), beat("b2", "s3", "s4")]}]}
    validate_story(ok, segs)
    for bad, msg in [
        ({"parts": [{"part_id": "p", "beats": [beat("b1", "s1", "s2")]}]}, "stop before"),
        ({"parts": [{"part_id": "p", "beats": [beat("b1", "s1", "s2"), beat("b2", "s4", "s4")]}]}, "without gaps"),
        ({"parts": [{"part_id": "p", "beats": [beat("b1", "s1", "s3"), beat("b2", "s3", "s4")]}]}, "without gaps"),
        ({"parts": [{"part_id": "p", "beats": [beat("b1", "s1", "s2"), beat("b1", "s3", "s4")]}]}, "twice"),
        ({"parts": [{"part_id": "p", "beats": [beat("b1", "s1", "s9"), beat("b2", "s3", "s4")]}]}, "does not exist"),
        ({"parts": []}, "missing"),
    ]:
        with pytest.raises(ValueError, match=msg):
            validate_story(bad, segs)


def test_sentence_rule_gives_every_safe_boundary_the_full_gap_and_grouped_ones_their_own():
    from app.build.stages.pacing import plan_gaps

    mk = lambda gid, existing, safe=True: {"gap_id": gid, "existing_gap_seconds": existing, "safe": safe}  # noqa: E731
    bs = [mk("g1", 0.6), mk("g2", 0.6), mk("g3", 0.6, safe=False), mk("g4", 6.0), mk("g5", 0.6)]
    out = {x["boundary"]["gap_id"]: x for x in plan_gaps(bs, {"g2": {"resulting_gap_seconds": 1.0}, "g5": {"resulting_gap_seconds": 0.2}}, 5.5)}
    assert out["g1"]["additional"] == 4.9 and out["g1"]["grouped"] is None
    assert out["g2"]["additional"] == 0.4 and out["g2"]["target"] == 1.0
    assert "g3" not in out, "a boundary the audio did not prove silent is never cut"
    assert out["g4"]["additional"] == 0.0, "a gap that is already longer than the rule is left alone"
    assert out["g5"]["additional"] == 0.0, "grouped below the existing gap means no extra pause"


def test_grouping_validation():
    from app.build.stages.pacing import validate_grouped

    cfg = {"sentence_gap_seconds": 5.5}
    safe = {"p": {f"g{i}" for i in range(1, 11)}}
    grp = lambda *ids, r=1.0: {"parts": [{"part_id": "p", "grouped": [{"gap_id": g, "resulting_gap_seconds": r, "pause_type": "breath", "reason": "x", "confidence": 0.5} for g in ids]}]}  # noqa: E731
    validate_grouped(grp("g1", "g2"), safe, cfg)
    validate_grouped(grp(), safe, cfg)
    with pytest.raises(ValueError, match="not a sentence boundary"):
        validate_grouped(grp("g99"), safe, cfg)
    with pytest.raises(ValueError, match="twice"):
        validate_grouped(grp("g1", "g1"), safe, cfg)
    with pytest.raises(ValueError, match="between 0 and 5.5"):
        validate_grouped(grp("g1", r=6.0), safe, cfg)
    with pytest.raises(ValueError, match="too many"):
        validate_grouped(grp(*[f"g{i}" for i in range(1, 8)]), safe, cfg)
    validate_grouped(grp("g1", "g2"), safe, cfg, locked={"p": {"g1", "g2"}})  # pass B: exactly the groups pass A made
    with pytest.raises(ValueError, match="no more, no fewer"):
        validate_grouped(grp("g1"), safe, cfg, locked={"p": {"g1", "g2"}})


def test_no_supporting_sentences_means_every_gap_is_full(w):
    w.mp.setenv("FAKE_NO_GROUPS", "1")
    assert w.run()["state"] == "done"
    # the footage shows a chase, so pass B is asked once whether any gap should hold real action; it proposes none here
    assert w.counts()["pacing_pass_a"] == 1 and w.counts()["pacing_pass_b"] == 1
    plan = w.load(f"parts/{w.sid}/plans/voice_pacing_plan.json")
    assert len(plan["pauses"]) == 9 and all(p["resulting_gap_seconds"] == pytest.approx(GAP) for p in plan["pauses"]) and plan["holds"] == []
    assert plan["proposed_added_duration_seconds"] == pytest.approx(9 * (GAP - EXISTING)) and w.states()["pacing_pass_b"] == "done"


def test_validation_fails_when_a_sentence_gap_is_not_5_5_seconds(w):
    w.run()
    p = w.dir / "parts" / w.sid / "plans" / "voice_pacing_plan.json"
    plan = json.loads(p.read_text())
    full = next(x for x in plan["pauses"] if x["kind"] == "sentence")
    full["additional_pause_seconds"] -= 1.0
    p.write_text(json.dumps(plan))
    t = w.run(force="validate")
    assert t["state"] == "failed" and t["error"]["code"] == "validation_failed"
    assert any(f["id"].startswith("sentence_gap_rule") for f in w.stage("validate")["error"]["details"]["failed"])


def test_picture_planning_steps_never_run_below_high_effort(w):
    r = w.app.state.build_services.runner
    assert r.config("story_map")[1] == "medium" and r.config("visual_plan")[1] == "high" and r.config("action_sequence")[1] == "high" and r.config("sequence_review")[1] == "medium"
    w.c.put("/api/v1/claude", json={"mode": "cli", "model": "claude-sonnet-5-5", "effort": "max"})
    assert r.config("visual_plan")[1] == "max", "a higher choice in Settings is respected"
    st = w.c.get(f"/api/v1/projects/{w.pid}/build/pipeline").json()
    assert st["claude_efforts"]["visual_plan"] == "max" and st["claude_efforts"]["story_map"] == "max"


def test_action_sequence_validation():
    from app.build.stages.action import validate_sequences

    moments = {"p": {"m1": {"clip_id": "c1"}, "m2": {"clip_id": "c2"}, "m3": {"clip_id": "c3"}}}
    beats = {"p": {"b1", "b2"}}
    step = lambda phase, *ids, role="main_action": {"phase": phase, "role": role, "moment_ids": list(ids)}  # noqa: E731
    seq = lambda steps, sid="s1", b=("b1",): {"sequence_id": sid, "title": "t", "kind": "hunt", "event_verification": "unverified", "beat_ids": list(b), "steps": steps}  # noqa: E731
    one = lambda *seqs: {"parts": [{"part_id": "p", "sequences": list(seqs)}]}  # noqa: E731
    validate_sequences(one(seq([step("approach", "m1"), step("reaction", "m2", role="reaction"), step("pursuit", "m3")])), beats, moments)
    with pytest.raises(ValueError, match="goes back"):
        validate_sequences(one(seq([step("pursuit", "m1"), step("approach", "m2")])), beats, moments)
    with pytest.raises(ValueError, match="used twice"):
        validate_sequences(one(seq([step("approach", "m1")]), seq([step("pursuit", "m1")], sid="s2")), beats, moments)
    with pytest.raises(ValueError, match="only once"):  # two moments of one clip in two different steps
        validate_sequences(one(seq([step("approach", "m1"), step("pursuit", "m2")])), beats, {"p": {"m1": {"clip_id": "c1"}, "m2": {"clip_id": "c1"}, "m3": {"clip_id": "c2"}}})
    validate_sequences(one(seq([step("approach", "m1", "m2"), step("pursuit", "m3")])), beats, {"p": {"m1": {"clip_id": "c1"}, "m2": {"clip_id": "c1"}, "m3": {"clip_id": "c2"}}})
    with pytest.raises(ValueError, match="not a usable moment"):
        validate_sequences(one(seq([step("approach", "mX")])), beats, moments)
    with pytest.raises(ValueError, match="does not exist"):
        validate_sequences(one(seq([step("approach", "m1")], b=("b9",))), beats, moments)
    with pytest.raises(ValueError, match="ranked phase"):
        validate_sequences(one(seq([step("reaction", "m1")])), beats, moments)


def test_visual_validation_refuses_to_go_back_in_the_story_of_an_event():
    from app.build.stages.visual import validate_visual

    clip = lambda cid: {"duration_seconds": 10.0, "analysis": {"usable_segments": [{"start_seconds": 0.0, "end_seconds": 10.0}], "moments": [  # noqa: E731
        {"moment_id": f"{cid}.m1", "start_seconds": 0.0, "end_seconds": 5.0}, {"moment_id": f"{cid}.m2", "start_seconds": 5.0, "end_seconds": 10.0}]}}
    clips = {"p": {k: clip(k) for k in ("c1", "c2", "c3", "c4", "c5")}}
    windows = {"p": {"b1": {}, "b2": {}}}
    index = {"p": {"c1.m1": {"sequence_id": "s", "phase": "pursuit", "role": "main_action"}, "c1.m2": {"sequence_id": "s", "phase": "aftermath", "role": "main_action"},
                   "c2.m1": {"sequence_id": "s", "phase": "pursuit", "role": "main_action"}, "c2.m2": {"sequence_id": "s", "phase": "reaction", "role": "reaction"},
                   "c3.m1": {"sequence_id": "s", "phase": "pursuit", "role": "main_action"}, "c4.m2": {"sequence_id": "s", "phase": "aftermath", "role": "main_action"},
                   "c5.m1": {"sequence_id": "s", "phase": "pursuit", "role": "main_action"}}}
    shot = lambda cid, a, z: {"clip_id": cid, "source_in_seconds": a, "source_out_seconds": z}  # noqa: E731
    one = lambda b1, b2: {"parts": [{"part_id": "p", "beats": [{"beat_id": "b1", "shots": b1}, {"beat_id": "b2", "shots": b2}]}]}  # noqa: E731
    validate_visual(one([shot("c1", 0.0, 3.0)], [shot("c4", 5.0, 8.0)]), windows, clips, index)  # pursuit then aftermath: forward
    validate_visual(one([shot("c4", 5.0, 8.0)], [shot("c2", 5.0, 8.0)]), windows, clips, index)  # aftermath then a reaction: reactions are free
    with pytest.raises(ValueError, match="earlier stage"):
        validate_visual(one([shot("c4", 5.0, 8.0)], [shot("c5", 0.0, 3.0)]), windows, clips, index)  # aftermath then pursuit: goes back


def test_mechanical_review_finds_direction_reversals_unverified_events_and_missing_stages():
    from app.build.stages.sequence_review import mechanical_findings

    shot = lambda i, phase, d, seq="s1": {"shot_id": f"sh{i}", "sequence_id": seq, "sequence_role": "main_action", "phase": phase, "screen_direction": d}  # noqa: E731
    seqs = [{"sequence_id": "s1", "title": "Hunt", "event_verification": "unverified", "verification_note": "mixed folder", "missing_phases": [{"phase": "outcome", "note": "none"}]}]
    found = mechanical_findings("p", [shot(1, "pursuit", "left_to_right"), shot(2, "pursuit", "right_to_left"), shot(3, "outcome", "static")], seqs)
    assert {f["type"] for f in found} == {"screen_direction", "false_causality", "missing_bridge"}
    assert next(f for f in found if f["type"] == "screen_direction")["shot_ids"] == ["sh1", "sh2"]
    back = mechanical_findings("p", [shot(1, "outcome", "static"), shot(2, "pursuit", "left_to_right")], [])
    assert [f["type"] for f in back] == ["action_jump"] and back[0]["severity"] == "major"
    assert mechanical_findings("p", [shot(1, "pursuit", "left_to_right"), shot(2, "pursuit", "left_to_right")], []) == []


def test_the_visual_skill_ships_with_the_app_and_reaches_the_picture_prompts(w):
    from app.build.skill import visual_skill_dir

    d = visual_skill_dir()
    assert (d / "SKILL.md").is_file() and all((d / "references" / f).is_file() for f in ("temporal-footage-understanding.md", "action-sequence-planner.md", "continuity-and-selection.md", "sequence-review.md"))
    w.run()
    calls = {}
    for f in (w.dir / "ai" / "calls").glob("*_a1.json"):
        j = json.loads(f.read_text(encoding="utf-8"))
        calls[j["stage"]] = j["prompt"]
    for stage in ("footage_index", "action_sequence", "visual_plan", "sequence_review"):
        assert "wildlife-visual-sequence-planner" in calls[stage], stage
    assert "5.5" in calls["pacing_pass_a"] and "PROJECT RULE" in calls["pacing_pass_a"] and "wildlife-visual-sequence-planner" not in calls["pacing_pass_a"]


def test_old_footage_analysis_without_moments_is_redone(w):
    w.run()
    calls = w.counts()["footage_index"]
    clips_dir = w.dir / "parts" / w.sid / "analysis" / "clips"
    for f in clips_dir.glob("*.json"):  # pretend the cache was written by the earlier, non-temporal version
        d = json.loads(f.read_text())
        d["prompt_version"] = "footage-1"
        f.write_text(json.dumps(d))
    assert w.run(force="footage_index")["state"] == "done"
    assert w.counts()["footage_index"] > calls
    assert all(json.loads(f.read_text())["analysis"]["moments"] for f in clips_dir.glob("*.json"))


def test_visual_layout_trims_the_last_shot_and_leaves_the_rest_empty():
    from app.build.stages.visual import layout

    shots = [{"source_in_seconds": 0.0, "source_out_seconds": 3.0}, {"source_in_seconds": 10.0, "source_out_seconds": 14.0}]
    placed, until = layout(shots, 5.0, 9.0)
    assert [(s["edited_start"], s["edited_end"]) for s in placed] == [(5.0, 8.0), (8.0, 9.0)] and placed[1]["source_out_seconds"] == 11.0 and until == 9.0
    placed, until = layout(shots[:1], 0.0, 10.0)
    assert until == 3.0  # 7 s of the window stay empty
    assert layout(shots, 0.0, 0.2) == ([], 0.0)


def test_visual_validation_forbids_reuse_and_ranges_outside_usable_segments():
    from app.build.stages.visual import validate_visual

    windows = {"p": {"b1": {}, "b2": {}}}
    clips = {"p": {"c1": {"duration_seconds": 10.0, "analysis": {"usable_segments": [{"start_seconds": 1.0, "end_seconds": 6.0}]}}}}
    shot = lambda a, z: {"clip_id": "c1", "source_in_seconds": a, "source_out_seconds": z}  # noqa: E731
    one = lambda beats: {"parts": [{"part_id": "p", "beats": beats}]}  # noqa: E731
    clips["p"]["c2"] = clips["p"]["c1"]
    other = lambda a, z: {"clip_id": "c2", "source_in_seconds": a, "source_out_seconds": z}  # noqa: E731
    validate_visual(one([{"beat_id": "b1", "shots": [shot(1.0, 3.0)]}, {"beat_id": "b2", "shots": [other(3.0, 5.0)]}]), windows, clips)  # two different clips: fine
    with pytest.raises(ValueError, match="already used"):  # the same clip again, even a different part of it
        validate_visual(one([{"beat_id": "b1", "shots": [shot(1.0, 3.0)]}, {"beat_id": "b2", "shots": [shot(4.0, 5.0)]}]), windows, clips)
    with pytest.raises(ValueError, match="already used"):  # twice in the same beat
        validate_visual(one([{"beat_id": "b1", "shots": [shot(1.0, 2.0), shot(3.0, 4.0)]}]), windows, clips)
    with pytest.raises(ValueError, match="usable segment"):
        validate_visual(one([{"beat_id": "b1", "shots": [shot(0.0, 2.0)]}]), windows, clips)
    with pytest.raises(ValueError, match="does not exist"):
        validate_visual(one([{"beat_id": "zz", "shots": []}]), windows, clips)
    with pytest.raises(ValueError, match="at least"):
        validate_visual(one([{"beat_id": "b1", "shots": [shot(1.0, 1.2)]}]), windows, clips)


def test_beat_windows_tile_the_whole_edited_part_and_pauses_stay_with_the_previous_beat():
    from app.build.stages.visual import beat_windows
    from app.build.stages.voice import map_to_edited

    words = {"w1": {"start_seconds": 0.0}, "w5": {"start_seconds": 10.0}, "w9": {"start_seconds": 20.0}}
    beats = [{"first_word_id": "w1"}, {"first_word_id": "w5"}, {"first_word_id": "w9"}]
    tl = {"anchors": [{"anchor_source_seconds": 9.0, "pause_seconds": 2.0}, {"anchor_source_seconds": 15.0, "pause_seconds": 1.0}], "edited_duration_seconds": 33.0}
    w = beat_windows(beats, words, tl)
    assert [(x["start"], x["end"]) for x in w] == [(0.0, 12.0), (12.0, 23.0), (23.0, 33.0)]
    assert map_to_edited(tl["anchors"], 8.0) == 8.0 and map_to_edited(tl["anchors"], 16.0) == 19.0


def test_voice_render_rejects_cut_points_that_are_too_close(w):
    # a plan with two anchors 5 ms apart is not a real edit: the step must refuse instead of writing a damaged voice
    w.run()
    plan_path = w.dir / "parts" / w.sid / "plans" / "voice_pacing_plan.json"
    plan = json.loads(plan_path.read_text())
    plan["pauses"][1]["anchor_source_seconds"] = plan["pauses"][0]["anchor_source_seconds"] + 0.005
    plan_path.write_text(json.dumps(plan))
    t = w.run(force="voice_timeline")
    assert t["state"] == "failed" and t["error"]["code"] == "unsafe_anchor"


def test_pipeline_status_reports_the_model_the_claude_steps_will_use(w):
    st = w.c.get(f"/api/v1/projects/{w.pid}/build/pipeline").json()
    assert (st["claude_model"], st["claude_effort"]) == ("claude-sonnet-5-5", "medium")
    w.c.put("/api/v1/claude", json={"mode": "cli", "model": "claude-opus-5-5", "effort": "high"})
    st = w.c.get(f"/api/v1/projects/{w.pid}/build/pipeline").json()
    assert (st["claude_model"], st["claude_effort"]) == ("claude-opus-5-5", "high")


def test_clip_story_order_and_review_flags_backward_cuts():
    from app.build.stages.common import clip_orders
    from app.build.stages.sequence_review import mechanical_findings
    clips = [{"clip_id": f"c{n}", "relpath": f"1-{n}.mp4"} for n in (10, 2, 1, 24, 3)]
    o = clip_orders(clips)
    assert [o[c]["story_order"] for c in ("c1", "c2", "c3", "c10", "c24")] == [1, 2, 3, 4, 5]  # 1-10 sorts after 1-3, not after 1-1
    def shot(i, n):
        return {"shot_id": f"s{i}", "media_path": f"D:/x/1-{n}.mp4", "sequence_id": None, "sequence_role": None, "phase": None, "screen_direction": None}
    ok = [shot(i, n) for i, n in enumerate([1, 2, 3, 4, 5, 6, 7, 8])]
    bad = [shot(i, n) for i, n in enumerate([20, 3, 18, 2, 15, 1, 9, 2])]
    assert not [f for f in mechanical_findings("p", ok, []) if f["type"] == "story_order"]
    assert [f for f in mechanical_findings("p", bad, []) if f["type"] == "story_order"]
