import hashlib
import json
import math
import shutil
import threading
import time
import wave
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.build import asr
from app.build.transcribe import analyze_alignment, speech_intervals

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required to measure silence")

RATE = 16000


def make_wav(path, layout):
    """layout: [(seconds, 'tone'|'silence')] -> a real WAV whose silence is measurable by ffmpeg."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = bytearray()
    for seconds, kind in layout:
        n = int(RATE * seconds)
        if kind == "tone":
            frames += b"".join(int(0.5 * 32767 * math.sin(2 * math.pi * 440 * i / RATE)).to_bytes(2, "little", signed=True) for i in range(n))
        else:
            frames += b"\x00\x00" * n
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return path


# 0-1.0 speech | 1.0-1.6 silence | 1.6-2.6 speech | 2.6-3.0 silence
LAYOUT = [(1.0, "tone"), (0.6, "silence"), (1.0, "tone"), (0.4, "silence")]


def W(start, end, text, p=0.95):
    return SimpleNamespace(start=start, end=end, word=text, probability=p)


def S(start, end, text, words):
    return SimpleNamespace(start=start, end=end, text=text, avg_logprob=-0.2, no_speech_prob=0.01, words=words)


DEFAULT_SCRIPT = [
    S(0.1, 0.9, " The lion", [W(0.1, 0.5, " The"), W(0.52, 0.9, " lion.")]),   # 0.02 s gap inside speech; "lion." ends a sentence
    S(1.7, 2.5, " waits.", [W(1.7, 2.5, " waits.")]),                         # 0.8 s gap spanning real silence
]


class FakeEngine:
    def __init__(self, script=DEFAULT_SCRIPT, duration=3.0, delay=0.0):
        self.script, self.duration, self.delay = script, duration, delay

    def transcribe(self, path, language="en"):
        info = SimpleNamespace(duration=self.duration, language="en", language_probability=0.99)

        def gen():
            for s in self.script:
                if self.delay:
                    time.sleep(self.delay)
                yield s

        return gen(), info

    def provenance(self):
        return {"engine": "fake-asr", "version": "0", "model": "fake", "device": "cpu", "compute_type": "int8"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "b"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", None)
    monkeypatch.setattr(asr, "engine_installed", lambda: True)
    engine = FakeEngine()
    monkeypatch.setattr(asr, "get_engine", lambda progress=None: engine)
    from app.main import create_app

    with TestClient(create_app()) as c:
        c.post("/api/v1/workspace/select", json={"path": str(tmp_path / "ws")})
        pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project"]["project_id"]
        yield c, pid, tmp_path, monkeypatch


def add_part(c, pid, tp, name, layout=LAYOUT):
    folder = tp / "footage" / name
    folder.mkdir(parents=True, exist_ok=True)
    voice = make_wav(tp / "voice" / f"{name}.wav", layout)
    r = c.post(f"/api/v1/projects/{pid}/segments", json={"footage_folder": str(folder), "voice_over": str(voice)})
    assert r.status_code == 200
    return voice, r.json()["segments"][-1]["segment_id"]


def run_job(c, pid, force=False, timeout=30):
    r = c.post(f"/api/v1/projects/{pid}/build/transcribe", json={"force": force})
    assert r.status_code == 200, r.text
    return wait(c, r.json()["id"], timeout)


def wait(c, task_id, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        t = c.get(f"/api/v1/tasks/{task_id}").json()
        if t["state"] not in ("queued", "running"):
            return t
        time.sleep(0.05)
    raise AssertionError("task did not finish in time")


def part_dir(tp, pid, sid):
    return tp / "ws" / "projects" / pid / "parts" / sid / "transcription"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- artifacts and timing
def test_job_writes_the_three_artifacts_with_provenance(env):
    c, pid, tp, _ = env
    voice, sid = add_part(c, pid, tp, "one")
    t = run_job(c, pid)
    assert t["state"] == "done" and t["progress"] == 1.0
    assert t["result"]["parts"] == [{"part_id": sid, "state": "done"}]

    d = part_dir(tp, pid, sid)
    tr = load(d / "transcript.json")
    assert tr["schema_version"] == 1 and tr["project_id"] == pid and tr["part_id"] == sid and tr["order_index"] == 0
    assert tr["language"] == "en" and tr["duration_seconds"] == 3.0 and tr["revision"] == 1
    assert tr["analysis_provenance"]["engine"] == "fake-asr" and tr["review_state"] == "unreviewed"
    fp = tr["source_fingerprints"]["voice"]
    assert fp["sha256"] == hashlib.sha256(voice.read_bytes()).hexdigest() and fp["size_bytes"] == voice.stat().st_size
    assert [w["text"] for w in tr["words"]] == ["The", "lion.", "waits."]
    assert [w["word_id"] for w in tr["words"]] == ["w00001", "w00002", "w00003"]
    assert (d / "script.txt").read_text(encoding="utf-8") == "The lion\nwaits.\n"
    assert not list(d.glob("*.tmp"))  # atomic writes leave no temp files behind


def test_silence_is_measured_from_the_audio_and_gaps_are_classified(env):
    c, pid, tp, _ = env
    _, sid = add_part(c, pid, tp, "one")
    run_job(c, pid)
    al = load(part_dir(tp, pid, sid) / "audio_alignment.json")

    sil = [(s["start_seconds"], s["end_seconds"]) for s in al["silence_intervals"]]
    assert len(sil) == 2 and sil[0] == pytest.approx((1.0, 1.6), abs=0.06) and sil[1][0] == pytest.approx(2.6, abs=0.06)
    assert sil[1][1] == pytest.approx(3.0, abs=0.06)  # silence running to the end of the file is closed at its duration
    assert [(s["start_seconds"], s["end_seconds"]) for s in al["speech_intervals"]] == [pytest.approx((0.0, sil[0][0]), abs=0.01), pytest.approx((sil[0][1], sil[1][0]), abs=0.01)]

    inside, across = al["gaps"]
    assert inside["existing_gap_seconds"] == pytest.approx(0.02, abs=0.001) and inside["acoustic_safety"] == "needs_review"
    assert inside["silence_confirmed"] is False and inside["sentence_end"] is False
    assert across["silence_confirmed"] is True and across["acoustic_safety"] == "safe" and across["sentence_end"] is True
    assert across["safe_anchor_seconds"] == pytest.approx(1.3, abs=0.06)  # middle of the measured silence, not of the gap
    assert al["measurement"]["tool"] == "ffmpeg silencedetect" and al["alignment_quality"] == "good"


def test_status_summarises_the_transcript(env):
    c, pid, tp, _ = env
    add_part(c, pid, tp, "one")
    assert c.get(f"/api/v1/projects/{pid}/build/transcripts").json()[0]["state"] == "missing"
    run_job(c, pid)
    s = c.get(f"/api/v1/projects/{pid}/build/transcripts").json()[0]
    assert s["state"] == "done" and s["word_count"] == 3 and s["language"] == "en" and s["model"] == "fake"
    assert s["safe_gap_count"] == 1 and s["low_confidence_words"] == 0 and s["script_preview"].startswith("The lion")


def test_full_transcript_endpoint(env):
    c, pid, tp, _ = env
    _, sid = add_part(c, pid, tp, "one")
    assert c.get(f"/api/v1/projects/{pid}/build/parts/{sid}/transcript").status_code == 404
    run_job(c, pid)
    body = c.get(f"/api/v1/projects/{pid}/build/parts/{sid}/transcript").json()
    assert set(body) == {"transcript", "alignment", "script"} and len(body["transcript"]["words"]) == 3
    assert c.get(f"/api/v1/projects/{pid}/build/parts/..%2F..%2Fx/transcript").status_code in (400, 404)
    assert c.get(f"/api/v1/projects/{pid}/build/parts/seg_zzzzzzzz/transcript").status_code == 400


def test_source_voice_is_never_modified(env):
    c, pid, tp, _ = env
    voice, _ = add_part(c, pid, tp, "one")
    before = (voice.read_bytes(), voice.stat().st_mtime_ns)
    run_job(c, pid)
    run_job(c, pid, force=True)
    assert (voice.read_bytes(), voice.stat().st_mtime_ns) == before


# ---------------------------------------------------------------- freshness, idempotency
def test_second_run_skips_up_to_date_parts_and_force_redoes_them(env):
    c, pid, tp, _ = env
    _, sid = add_part(c, pid, tp, "one")
    run_job(c, pid)
    assert run_job(c, pid)["result"]["parts"][0]["state"] == "skipped"
    assert load(part_dir(tp, pid, sid) / "transcript.json")["revision"] == 1
    assert run_job(c, pid, force=True)["result"]["parts"][0]["state"] == "done"
    assert load(part_dir(tp, pid, sid) / "transcript.json")["revision"] == 2


def test_changing_the_voice_makes_the_transcript_stale(env):
    c, pid, tp, _ = env
    voice, sid = add_part(c, pid, tp, "one")
    run_job(c, pid)
    make_wav(voice, [(1.0, "tone"), (1.0, "silence"), (1.0, "tone")])  # replaced audio
    assert c.get(f"/api/v1/projects/{pid}/build/transcripts").json()[0]["state"] == "stale"
    t = run_job(c, pid)
    assert t["result"]["parts"][0]["state"] == "done"
    assert c.get(f"/api/v1/projects/{pid}/build/transcripts").json()[0]["state"] == "done"


def test_touching_without_changing_content_stays_fresh(env):
    c, pid, tp, _ = env
    voice, _ = add_part(c, pid, tp, "one")
    run_job(c, pid)
    data = voice.read_bytes()
    voice.write_bytes(data)  # new mtime, identical bytes
    assert c.get(f"/api/v1/projects/{pid}/build/transcripts").json()[0]["state"] == "done"


def test_starting_twice_while_running_returns_the_same_task(env):
    c, pid, tp, mp = env
    add_part(c, pid, tp, "one")
    mp.setattr(asr, "get_engine", lambda progress=None: FakeEngine(delay=0.3))
    a = c.post(f"/api/v1/projects/{pid}/build/transcribe").json()
    b = c.post(f"/api/v1/projects/{pid}/build/transcribe").json()
    assert a["id"] == b["id"]
    assert wait(c, a["id"])["state"] == "done"


# ---------------------------------------------------------------- failures are honest and part-local
def test_one_failing_part_does_not_block_the_others(env):
    c, pid, tp, _ = env
    good_voice, good = add_part(c, pid, tp, "good")
    bad_voice, bad = add_part(c, pid, tp, "bad")
    bad_voice.unlink()
    t = run_job(c, pid)
    assert t["state"] == "done"
    by = {p["part_id"]: p for p in t["result"]["parts"]}
    assert by[good]["state"] == "done" and by[bad]["state"] == "failed" and by[bad]["error"]["code"] == "voice_missing"
    states = {s["part_id"]: s["state"] for s in c.get(f"/api/v1/projects/{pid}/build/transcripts").json()}
    assert states == {good: "done", bad: "missing"}


def test_every_part_failing_fails_the_task(env):
    c, pid, tp, _ = env
    v, _ = add_part(c, pid, tp, "only")
    v.unlink()
    t = run_job(c, pid)
    assert t["state"] == "failed" and t["error"]["code"] == "transcription_failed"


def test_speechless_audio_is_reported_not_invented(env):
    c, pid, tp, mp = env
    add_part(c, pid, tp, "quiet")
    mp.setattr(asr, "get_engine", lambda progress=None: FakeEngine(script=[]))
    t = run_job(c, pid)
    assert t["state"] == "failed"  # the only part failed, with no fabricated words
    parts = c.get(f"/api/v1/projects/{pid}/build/transcripts").json()
    assert parts[0]["state"] == "missing"


def test_missing_asr_engine_is_a_clear_409(env):
    c, pid, tp, mp = env
    add_part(c, pid, tp, "one")
    mp.setattr(asr, "engine_installed", lambda: False)
    r = c.post(f"/api/v1/projects/{pid}/build/transcribe")
    assert r.status_code == 409 and r.json()["error"]["code"] == "asr_unavailable"


def test_no_parts_is_a_clear_422(env):
    c, pid, *_ = env
    r = c.post(f"/api/v1/projects/{pid}/build/transcribe")
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_parts"


def test_unknown_task_is_404(env):
    c, *_ = env
    assert c.get("/api/v1/tasks/task_000000000000").status_code == 404
    assert c.post("/api/v1/tasks/task_000000000000/cancel").status_code == 404


# ---------------------------------------------------------------- cancellation
def test_cancel_stops_the_job_and_leaves_no_partial_artifacts(env):
    c, pid, tp, mp = env
    _, sid = add_part(c, pid, tp, "one")
    slow = [S(i * 0.1, i * 0.1 + 0.05, " w", [W(i * 0.1, i * 0.1 + 0.05, " w")]) for i in range(60)]
    mp.setattr(asr, "get_engine", lambda progress=None: FakeEngine(script=slow, delay=0.1))
    task = c.post(f"/api/v1/projects/{pid}/build/transcribe").json()
    time.sleep(0.5)
    assert c.get(f"/api/v1/tasks/{task['id']}").json()["state"] == "running"
    c.post(f"/api/v1/tasks/{task['id']}/cancel")
    t = wait(c, task["id"], 10)
    assert t["state"] == "cancelled"
    assert not (part_dir(tp, pid, sid) / "transcript.json").exists()
    assert c.get(f"/api/v1/projects/{pid}/build/transcripts").json()[0]["state"] == "missing"


# ---------------------------------------------------------------- anomalies
def test_overlapping_words_and_low_confidence_are_flagged_for_review(env):
    c, pid, tp, mp = env
    _, sid = add_part(c, pid, tp, "one")
    bad = [S(0.1, 1.0, " a b", [W(0.1, 0.8, " a"), W(0.5, 0.9, " b", p=0.2)])]  # b starts before a ends and is unsure
    mp.setattr(asr, "get_engine", lambda progress=None: FakeEngine(script=bad))
    run_job(c, pid)
    al = load(part_dir(tp, pid, sid) / "audio_alignment.json")
    kinds = {a["type"] for a in al["anomalies"]}
    assert {"overlap", "low_confidence"} <= kinds and al["alignment_quality"] == "needs_review"
    assert c.get(f"/api/v1/projects/{pid}/build/transcripts").json()[0]["low_confidence_words"] == 1


# ---------------------------------------------------------------- pure analysis
def word(i, s, e, text="x", p=0.9):
    return {"word_id": f"w{i}", "start": s, "end": e, "text": text, "probability": p}


def test_alignment_of_no_words_is_empty_and_good():
    r = analyze_alignment([], [], 5.0)
    assert r["gaps"] == [] and r["anomalies"] == [] and r["alignment_quality"] == "good"


def test_gap_needs_enough_real_silence_to_be_safe():
    words = [word(1, 0, 1), word(2, 2, 3)]  # 1 s gap
    assert analyze_alignment(words, [(1.0, 1.7)], 3)["gaps"][0]["silence_confirmed"] is True       # 70 % silent
    assert analyze_alignment(words, [(1.0, 1.4)], 3)["gaps"][0]["silence_confirmed"] is False      # only 40 %
    assert analyze_alignment(words, [], 3)["gaps"][0]["acoustic_safety"] == "needs_review"         # ASR says gap, audio does not


def test_speech_intervals_are_the_complement_of_silence():
    assert speech_intervals([(1.0, 2.0), (4.0, 5.0)], 6.0) == [(0.0, 1.0), (2.0, 4.0), (5.0, 6.0)]
    assert speech_intervals([(0.0, 1.0)], 3.0) == [(1.0, 3.0)]
    assert speech_intervals([], 2.0) == [(0.0, 2.0)]


# ---------------------------------------------------------------- preflight integration
def test_preflight_reports_transcribe_stage_progress(env):
    c, pid, tp, mp = env
    add_part(c, pid, tp, "one")

    def stage():
        r = c.get(f"/api/v1/projects/{pid}/build/preflight").json()
        return next(s for s in r["stages"] if s["id"] == "transcribe")["state"]

    assert stage() == "pending"
    run_job(c, pid)
    assert stage() == "done"
    voice = tp / "voice" / "one.wav"
    make_wav(voice, [(0.5, "tone"), (0.5, "silence")])
    assert stage() == "pending"  # stale transcript: the stage must not claim to be done
    mp.setattr(asr, "engine_installed", lambda: False)
    assert stage() == "blocked"
