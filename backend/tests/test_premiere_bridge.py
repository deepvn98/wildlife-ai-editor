import asyncio
import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "b"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", "tok")
    from app.main import create_app

    # `with` keeps ONE event loop alive for all requests, like a real uvicorn server.
    with TestClient(create_app(), headers={"x-wae-token": "tok"}) as c:
        yield c


def test_offline_by_default(client):
    assert client.get("/api/v1/premiere/status").json()["connected"] is False
    assert client.get("/api/v1/system/status").json()["premiere"]["state"] == "offline"
    assert client.get("/api/v1/premiere/project").status_code == 409


def test_ws_rejects_bad_token(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/premiere?token=wrong"):
            pass


def test_panel_connects_and_status_goes_online_then_offline(client):
    with client.websocket_connect("/ws/premiere?token=tok") as ws:
        ws.send_json({"type": "hello", "app": "Premiere Pro", "version": "25.1.0", "project": "Doc.prproj", "sequence": "Main"})
        ws.send_json({"type": "status", "app": "Premiere Pro", "version": "25.1.0", "project": "Doc.prproj", "sequence": "Main"})
        # give the server loop a moment to process frames
        for _ in range(50):
            s = client.get("/api/v1/premiere/status").json()
            if s["project_name"]:
                break
        assert s == {"connected": True, "app_version": "25.1.0", "project_name": "Doc.prproj", "sequence_name": "Main"}
        assert client.get("/api/v1/system/status").json()["premiere"]["state"] == "online"
    assert client.get("/api/v1/premiere/status").json()["connected"] is False


def test_request_roundtrip(client):
    with client.websocket_connect("/ws/premiere?token=tok") as ws:
        ws.send_json({"type": "hello", "app": "Premiere Pro", "version": "25.1.0", "project": "P", "sequence": None})
        out = {}
        t = threading.Thread(target=lambda: out.update(r=client.get("/api/v1/premiere/project")))
        t.start()
        req = ws.receive_json()
        assert req["cmd"] == "getProjectInfo"
        ws.send_json({"type": "result", "id": req["id"], "ok": True, "data": {"name": "P", "sequences": []}})
        t.join(10)
        assert out["r"].status_code == 200 and out["r"].json()["name"] == "P"


def test_premiere_error_is_reported(client):
    with client.websocket_connect("/ws/premiere?token=tok") as ws:
        ws.send_json({"type": "hello", "app": "Premiere Pro", "version": "1", "project": None, "sequence": None})
        out = {}
        t = threading.Thread(target=lambda: out.update(r=client.get("/api/v1/premiere/project")))
        t.start()
        req = ws.receive_json()
        ws.send_json({"type": "result", "id": req["id"], "ok": False, "error": "Chưa mở project nào."})
        t.join(10)
        assert out["r"].status_code == 502
        assert out["r"].json()["error"]["code"] == "premiere_error"



# ---- the Premiere step: start Premiere if needed, wait for the panel, make sure the right project is open and the panel is back
_REAL_SLEEP = asyncio.sleep if "asyncio" in globals() else None


async def _no_sleep(_seconds):
    import asyncio as _a
    await _REAL_SLEEP(0)


def _linker(bridge):
    from app.premiere.linker import PremiereLinker
    return PremiereLinker(None, None, bridge)


class _Bridge:
    """connected flips to True after `connect_after` checks; ping answers per script."""
    def __init__(self, connect_after=0, pings=None):
        self.checks, self.connect_after, self.pings, self.calls = 0, connect_after, list(pings or []), []

    @property
    def connected(self):
        self.checks += 1
        return self.checks > self.connect_after

    async def request(self, cmd, args=None, timeout=15.0):
        from app.core.errors import AppError
        self.calls.append(cmd)
        nxt = self.pings.pop(0) if self.pings else None
        if isinstance(nxt, Exception) or nxt is None:
            raise nxt or AppError("premiere_not_connected", "x", 409)
        return {"project": nxt}


def test_premiere_started_only_when_not_running(monkeypatch):
    import asyncio
    from app.premiere import launcher
    started = []
    monkeypatch.setattr(launcher, "find_exe", lambda: "C:/fake/Premiere.exe")
    monkeypatch.setattr(launcher, "launch", lambda exe, project=None: started.append(exe))
    monkeypatch.setattr("app.premiere.linker.asyncio.sleep", _no_sleep)
    monkeypatch.setattr(launcher, "is_running", lambda: False)
    asyncio.run(_linker(_Bridge(connect_after=3))._ensure_premiere())
    assert started == ["C:/fake/Premiere.exe"]  # not running: started, then waited for the panel
    monkeypatch.setattr(launcher, "is_running", lambda: True)
    asyncio.run(_linker(_Bridge(connect_after=3))._ensure_premiere())
    assert started == ["C:/fake/Premiere.exe"]  # already running: left alone, only waited for the panel
    asyncio.run(_linker(_Bridge(connect_after=0))._ensure_premiere())  # panel already connected: nothing at all


def test_panel_never_connects_gives_the_open_the_panel_message(monkeypatch):
    import asyncio
    import pytest
    from app.core.errors import AppError
    from app.premiere import launcher
    import app.premiere.linker as lk
    monkeypatch.setattr(lk, "LAUNCH_TIMEOUT", 0.05)
    monkeypatch.setattr(launcher, "is_running", lambda: True)
    with pytest.raises(AppError) as e:
        asyncio.run(_linker(_Bridge(connect_after=10**9))._ensure_premiere())
    assert e.value.code == "premiere_panel_not_connected"
    monkeypatch.setattr(launcher, "is_running", lambda: False)
    monkeypatch.setattr(launcher, "find_exe", lambda: "C:/fake/Premiere.exe")
    monkeypatch.setattr(launcher, "launch", lambda exe, project=None: None)
    with pytest.raises(AppError) as e:
        asyncio.run(_linker(_Bridge(connect_after=10**9))._ensure_premiere())
    assert e.value.code == "premiere_connect_timeout"


def test_wait_for_panel_after_opening_a_project(monkeypatch):
    import asyncio
    from pathlib import Path
    import pytest
    from app.core.errors import AppError
    import app.premiere.linker as lk
    monkeypatch.setattr("app.premiere.linker.asyncio.sleep", _no_sleep)
    target = Path("C:/x/ANM-29-k1_prj_1.prproj")
    gone = AppError("premiere_not_connected", "x", 409)
    # the panel is gone for a while (closed by Premiere), then answers with the right project
    b = _Bridge(pings=[gone, gone, "Other.prproj", "ANM-29-K1_PRJ_1.prproj"])
    asyncio.run(_linker(b)._wait_panel_back(target))
    assert b.calls == ["ping"] * 4
    # the panel never comes back
    monkeypatch.setattr(lk, "PANEL_RETURN_TIMEOUT", 0.05)
    with pytest.raises(AppError) as e:
        asyncio.run(_linker(_Bridge(pings=[]))._wait_panel_back(target))
    assert e.value.code == "premiere_panel_lost"
