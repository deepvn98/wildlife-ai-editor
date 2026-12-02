import shutil
import wave

import pytest
from fastapi.testclient import TestClient

from app.build import preflight as pf

needs_ffprobe = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="ffprobe is not installed")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "b"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", None)
    from app.main import create_app

    with TestClient(create_app()) as c:
        c.post("/api/v1/workspace/select", json={"path": str(tmp_path / "ws")})
        pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project"]["project_id"]
        yield c, pid, tmp_path, monkeypatch


def wav(path, seconds=1.5, rate=16000):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return path


def footage(folder, names=("a.mp4",)):
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / n).write_bytes(b"x" * 1024)
    return folder


def add_part(c, pid, tp, name, voice=True, clips=("a.mp4",)):
    f = footage(tp / "footage" / name, clips)
    v = wav(tp / "voice" / f"{name}.wav") if voice else None
    body = {"footage_folder": str(f)}
    if v:
        body["voice_over"] = str(v)
    assert c.post(f"/api/v1/projects/{pid}/segments", json=body).status_code == 200


def run(c, pid):
    r = c.get(f"/api/v1/projects/{pid}/build/preflight")
    assert r.status_code == 200, r.text
    return r.json()


def cap(report, cid):
    return next(x for x in report["capabilities"] if x["id"] == cid)


def stage(report, sid):
    return next(x for x in report["stages"] if x["id"] == sid)


# ---------- project inputs ----------
@needs_ffprobe
def test_reads_real_voice_and_footage_facts(env):
    c, pid, tp, _ = env
    add_part(c, pid, tp, "one", clips=("a.mp4", "b.MOV"))
    sub = footage(tp / "footage" / "one" / "deeper" / "x", ("c.mkv", "notes.txt"))  # recursive; non-video ignored
    assert sub.exists()
    r = run(c, pid)
    p = r["parts"][0]
    assert p["voice"]["duration_seconds"] == pytest.approx(1.5, abs=0.05)
    assert (p["voice"]["sample_rate"], p["voice"]["channels"], p["voice"]["codec"]) == (16000, 1, "pcm_s16le")
    assert p["footage"]["video_files"] == 3 and p["footage"]["exists"] is True
    assert r["inputs_ok"] is True and r["total_voice_seconds"] == pytest.approx(1.5, abs=0.05)


@needs_ffprobe
def test_parts_come_back_in_saved_order_with_stable_ids(env):
    c, pid, tp, _ = env
    for n in ("one", "two", "three"):
        add_part(c, pid, tp, n)
    ids = [s["segment_id"] for s in c.get(f"/api/v1/projects/{pid}/media").json()["segments"]]
    c.post(f"/api/v1/projects/{pid}/segments/reorder", json={"ids": ids[::-1]})
    r = run(c, pid)
    assert [p["name"] for p in r["parts"]] == ["three", "two", "one"]
    assert [p["part_id"] for p in r["parts"]] == ids[::-1] and [p["order_index"] for p in r["parts"]] == [0, 1, 2]
    assert r["total_voice_seconds"] == pytest.approx(4.5, abs=0.1)


def test_no_parts_is_not_ready(env):
    c, pid, *_ = env
    r = run(c, pid)
    assert r["parts"] == [] and r["inputs_ok"] is False


def test_part_without_voice_blocks_that_part_only(env):
    c, pid, tp, _ = env
    add_part(c, pid, tp, "silent", voice=False)
    p = run(c, pid)["parts"][0]
    assert p["voice"]["error"] == "voice_not_selected" and p["footage"]["video_files"] == 1
    assert run(c, pid)["inputs_ok"] is False


@needs_ffprobe
def test_corrupt_audio_is_reported_not_guessed(env):
    c, pid, tp, _ = env
    add_part(c, pid, tp, "bad")
    (tp / "voice" / "bad.wav").write_bytes(b"this is not audio")
    v = run(c, pid)["parts"][0]["voice"]
    assert v["error"] == "unreadable_audio" and v["duration_seconds"] is None


