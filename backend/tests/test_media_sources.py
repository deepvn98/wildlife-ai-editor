"""Milestone 2a: Own / Stock sources, file identity, the climax guide, the milestone-2 mode and compatibility with older projects."""
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.media import sources as src
from app.schemas.models import FootageSource, KindOverride, ProjectMedia, Segment


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "b"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", None)
    from app.main import create_app

    with TestClient(create_app()) as c:
        c.post("/api/v1/workspace/select", json={"path": str(tmp_path / "ws")})
        pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project"]["project_id"]
        yield c, pid, tmp_path


def mkvideos(folder: Path, *names: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / n).write_bytes(b"x" * 10)
    return folder


def add_part(c, pid, folder: Path, name="v.wav") -> dict:
    voice = folder.parent / name
    voice.write_bytes(b"RIFF")
    r = c.post(f"/api/v1/projects/{pid}/segments", json={"footage_folder": str(folder), "voice_over": str(voice)})
    assert r.status_code == 200, r.text
    return r.json()["segments"][-1]


def url(pid, sid, tail=""):
    return f"/api/v1/projects/{pid}/segments/{sid}{tail}"


# ------------------------------------------------------------------ labels and identity (unit)
def test_a_folder_inherits_the_label_of_its_source_unless_it_has_its_own(tmp_path):
    root = tmp_path / "lib"
    s = FootageSource(source_id="a", path=str(root), kind="own", overrides=[KindOverride(path=str(root / "stock"), kind="stock"), KindOverride(path=str(root / "stock" / "mine"), kind="own")])
    assert src.effective_kind(str(root / "x.mp4"), s) == "own"
    assert src.effective_kind(str(root / "stock" / "a.mp4"), s) == "stock"
    assert src.effective_kind(str(root / "stock" / "deeper" / "a.mp4"), s) == "stock", "children of an overridden folder inherit the override"
    assert src.effective_kind(str(root / "stock" / "mine" / "a.mp4"), s) == "own", "the nearest override wins"
    assert src.effective_kind(str(root / "STOCK" / "a.mp4"), s) == "stock", "Windows paths are case-insensitive"


def test_a_file_is_identified_by_its_full_path_not_its_name(tmp_path):
    a, b = mkvideos(tmp_path / "A", "1-1.mp4") / "1-1.mp4", mkvideos(tmp_path / "B", "1-1.mp4") / "1-1.mp4"
    assert src.file_key(str(a)) != src.file_key(str(b)) and src.clip_id_v2(str(a)) != src.clip_id_v2(str(b))
    assert src.file_key(str(a)) == src.file_key(str(tmp_path / "A" / ".." / "A" / "1-1.mp4")), "the same file through another spelling is the same file"
    assert src.clip_id_v2(str(a)) == src.clip_id_v2(str(a))
    before = src.clip_id_v2(str(a))
    a.write_bytes(b"changed content")
    assert src.clip_id_v2(str(a)) != before, "a file that really changed gets a new id"


def test_overlapping_sources_are_refused(tmp_path):
    seg = Segment(segment_id="s", footage_folder=str(tmp_path / "A"))
    with pytest.raises(Exception, match="already a footage source"):
        src.check_new_source(seg, str(tmp_path / "a"))  # same folder, other spelling
    with pytest.raises(Exception, match="inside a source"):
        src.check_new_source(seg, str(tmp_path / "A" / "sub"))
    with pytest.raises(Exception, match="contains a source"):
        src.check_new_source(seg, str(tmp_path))
    src.check_new_source(seg, str(tmp_path / "AB"))  # a sibling whose name merely starts the same is fine


# ------------------------------------------------------------------ the parts API
def test_a_new_part_has_one_own_source_and_the_old_folder_field_stays(env):
    c, pid, tp = env
    seg = add_part(c, pid, mkvideos(tp / "f" / "one", "a.mp4"))
    assert seg["footage_folder"]["path"] == seg["sources"][0]["path"]["path"] and seg["sources"][0]["kind"] == "own" and seg["sources"][0]["source_id"] == "src_main"
    assert seg["climax_provided"] is False
    raw = json.loads((tp / "ws" / "projects" / pid / "media.json").read_text())
    assert raw["schema_version"] == 3 and raw["mode"] == "milestone2" and raw["segments"][0]["footage_folder"] == seg["footage_folder"]["path"]


