import json
import threading

import pytest
from fastapi.testclient import TestClient

from app.premiere import launcher, linker


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "b"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", None)
    from app.main import create_app

    with TestClient(create_app()) as c:
        c.post("/api/v1/workspace/select", json={"path": str(tmp_path / "ws")})
        pid = c.post("/api/v1/projects", json={"name": "Hoang Dã Châu Phi"}).json()["project"]["project_id"]
        yield c, pid, tmp_path, monkeypatch


def add_required_media(c, pid, tp):
    """Two complete parts: footage folder + voice-over each."""
    for name in ("one", "two"):
        folder = tp / "footage" / name
        folder.mkdir(parents=True)
        voice = tp / "voice" / f"{name}.wav"
        voice.parent.mkdir(exist_ok=True)
        voice.write_bytes(b"RIFF")
        r = c.post(f"/api/v1/projects/{pid}/segments", json={"footage_folder": str(folder), "voice_over": str(voice)})
        assert r.status_code == 200


def run_save_with_panel(c, pid, answer):
    """Connect a fake panel, fire POST /save in a thread, let `answer(req)` build the panel's result."""
    out = {}
    with c.websocket_connect("/ws/premiere") as ws:
        ws.send_json({"type": "hello", "app": "Premiere Pro", "version": "25.1.0", "project": None, "sequence": None})
        t = threading.Thread(target=lambda: out.update(r=c.post(f"/api/v1/projects/{pid}/premiere/open")))
        t.start()
        req = ws.receive_json()
        out["req"] = req
        data = answer(req)
        ws.send_json({"type": "result", "id": req["id"], "ok": True, "data": data})
        if data.get("state") in ("opened", "created"):  # the linker then pings until the panel reports this project
            ping = ws.receive_json()
            name = req["args"]["path"].replace("\\", "/").split("/")[-1]
            ws.send_json({"type": "result", "id": ping["id"], "ok": True, "data": {"project": name}})
        t.join(15)
    return out


def test_requires_at_least_one_part(env):
    c, pid, tp, _ = env
    r = c.post(f"/api/v1/projects/{pid}/premiere/open")
    assert r.status_code == 422
    assert r.json()["error"]["details"] == {"no_segments": True, "incomplete": []}


def test_every_part_must_be_complete(env):
    c, pid, tp, _ = env
    add_required_media(c, pid, tp)
    # a third part without voice
    extra = tp / "footage" / "three"
    extra.mkdir()
    c.post(f"/api/v1/projects/{pid}/segments", json={"footage_folder": str(extra)})
    d = c.post(f"/api/v1/projects/{pid}/premiere/open").json()["error"]["details"]
    assert d == {"no_segments": False, "incomplete": [{"index": 3, "name": "three", "problems": ["voice_over"]}]}


def test_missing_files_on_disk_do_not_count(env):
    c, pid, tp, _ = env
    add_required_media(c, pid, tp)
    (tp / "voice" / "one.wav").unlink()
    (tp / "footage" / "two").rmdir()
    d = c.post(f"/api/v1/projects/{pid}/premiere/open").json()["error"]["details"]
    assert d["incomplete"] == [
        {"index": 1, "name": "one", "problems": ["voice_over"]},
        {"index": 2, "name": "two", "problems": ["footage"]},
    ]


def test_creates_then_reopens_same_prproj(env):
    c, pid, tp, _ = env
    add_required_media(c, pid, tp)

    out = run_save_with_panel(c, pid, lambda req: {"state": "created", "path": req["args"]["path"]})
    req = out["req"]
    assert req["cmd"] == "openOrCreateProject" and req["args"]["create"] is True
    path = req["args"]["path"]
    assert path.endswith(f"Hoang-Da-Chau-Phi_{pid}.prproj")
    assert "\\premiere\\" in path or "/premiere/" in path
    assert out["r"].status_code == 200 and out["r"].json()["state"] == "created"
    info = json.loads((tp / "ws" / "projects" / pid / "premiere" / "integration.json").read_text())
    assert info["prproj_path"] == path and info["state"] == "linked"

    # Premiere would have created the file; a second save must open it, not create a new one.
    open(path, "wb").close()
    out2 = run_save_with_panel(c, pid, lambda req: {"state": "opened", "path": req["args"]["path"]})
    assert out2["req"]["args"] == {"path": path, "create": False}
    assert out2["r"].json()["state"] == "opened"

    # Renaming the project in the app must not change the .prproj file name.
    c.patch(f"/api/v1/projects/{pid}", json={"name": "Totally different"})
    out3 = run_save_with_panel(c, pid, lambda req: {"state": "already_open", "path": req["args"]["path"]})
    assert out3["req"]["args"]["path"] == path


