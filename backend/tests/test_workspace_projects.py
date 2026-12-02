import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "bootstrap"))
    monkeypatch.delenv("WAE_TOKEN", raising=False)
    from app.main import create_app

    return TestClient(create_app()), tmp_path


def test_first_run_is_unconfigured(client):
    c, _ = client
    r = c.get("/api/v1/workspace")
    assert r.json()["configured"] is False
    assert c.get("/api/v1/projects").status_code == 409


def test_select_creates_structure_and_persists(client, tmp_path):
    c, tp = client
    ws = tp / "ws"
    r = c.post("/api/v1/workspace/select", json={"path": str(ws)})
    assert r.status_code == 200 and r.json()["valid"] is True
    for sub in ("projects", "settings", "cache", "logs"):
        assert (ws / sub).is_dir()
    assert (ws / "workspace.json").exists()

    # "restart": a fresh app must rediscover the workspace from bootstrap
    from app.main import create_app

    c2 = TestClient(create_app())
    assert c2.get("/api/v1/workspace").json()["path"] == str(ws)


def test_select_does_not_overwrite_existing_workspace(client):
    c, tp = client
    ws = tp / "ws"
    c.post("/api/v1/workspace/select", json={"path": str(ws)})
    first = json.loads((ws / "workspace.json").read_text())
    c.post("/api/v1/workspace/select", json={"path": str(ws)})
    assert json.loads((ws / "workspace.json").read_text()) == first


def test_invalid_paths(client):
    c, tp = client
    assert c.post("/api/v1/workspace/select", json={"path": "relative/dir"}).status_code == 400
    f = tp / "afile.txt"
    f.write_text("x")
    assert c.post("/api/v1/workspace/select", json={"path": str(f)}).status_code == 400
    assert c.post("/api/v1/workspace/select", json={"path": str(tp / "no" / "parent")}).status_code == 400


def test_missing_workspace_is_not_recreated(client):
    c, tp = client
    ws = tp / "ws"
    c.post("/api/v1/workspace/select", json={"path": str(ws)})
    import shutil

    shutil.rmtree(ws)
    info = c.get("/api/v1/workspace").json()
    assert info["configured"] is True and info["valid"] is False
    assert not ws.exists()  # must not silently re-create


def test_project_lifecycle(client):
    c, tp = client
    c.post("/api/v1/workspace/select", json={"path": str(tp / "ws")})
    r = c.post("/api/v1/projects", json={"name": "African Savannah"})
    assert r.status_code == 201
    pid = r.json()["project"]["project_id"]
    assert (tp / "ws" / "projects" / pid / "project.json").exists()
    assert (tp / "ws" / "projects" / pid / "cache" / "thumbnails").is_dir()

    assert [p["name"] for p in c.get("/api/v1/projects").json()] == ["African Savannah"]
    r = c.patch(f"/api/v1/projects/{pid}", json={"name": "Renamed"})
    assert r.json()["project"]["name"] == "Renamed"
    assert c.get(f"/api/v1/projects/{pid}").json()["project"]["name"] == "Renamed"

    assert c.post("/api/v1/projects", json={"name": ""}).status_code == 422
    assert c.get("/api/v1/projects/..%2F..").status_code in (400, 404)
    assert c.get("/api/v1/projects/prj_000000000000").status_code == 404


def test_corrupt_json_recovers_from_backup(client):
    c, tp = client
    c.post("/api/v1/workspace/select", json={"path": str(tp / "ws")})
    pid = c.post("/api/v1/projects", json={"name": "A"}).json()["project"]["project_id"]
    c.patch(f"/api/v1/projects/{pid}", json={"name": "B"})  # creates .bak holding name "A"
    pj = tp / "ws" / "projects" / pid / "project.json"
    pj.write_text("{ broken json", encoding="utf-8")
    assert c.get(f"/api/v1/projects/{pid}").json()["project"]["name"] == "A"
    assert pj.read_text(encoding="utf-8") == "{ broken json"  # bad file preserved, not overwritten


def test_token_required_when_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "b"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", "secret")
    from app.main import create_app

    c = TestClient(create_app())
    assert c.get("/api/v1/health").status_code == 401
    assert c.get("/api/v1/health", headers={"x-wae-token": "secret"}).status_code == 200