def test_stock_and_own_folders_can_be_added_labelled_and_removed(env):
    c, pid, tp = env
    seg = add_part(c, pid, mkvideos(tp / "f" / "own", "a.mp4", "b.mp4"))
    sid = seg["segment_id"]
    stock = mkvideos(tp / "f" / "stock", "s1.mp4", "s2.mp4", "s3.mp4")
    r = c.post(url(pid, sid, "/sources"), json={"path": str(stock), "kind": "stock"}).json()
    s = r["segments"][0]
    assert [x["kind"] for x in s["sources"]] == ["own", "stock"] and s["sources"][1]["source_id"] != "src_main"
    lib = c.get(url(pid, sid, "/library")).json()
    assert lib["own_files"] == 2 and lib["stock_files"] == 3 and lib["duplicate_files"] == []

    stock_id = s["sources"][1]["source_id"]
    assert c.put(url(pid, sid, f"/sources/{stock_id}"), json={"kind": "own"}).json()["segments"][0]["sources"][1]["kind"] == "own"
    assert c.get(url(pid, sid, "/library")).json()["own_files"] == 5

    r = c.delete(url(pid, sid, f"/sources/{stock_id}")).json()
    assert len(r["segments"][0]["sources"]) == 1
    assert c.delete(url(pid, sid, "/sources/src_main")).status_code == 409, "a part keeps at least one folder"


def test_removing_the_first_source_makes_the_next_one_the_primary_folder(env):
    c, pid, tp = env
    first, second = mkvideos(tp / "f" / "first", "a.mp4"), mkvideos(tp / "f" / "second", "b.mp4")
    sid = add_part(c, pid, first)["segment_id"]
    c.post(url(pid, sid, "/sources"), json={"path": str(second)})
    s = c.delete(url(pid, sid, "/sources/src_main")).json()["segments"][0]
    assert s["footage_folder"]["path"] == str(second) and s["name"] == "second"


def test_duplicate_and_overlapping_folders_are_rejected_by_the_api(env):
    c, pid, tp = env
    own = mkvideos(tp / "f" / "own", "a.mp4")
    sub = mkvideos(own / "inner", "b.mp4")
    sid = add_part(c, pid, own)["segment_id"]
    for path, code in ((own, "already_added"), (sub, "source_overlap"), (tp / "f", "source_overlap")):
        r = c.post(url(pid, sid, "/sources"), json={"path": str(path)})
        assert r.status_code == 409 and r.json()["error"]["code"] == code
    assert c.post(url(pid, sid, "/sources"), json={"path": str(tp / "missing")}).status_code == 404