def test_other_project_open_is_reported_not_overwritten(env):
    c, pid, tp, _ = env
    add_required_media(c, pid, tp)
    out = run_save_with_panel(c, pid, lambda req: {"state": "blocked", "openProject": "Other.prproj"})
    assert out["r"].status_code == 409
    err = out["r"].json()["error"]
    assert err["code"] == "premiere_other_project_open" and err["details"]["open_project"] == "Other.prproj"
    assert not (tp / "ws" / "projects" / pid / "premiere" / "integration.json").read_text().count("linked")


def test_premiere_not_installed(env):
    c, pid, tp, mp = env
    add_required_media(c, pid, tp)
    mp.setattr(launcher, "is_running", lambda: False)
    mp.setattr(launcher, "find_exe", lambda: None)
    r = c.post(f"/api/v1/projects/{pid}/premiere/open")
    assert r.status_code == 404 and r.json()["error"]["code"] == "premiere_not_found"


def test_launches_premiere_when_not_running_and_times_out_cleanly(env):
    c, pid, tp, mp = env
    add_required_media(c, pid, tp)
    launched = []
    mp.setattr(launcher, "is_running", lambda: False)
    mp.setattr(launcher, "find_exe", lambda: "C:/fake/Adobe Premiere Pro.exe")
    mp.setattr(launcher, "launch", lambda exe, project=None: launched.append(exe))
    mp.setattr(linker, "LAUNCH_TIMEOUT", 1.0)
    r = c.post(f"/api/v1/projects/{pid}/premiere/open")
    assert launched == ["C:/fake/Adobe Premiere Pro.exe"]
    assert r.status_code == 504 and r.json()["error"]["code"] == "premiere_connect_timeout"


def test_does_not_launch_a_second_premiere_if_already_running(env):
    c, pid, tp, mp = env
    add_required_media(c, pid, tp)
    mp.setattr(launcher, "is_running", lambda: True)
    mp.setattr(launcher, "launch", lambda exe, project=None: pytest.fail("must not launch twice"))
    mp.setattr(linker, "LAUNCH_TIMEOUT", 1.0)
    assert c.post(f"/api/v1/projects/{pid}/premiere/open").status_code == 504


def test_slugify_handles_vietnamese():
    assert linker.slugify("Đồng cỏ Châu Phi!") == "Dong-co-Chau-Phi"
    assert linker.slugify("???") == "project"


# ---------- plain "Save project": check the inputs and save, never touch Premiere ----------
def test_save_validates_and_saves_without_premiere(env):
    c, pid, tp, mp = env
    mp.setattr(launcher, "is_running", lambda: pytest.fail("Save must not look for Premiere"))
    mp.setattr(launcher, "launch", lambda exe, project=None: pytest.fail("Save must not launch Premiere"))

    r = c.post(f"/api/v1/projects/{pid}/save")  # no parts yet
    assert r.status_code == 422 and r.json()["error"]["details"]["no_segments"] is True

    add_required_media(c, pid, tp)
    before = c.get(f"/api/v1/projects/{pid}").json()["project"]["updated_at"]
    r = c.post(f"/api/v1/projects/{pid}/save")
    assert r.status_code == 200
    body = r.json()
    assert body["saved"] is True and body["parts"] == 2 and body["saved_at"]
    assert c.get(f"/api/v1/projects/{pid}").json()["project"]["updated_at"] >= before
    assert not (tp / "ws" / "projects" / pid / "premiere" / "integration.json").read_text().count("linked")


def test_save_reports_incomplete_parts(env):
    c, pid, tp, _ = env
    add_required_media(c, pid, tp)
    (tp / "voice" / "two.wav").unlink()
    d = c.post(f"/api/v1/projects/{pid}/save").json()["error"]["details"]
    assert d["incomplete"] == [{"index": 2, "name": "two", "problems": ["voice_over"]}]