def test_empty_or_missing_footage_makes_inputs_not_ok(env):
    c, pid, tp, mp = env
    mp.setattr(pf, "probe_voice", lambda p: pf.VoiceProbe(path=p, exists=True, duration_seconds=2.0, sample_rate=16000, channels=1, codec="pcm"))
    add_part(c, pid, tp, "empty", clips=())
    r = run(c, pid)
    assert r["parts"][0]["footage"]["video_files"] == 0 and r["inputs_ok"] is False


# ---------- capabilities are tested, not assumed ----------
def test_missing_asr_blocks_transcription_honestly(env):
    c, pid, tp, mp = env
    mp.setattr(pf, "asr_engine", lambda: None)
    r = run(c, pid)
    assert cap(r, "asr")["state"] == "blocked"
    assert stage(r, "transcribe")["state"] == "blocked" and "asr" in stage(r, "transcribe")["detail"]


def test_installed_asr_makes_transcription_ready_but_never_done_without_transcripts(env):
    c, pid, tp, mp = env
    mp.setattr(pf, "asr_engine", lambda: "faster-whisper")
    mp.setattr(pf, "tool_version", lambda name: f"{name} test")
    r = run(c, pid)
    assert cap(r, "asr")["state"] == "ready" and "faster-whisper" in cap(r, "asr")["detail"]
    assert stage(r, "transcribe")["state"] == "pending"  # can run, but nothing has been transcribed yet
    assert stage(r, "story_map")["state"] == "blocked"  # Claude is not linked in this isolated run


def test_unlinked_claude_blocks_planning_stages(env):
    c, pid, *_ = env
    r = run(c, pid)  # default machine settings: Claude is not linked
    assert cap(r, "claude")["state"] == "blocked"
    for s in ("story_map", "pacing_pass_a", "pacing_pass_b", "visual_plan"):
        assert stage(r, s)["state"] == "blocked"


def test_missing_ffmpeg_tools_are_reported(env):
    c, pid, tp, mp = env
    mp.setattr(pf, "tool_version", lambda name: None)
    r = run(c, pid)
    assert cap(r, "ffmpeg")["state"] == "blocked" and cap(r, "ffprobe")["state"] == "blocked"
    assert stage(r, "voice_timeline")["state"] == "blocked" and stage(r, "footage_index")["state"] == "blocked"


def test_premiere_is_optional_until_execution(env):
    c, pid, *_ = env
    r = run(c, pid)
    assert cap(r, "premiere")["state"] == "optional"
    assert stage(r, "execute")["state"] == "pending"  # optional capabilities never block a stage


def test_only_preflight_is_ever_reported_done(env):
    c, pid, *_ = env
    r = run(c, pid)
    assert [s["id"] for s in r["stages"] if s["state"] == "done"] == ["preflight"]
    assert [s["id"] for s in r["stages"]][:3] == ["preflight", "transcribe", "story_map"]  # skill order


# ---------- shared libraries & skill ----------
def test_counts_shared_music_and_sfx_folders(env):
    c, pid, tp, _ = env
    for kind in ("music", "sfx"):
        d = tp / kind
        d.mkdir()
        c.post("/api/v1/shared-media/folders", json={"kind": kind, "path": str(d)})
    r = run(c, pid)
    assert (r["music_folders"], r["sfx_folders"]) == (1, 1)


def test_bundled_skill_is_found_with_version(env):
    c, pid, *_ = env
    s = run(c, pid)["skill"]
    assert s["found"] is True and s["name"] == "wildlife-documentary-editor" and s["version"] == "4.1.0"


def test_missing_skill_folder_is_reported(env):
    c, pid, tp, mp = env
    mp.setenv("WAE_SKILL_DIR", str(tp / "nope"))
    s = run(c, pid)["skill"]
    assert s["found"] is False and s["version"] is None


def test_unknown_project_is_404(env):
    c, *_ = env
    assert c.get("/api/v1/projects/prj_000000000000/build/preflight").status_code == 404