def test_a_subfolder_can_carry_its_own_label_and_inherits_again_when_cleared(env):
    c, pid, tp = env
    root = mkvideos(tp / "f" / "lib", "own1.mp4")
    mkvideos(root / "safari", "s1.mp4", "s2.mp4")
    mkvideos(root / "mine", "m1.mp4")
    sid = add_part(c, pid, root)["segment_id"]
    lib = c.get(url(pid, sid, "/library")).json()
    assert lib["own_files"] == 4 and lib["stock_files"] == 0
    assert {s["name"]: (s["kind"], s["inherited"]) for s in lib["sources"][0]["subfolders"]} == {"mine": ("own", True), "safari": ("own", True)}

    c.put(url(pid, sid, "/sources/src_main/override"), json={"path": str(root / "safari"), "kind": "stock"})
    lib = c.get(url(pid, sid, "/library")).json()
    assert lib["own_files"] == 2 and lib["stock_files"] == 2
    assert {s["name"]: (s["kind"], s["inherited"], s["video_files"]) for s in lib["sources"][0]["subfolders"]}["safari"] == ("stock", False, 2)

    c.put(url(pid, sid, "/sources/src_main/override"), json={"path": str(root / "safari"), "kind": None})
    assert c.get(url(pid, sid, "/library")).json()["stock_files"] == 0
    r = c.put(url(pid, sid, "/sources/src_main/override"), json={"path": str(tp), "kind": "stock"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "override_outside_source"


def test_two_files_with_the_same_name_in_different_folders_are_reported_not_merged(env):
    c, pid, tp = env
    sid = add_part(c, pid, mkvideos(tp / "f" / "own", "1-1.mp4", "2.mp4"))["segment_id"]
    c.post(url(pid, sid, "/sources"), json={"path": str(mkvideos(tp / "f" / "stock", "1-1.mp4")), "kind": "stock"})
    lib = c.get(url(pid, sid, "/library")).json()
    assert lib["name_collisions"] == ["1-1.mp4"] and lib["own_files"] == 2 and lib["stock_files"] == 1


# ------------------------------------------------------------------ the climax guide
def test_the_climax_guide_takes_a_description_a_range_or_both(env):
    c, pid, tp = env
    sid = add_part(c, pid, mkvideos(tp / "f" / "own", "a.mp4"))["segment_id"]
    r = c.put(url(pid, sid, "/climax"), json={"description": "  Lionesses stalk, chase and bring down a wildebeest.  "}).json()["segments"][0]
    assert r["climax_provided"] and r["climax"]["description"].startswith("Lionesses") and r["climax"]["from_sentence"] is None and r["climax"]["range_confirmed"] is False
    r = c.put(url(pid, sid, "/climax"), json={"description": "", "from_sentence": 21, "to_sentence": 34}).json()["segments"][0]
    assert r["climax_provided"] and (r["climax"]["from_sentence"], r["climax"]["to_sentence"]) == (21, 34) and r["climax"]["range_confirmed"] and r["climax"]["range_source"] == "user"
    r = c.put(url(pid, sid, "/climax"), json={"description": "the chase", "from_sentence": 5, "to_sentence": 9}).json()["segments"][0]
    assert r["climax"]["description"] == "the chase" and (r["climax"]["from_sentence"], r["climax"]["to_sentence"]) == (5, 9), "the user's range stays the official one"
    r = c.put(url(pid, sid, "/climax"), json={"description": ""}).json()["segments"][0]
    assert r["climax_provided"] is False


def test_a_rest_part_can_be_marked_as_having_no_climax(env):
    c, pid, tp = env
    sid = add_part(c, pid, mkvideos(tp / "f" / "own", "a.mp4"))["segment_id"]
    r = c.put(url(pid, sid, "/climax"), json={"description": "old text", "no_climax": True}).json()["segments"][0]
    assert r["climax_provided"] is True and r["climax"]["no_climax"] is True and r["climax"]["description"] == "" and r["climax"]["from_sentence"] is None
    from app.build.pipeline import Pipeline
    Pipeline.check_climax_guide(c.get(f"/api/v1/projects/{pid}/media").json() and __import__("types").SimpleNamespace(mode="milestone2", segments=[__import__("types").SimpleNamespace(name="p", climax_provided=r["climax_provided"])]))
    r = c.put(url(pid, sid, "/climax"), json={"description": ""}).json()["segments"][0]
    assert r["climax_provided"] is False and r["climax"]["no_climax"] is False, "unmarking asks for a guide again"


def test_a_wrong_climax_range_is_refused(env):
    c, pid, tp = env
    sid = add_part(c, pid, mkvideos(tp / "f" / "own", "a.mp4"))["segment_id"]
    r = c.put(url(pid, sid, "/climax"), json={"from_sentence": 5})
    assert r.status_code == 422 and r.json()["error"]["code"] == "climax_range_incomplete"
    r = c.put(url(pid, sid, "/climax"), json={"from_sentence": 9, "to_sentence": 5})
    assert r.status_code == 422 and r.json()["error"]["code"] == "climax_range_invalid"
    assert c.put(url(pid, sid, "/climax"), json={"from_sentence": 0, "to_sentence": 3}).status_code == 422


def _fake_transcript(tp, pid, sid, sentences=5):
    d = tp / "ws" / "projects" / pid / "parts" / sid / "transcription"
    d.mkdir(parents=True)
    words, gaps, t, n = [], [], 0.0, 0
    for s in range(sentences):
        for w in ("The", "lion", "rests."):
            n += 1
            words.append({"word_id": f"w{n:05d}", "segment_id": f"s{s + 1:03d}", "start_seconds": t, "end_seconds": t + 0.8, "text": w, "probability": 0.9})
            t += 0.9
        gaps.append({"gap_id": f"g{s + 1:04d}", "after_word_id": f"w{n:05d}", "before_word_id": f"w{n + 1:05d}", "sentence_end": True, "silence_confirmed": True, "safe_anchor_seconds": t + 0.2,
                     "existing_gap_seconds": 0.6})
        t += 0.6
    (d / "transcript.json").write_text(json.dumps({"words": words, "segments": [], "duration_seconds": t}))
    (d / "audio_alignment.json").write_text(json.dumps({"gaps": gaps, "speech_intervals": []}))
    return words


def test_the_sentences_endpoint_numbers_the_sentences_and_bounds_the_range(env):
    c, pid, tp = env
    sid = add_part(c, pid, mkvideos(tp / "f" / "own", "a.mp4"))["segment_id"]
    r = c.get(url(pid, sid, "/sentences")).json()
    assert r == {"available": False, "count": 0, "sentences": [], "resolved": None, "error": None}, "before the transcription step there is nothing to choose from"
    _fake_transcript(tp, pid, sid, sentences=5)
    r = c.get(url(pid, sid, "/sentences")).json()
    assert r["available"] and r["count"] == 5 and r["sentences"][0] == {"n": 1, "text": "The lion rests.", "start_seconds": 0.0, "end_seconds": pytest.approx(2.6)}
    assert c.put(url(pid, sid, "/climax"), json={"from_sentence": 2, "to_sentence": 5}).status_code == 200
    r = c.put(url(pid, sid, "/climax"), json={"from_sentence": 2, "to_sentence": 6})
    assert r.status_code == 422 and r.json()["error"]["details"]["sentences"] == 5
    assert c.get(url(pid, "seg_nope", "/sentences")).status_code == 404


def test_the_sentence_numbers_match_the_ones_the_pacing_step_uses(env):
    from app.build.stages import common, pacing
    from app.build.store import Paths

    c, pid, tp = env
    sid = add_part(c, pid, mkvideos(tp / "f" / "own", "a.mp4"))["segment_id"]
    words = _fake_transcript(tp, pid, sid, sentences=4)
    paths = Paths(tp / "ws" / "projects" / pid)
    beats = [{"beat_id": "b01", "first_word_id": words[0]["word_id"], "last_word_id": words[-1]["word_id"]}]
    pacing_sentences, _ = pacing.sentences_of(paths, common.Part(index=0, part_id=sid, name="x", voice_path=None, footage_folder=""), beats)
    mine = c.get(url(pid, sid, "/sentences")).json()["sentences"]
    assert [s["text"] for s in pacing_sentences] == [s["text"] for s in mine]


# ------------------------------------------------------------------ the mode and the gate
def test_a_new_project_is_milestone2_and_the_pipeline_asks_for_the_climax_guide(env):
    c, pid, tp = env
    sid = add_part(c, pid, mkvideos(tp / "f" / "own", "a.mp4"))["segment_id"]
    assert c.get(f"/api/v1/projects/{pid}/media").json()["mode"] == "milestone2"
    r = c.post(f"/api/v1/projects/{pid}/build/run", json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "climax_guide_missing" and r.json()["error"]["details"]["parts"] == ["own"]


def test_the_gate_asks_milestone2_projects_only_and_never_falls_back_silently(env):
    from app.build.pipeline import Pipeline
    from app.schemas.models import ProjectMediaStatus, SegmentStatus, PathStatus

    seg = lambda provided: SegmentStatus(segment_id="s", name="part", footage_folder=PathStatus(path="x", exists=True), climax_provided=provided)  # noqa: E731
    Pipeline.check_climax_guide(ProjectMediaStatus(mode="legacy", segments=[seg(False)]))  # an older project is not asked
    Pipeline.check_climax_guide(ProjectMediaStatus(mode="milestone2", segments=[seg(True)]))
    with pytest.raises(Exception) as e:
        Pipeline.check_climax_guide(ProjectMediaStatus(mode="milestone2", segments=[seg(True), seg(False)]))
    assert getattr(e.value, "code", None) == "climax_guide_missing"


def test_an_older_project_stays_legacy_until_the_user_switches_and_never_goes_back(env):
    c, pid, tp = env
    own = mkvideos(tp / "f" / "old", "a.mp4")
    media_file = tp / "ws" / "projects" / pid / "media.json"
    voice = tp / "f" / "old.wav"
    voice.write_bytes(b"RIFF")
    old = {"schema_version": 2, "segments": [{"segment_id": "seg_old00001", "footage_folder": str(own), "voice_over": str(voice)}]}
    media_file.write_text(json.dumps(old))
    before = media_file.read_bytes()

    r = c.get(f"/api/v1/projects/{pid}/media").json()  # reading changes nothing on disk
    assert media_file.read_bytes() == before
    s = r["segments"][0]
    assert r["mode"] == "legacy" and s["sources"][0]["kind"] == "own" and s["footage_folder"]["path"] == str(own) and s["climax_provided"] is False
    # the pipeline is not asked for a climax guide in legacy mode (the gate only checks milestone-2 projects)
    from app.build.pipeline import Pipeline
    from app.media.manager import ProjectMediaManager  # noqa: F401

    Pipeline.check_climax_guide(c.app.state.media.status(pid))

    # an edit saves it as v3 but keeps the mode
    c.post(url(pid, "seg_old00001", "/sources"), json={"path": str(mkvideos(tp / "f" / "extra", "x.mp4")), "kind": "stock"})
    saved = json.loads(media_file.read_text())
    assert saved["schema_version"] == 3 and saved["mode"] == "legacy"
    assert (media_file.with_name("media.json.bak")).exists()

    assert c.put(f"/api/v1/projects/{pid}/media/mode", json={"mode": "milestone2"}).json()["mode"] == "milestone2"
    assert c.put(f"/api/v1/projects/{pid}/media/mode", json={"mode": "milestone2"}).status_code == 200  # idempotent
    back = c.put(f"/api/v1/projects/{pid}/media/mode", json={"mode": "legacy"})
    assert back.status_code == 409 and back.json()["error"]["code"] == "mode_downgrade_refused"
    r = c.post(f"/api/v1/projects/{pid}/build/run", json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "climax_guide_missing", "after switching, a missing guide is an error, not a silent old behaviour"


def test_the_part_model_reads_older_files(tmp_path):
    media = ProjectMedia(**{"schema_version": 2, "mode": "legacy", "segments": [{"segment_id": "s", "footage_folder": "C:/f"}]})
    s = media.segments[0]
    assert s.sources[0].path == "C:/f" and s.sources[0].kind == "own" and s.climax.description == "" and s.climax.from_sentence is None


def test_a_part_can_start_with_a_stock_folder_and_gets_the_own_folder_added_after(env):
    """The Add part dialog lets the person give an Own folder, a Stock folder, or both: the first one creates the part with its kind, the second is added as a source."""
    c, pid, tmp = env
    own, stock = tmp / "own1", tmp / "stock1"
    own.mkdir(exist_ok=True)
    stock.mkdir(exist_ok=True)
    r = c.post(f"/api/v1/projects/{pid}/segments", json={"footage_folder": str(stock), "voice_over": None, "kind": "stock"})
    assert r.status_code == 200
    seg = r.json()["segments"][-1]
    assert [s["kind"] for s in seg["sources"]] == ["stock"]
    r2 = c.post(f"/api/v1/projects/{pid}/segments/{seg['segment_id']}/sources", json={"path": str(own), "kind": "own"})
    assert r2.status_code == 200 and sorted(s["kind"] for s in r2.json()["segments"][-1]["sources"]) == ["own", "stock"]
    bad = c.post(f"/api/v1/projects/{pid}/segments", json={"footage_folder": str(tmp / "other"), "kind": "music"})
    assert bad.status_code == 422                                                                                       # only own or stock
