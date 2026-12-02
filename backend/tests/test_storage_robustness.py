import json
import os
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.errors import AppError
from app.storage import file_storage


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "b"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", None)
    monkeypatch.setattr(file_storage, "_BACKOFF", 0.0)
    from app.main import create_app

    with TestClient(create_app()) as c:
        ws = tmp_path / "ws"
        assert c.post("/api/v1/workspace/select", json={"path": str(ws)}).status_code == 200
        pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project"]["project_id"]
        yield c, pid, ws, monkeypatch


def test_no_write_probe_exists_any_more(env):
    c, pid, ws, _ = env
    assert not hasattr(file_storage, "check_writable")
    for _ in range(30):
        assert c.get("/api/v1/workspace").json()["valid"] is True
        assert c.get("/api/v1/projects").status_code == 200
    assert list(ws.glob(".wae_write_test_*")) == []  # reading the workspace never creates files


def test_many_threads_reading_while_one_writes_never_fail(env):
    c, pid, ws, _ = env
    errors: list[str] = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            for url in ("/api/v1/workspace", "/api/v1/projects", f"/api/v1/projects/{pid}", f"/api/v1/projects/{pid}/media"):
                r = c.get(url)
                if r.status_code != 200:
                    errors.append(f"{url} -> {r.status_code} {r.text[:120]}")

    threads = [threading.Thread(target=reader) for _ in range(8)]
    for t in threads:
        t.start()
    try:
        for i in range(40):  # the writer renames the project repeatedly (atomic JSON writes)
            assert c.patch(f"/api/v1/projects/{pid}", json={"name": f"Name {i}"}).status_code == 200
    finally:
        stop.set()
        for t in threads:
            t.join(10)
    assert errors == []
    assert list(ws.glob(".wae_write_test_*")) == []
    assert not list((ws / "projects" / pid).glob("*.tmp"))  # no temp files left behind


def test_a_transient_permission_error_on_replace_is_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(file_storage, "_BACKOFF", 0.0)
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(13, "Permission denied (held by another handle)")
        return real(src, dst)

    monkeypatch.setattr(file_storage.os, "replace", flaky)
    target = tmp_path / "data.json"
    file_storage.write_json_atomic(target, {"ok": True})
    assert json.loads(target.read_text()) == {"ok": True} and calls["n"] == 3
    file_storage.write_text_atomic(tmp_path / "a.txt", "hello")
    assert (tmp_path / "a.txt").read_text() == "hello"


def test_a_permanent_refusal_gives_a_clear_error_and_keeps_the_old_file(tmp_path, monkeypatch):
    monkeypatch.setattr(file_storage, "_BACKOFF", 0.0)
    target = tmp_path / "data.json"
    file_storage.write_json_atomic(target, {"version": 1})

    def refuse(src, dst):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(file_storage.os, "replace", refuse)
    with pytest.raises(AppError) as e:
        file_storage.write_json_atomic(target, {"version": 2})
    assert e.value.code == "not_writable" and "data.json" in e.value.message
    assert json.loads(target.read_text()) == {"version": 1}  # nothing half-written replaced the good file


def test_selecting_a_folder_that_refuses_writes_reports_it_clearly(env):
    c, pid, ws, mp = env
    other = ws.parent / "other"
    other.mkdir()

    def refuse(path, data):
        raise PermissionError(13, "Permission denied")

    mp.setattr("app.workspace.manager.write_json_atomic", refuse)
    r = c.post("/api/v1/workspace/select", json={"path": str(other)})
    assert r.status_code == 400 and r.json()["error"]["code"] == "not_writable"
    # the previously chosen workspace keeps working
    assert c.get("/api/v1/workspace").json()["path"] == str(ws)
