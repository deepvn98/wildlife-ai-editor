import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "b"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", None)
    from app.main import create_app

    with TestClient(create_app()) as c:
        c.post("/api/v1/workspace/select", json={"path": str(tmp_path / "ws")})
        pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project"]["project_id"]
        yield c, pid, tmp_path


def mkdir(tp, *parts):
    d = tp.joinpath(*parts)
    d.mkdir(parents=True, exist_ok=True)
    return d


def mkvoice(path, data=b"RIFF"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def add(c, pid, folder, voice=None):
    body = {"footage_folder": str(folder)}
    if voice:
        body["voice_over"] = str(voice)
    return c.post(f"/api/v1/projects/{pid}/segments", json=body)


# ---------- parts ----------
def test_add_segments_in_order_and_reorder(env):
    c, pid, tp = env
    a, b = mkdir(tp, "f", "a"), mkdir(tp, "f", "b")
    va, vb = mkvoice(tp / "v" / "a.wav"), mkvoice(tp / "v" / "b.mp3")
    add(c, pid, a, va)
    r = add(c, pid, b, vb).json()
    assert [s["name"] for s in r["segments"]] == ["a", "b"]
    assert all(s["footage_folder"]["exists"] and s["voice_over"]["exists"] for s in r["segments"])

    ids = [s["segment_id"] for s in r["segments"]]
    r = c.post(f"/api/v1/projects/{pid}/segments/reorder", json={"ids": ids[::-1]}).json()
    assert [s["name"] for s in r["segments"]] == ["b", "a"]
    assert c.post(f"/api/v1/projects/{pid}/segments/reorder", json={"ids": ids[:1]}).status_code == 400
    # persisted in media.json v2 and visible via project detail
    raw = json.loads((tp / "ws" / "projects" / pid / "media.json").read_text())
    assert raw["schema_version"] == 3 and raw["mode"] == "milestone2" and [s["footage_folder"] for s in raw["segments"]] == [str(b), str(a)]


def test_segment_validation_and_duplicates(env):
    c, pid, tp = env
    a = mkdir(tp, "f", "a")
    assert add(c, pid, tp / "nope").status_code == 404
    assert add(c, pid, "relative").status_code == 400
    txt = tp / "x.txt"
    txt.write_text("x")
    assert add(c, pid, a, txt).status_code == 400
    assert add(c, pid, a, tp / "missing.wav").status_code == 404
    assert add(c, pid, a).status_code == 200  # a part may be created without voice yet
    assert add(c, pid, str(a).upper()).status_code == 409  # same folder twice (Windows is case-insensitive)


def test_set_clear_voice_and_remove_never_touch_sources(env):
    c, pid, tp = env
    a = mkdir(tp, "f", "a")
    v = mkvoice(tp / "v" / "a.wav")
    sid = add(c, pid, a).json()["segments"][0]["segment_id"]
    r = c.post(f"/api/v1/projects/{pid}/segments/{sid}/voice", json={"path": str(v)}).json()
    assert r["segments"][0]["voice_over"] == {"path": str(v), "exists": True}
    assert c.delete(f"/api/v1/projects/{pid}/segments/{sid}/voice").json()["segments"][0]["voice_over"] is None
    assert c.delete(f"/api/v1/projects/{pid}/segments/{sid}").json()["segments"] == []
    assert c.delete(f"/api/v1/projects/{pid}/segments/{sid}").status_code == 404
    assert a.exists() and v.exists()


def test_missing_sources_are_flagged_not_dropped(env):
    c, pid, tp = env
    a = mkdir(tp, "f", "a")
    v = mkvoice(tp / "v" / "a.wav")
    add(c, pid, a, v)
    v.unlink()
    a.rmdir()
    s = c.get(f"/api/v1/projects/{pid}/media").json()["segments"][0]
    assert s["footage_folder"]["exists"] is False and s["voice_over"]["exists"] is False


# ---------- shared music / sfx ----------
def test_music_and_sfx_are_shared_across_projects(env):
    c, pid, tp = env
    m, s = mkdir(tp, "lib", "music"), mkdir(tp, "lib", "sfx")
    c.post("/api/v1/shared-media/folders", json={"kind": "music", "path": str(m)})
    r = c.post("/api/v1/shared-media/folders", json={"kind": "sfx", "path": str(s)}).json()
    assert r["music"] == [{"path": str(m), "exists": True}] and r["sfx"][0]["path"] == str(s)

    pid2 = c.post("/api/v1/projects", json={"name": "Other"}).json()["project"]["project_id"]
    assert pid2 != pid
    assert c.get("/api/v1/shared-media").json()["music"][0]["path"] == str(m)  # not tied to any project

    assert c.post("/api/v1/shared-media/folders", json={"kind": "music", "path": str(m)}).status_code == 409
    assert c.post("/api/v1/shared-media/folders", json={"kind": "footage", "path": str(m)}).status_code == 422
    assert c.delete("/api/v1/shared-media/folders", params={"kind": "music", "path": str(m)}).json()["music"] == []
    assert m.exists()
    # other keys in app-settings.json survive edits
    settings = json.loads((tp / "ws" / "settings" / "app-settings.json").read_text())
    assert settings["schema_version"] == 1 and "last_dirs" in settings


# ---------- remembered dialog location ----------
def test_dialog_opens_in_parent_of_last_choice(env):
    c, pid, tp = env
    assert c.get("/api/v1/dialog-dir", params={"kind": "footage", "project_id": pid}).json()["path"] is None
    cdir = mkdir(tp, "a", "b", "c")
    add(c, pid, cdir)
    assert c.get("/api/v1/dialog-dir", params={"kind": "footage", "project_id": pid}).json()["path"] == str(tp / "a" / "b")

    # voice remembers the folder holding the chosen file, separately from footage
    v = mkvoice(tp / "voices" / "x" / "a.wav")
    sid = c.get(f"/api/v1/projects/{pid}/media").json()["segments"][0]["segment_id"]
    c.post(f"/api/v1/projects/{pid}/segments/{sid}/voice", json={"path": str(v)})
    assert c.get("/api/v1/dialog-dir", params={"kind": "voice", "project_id": pid}).json()["path"] == str(tp / "voices" / "x")
    assert c.get("/api/v1/dialog-dir", params={"kind": "footage", "project_id": pid}).json()["path"] == str(tp / "a" / "b")


def test_dialog_dir_is_per_project_for_footage_and_global_for_music(env):
    c, pid, tp = env
    add(c, pid, mkdir(tp, "a", "b", "c"))
    pid2 = c.post("/api/v1/projects", json={"name": "Other"}).json()["project"]["project_id"]
    assert c.get("/api/v1/dialog-dir", params={"kind": "footage", "project_id": pid2}).json()["path"] is None

    m = mkdir(tp, "lib", "music", "rock")
    c.post("/api/v1/shared-media/folders", json={"kind": "music", "path": str(m)})
    for p in (pid, pid2, None):  # same answer whichever project is open
        params = {"kind": "music"} | ({"project_id": p} if p else {})
        assert c.get("/api/v1/dialog-dir", params=params).json()["path"] == str(tp / "lib" / "music")


def test_dialog_dir_falls_back_to_nearest_existing_parent(env):
    c, pid, tp = env
    cdir = mkdir(tp, "a", "b", "c")
    add(c, pid, cdir)
    (tp / "a" / "b" / "c").rmdir()
    (tp / "a" / "b").rmdir()
    assert c.get("/api/v1/dialog-dir", params={"kind": "footage", "project_id": pid}).json()["path"] == str(tp / "a")


# ---------- voice suggestion ----------
def test_suggest_voice_by_folder_name(env):
    c, pid, tp = env
    lion = mkdir(tp, "f", "Su-tu Chau Phi")
    mkvoice(tp / "f" / "su_tu chau phi.MP3")  # next to the folder, different punctuation/case
    mkvoice(tp / "f" / "other.wav")
    r = c.get(f"/api/v1/projects/{pid}/suggest-voice", params={"folder": str(lion)}).json()
    assert r["path"] == str(tp / "f" / "su_tu chau phi.MP3")

    inside = mkdir(tp, "f", "Voi")
    mkvoice(inside / "voi.wav")
    assert c.get(f"/api/v1/projects/{pid}/suggest-voice", params={"folder": str(inside)}).json()["path"] == str(inside / "voi.wav")
    assert c.get(f"/api/v1/projects/{pid}/suggest-voice", params={"folder": str(mkdir(tp, 'f', 'Ho'))}).json()["path"] is None


def test_suggest_voice_skips_voice_already_used(env):
    c, pid, tp = env
    a, b = mkdir(tp, "f", "same"), mkdir(tp, "g", "same")
    v = mkvoice(tp / "f" / "same.wav")
    add(c, pid, a, v)
    assert c.get(f"/api/v1/projects/{pid}/suggest-voice", params={"folder": str(b)}).json()["path"] is None


# ---------- migration from schema v1 ----------
def test_v1_media_json_is_upgraded_once(env):
    c, pid, tp = env
    f1, f2 = mkdir(tp, "f", "one"), mkdir(tp, "f", "two")
    mus, sfx = mkdir(tp, "m"), mkdir(tp, "s")
    v = mkvoice(tp / "old.wav")
    media_file = tp / "ws" / "projects" / pid / "media.json"
    media_file.write_text(json.dumps({
        "schema_version": 1,
        "voice_over": {"path": str(v)},
        "media_sources": {"footage": [str(f1), str(f2)], "music": [str(mus)], "sfx": [str(sfx)]},
    }))
    # reading project detail upgrades in memory only
    detail = c.get(f"/api/v1/projects/{pid}").json()["media"]
    assert [s["footage_folder"] for s in detail["segments"]] == [str(f1), str(f2)]
    assert json.loads(media_file.read_text())["schema_version"] == 1

    r = c.get(f"/api/v1/projects/{pid}/media").json()  # MediaManager persists the upgrade
    assert [s["voice_over"] is not None for s in r["segments"]] == [True, False]
    upgraded = json.loads(media_file.read_text())
    assert upgraded["schema_version"] == 3 and upgraded["mode"] == "legacy" and "media_sources" not in upgraded
    assert (media_file.with_name("media.json.bak")).exists()  # original kept
    shared = c.get("/api/v1/shared-media").json()
    assert shared["music"][0]["path"] == str(mus) and shared["sfx"][0]["path"] == str(sfx)

    ids = [s["segment_id"] for s in r["segments"]]
    assert [s["segment_id"] for s in c.get(f"/api/v1/projects/{pid}/media").json()["segments"]] == ids  # stable, not re-migrated
