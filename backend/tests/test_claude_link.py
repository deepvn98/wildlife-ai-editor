import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ai import claude_cli

FAKE_CLAUDE = r"""@echo off
if "%~1"=="--version" goto ver
if "%~1"=="auth" goto auth
if "%~1"=="-p" goto ping
exit /b 1
:ver
echo 9.9.9 (Claude Code)
exit /b 0
:auth
echo {"loggedIn": %FAKE_LOGGED_IN%, "authMethod": "claude.ai"}
exit /b 0
:ping
if defined FAKE_PING_ERROR goto pingerr
echo {"result": "OK", "is_error": false}
exit /b 0
:pingerr
echo {"result": "Credit balance is too low", "is_error": true}
exit /b 0
"""


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Isolated machine: fake claude on PATH, empty home/appdata, in-memory credential store."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude.cmd").write_text(FAKE_CLAUDE)
    home = tmp_path / "home"
    home.mkdir()
    for k, v in {"USERPROFILE": home, "LOCALAPPDATA": home / "local", "APPDATA": home / "roaming"}.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('SystemRoot', 'C:/Windows')}\\System32")
    monkeypatch.setenv("FAKE_LOGGED_IN", "true")
    monkeypatch.delenv("FAKE_PING_ERROR", raising=False)
    monkeypatch.setenv("WAE_BOOTSTRAP_DIR", str(tmp_path / "boot"))
    monkeypatch.setattr("app.core.config.APP_TOKEN", None)

    store: dict = {}
    monkeypatch.setattr("keyring.set_password", lambda s, a, p: store.__setitem__((s, a), p))
    monkeypatch.setattr("keyring.get_password", lambda s, a: store.get((s, a)))
    monkeypatch.setattr("keyring.delete_password", lambda s, a: store.pop((s, a), None))

    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c, tmp_path, bin_dir, store, monkeypatch


def claude_status(c):
    return c.get("/api/v1/system/status").json()["claude"]


# ---------- defaults ----------
def test_not_linked_by_default(env):
    c, *_ = env
    info = c.get("/api/v1/claude").json()
    assert info["mode"] == "none" and info["cli_path"] is None and info["has_api_key"] is False
    assert info["status"]["state"] == "not_configured"
    assert claude_status(c)["state"] == "not_configured"


# ---------- Claude Code ----------
def test_detects_claude_on_path(env):
    c, tp, bin_dir, *_ = env
    cands = c.post("/api/v1/claude/detect").json()["candidates"]
    assert len(cands) == 1 and cands[0]["version"] == "9.9.9" and cands[0]["source"] == "path"
    assert Path(cands[0]["path"]).name.lower() == "claude.cmd"


def test_automatic_mode_goes_online_without_spending_tokens(env):
    c, *_ = env
    r = c.put("/api/v1/claude", json={"mode": "cli"}).json()
    assert r["status"]["state"] == "online" and r["status"]["code"] == "ok" and "9.9.9" in r["status"]["detail"]
    s = claude_status(c)
    assert s["state"] == "online" and "9.9.9" in s["detail"]


def test_not_signed_in_is_reported(env):
    c, tp, bin_dir, store, mp = env
    mp.setenv("FAKE_LOGGED_IN", "false")
    r = c.put("/api/v1/claude", json={"mode": "cli"}).json()
    assert r["status"]["state"] == "error" and r["status"]["code"] == "cli_not_logged_in"


def test_no_claude_installed(env):
    c, tp, bin_dir, store, mp = env
    (bin_dir / "claude.cmd").unlink()
    r = c.put("/api/v1/claude", json={"mode": "cli"}).json()
    assert r["status"]["state"] == "error" and r["status"]["code"] == "cli_not_found" and r["candidates"] == []


def test_manual_path_is_validated_and_stored_per_machine(env):
    c, tp, bin_dir, *_ = env
    assert c.put("/api/v1/claude", json={"mode": "cli", "cli_path": str(tp / "missing.exe")}).status_code == 404
    junk = tp / "notclaude.cmd"
    junk.write_text("@echo off\necho hello\n")
    r = c.put("/api/v1/claude", json={"mode": "cli", "cli_path": str(junk)})
    assert r.status_code == 400 and r.json()["error"]["code"] == "not_claude"

    other = tp / "elsewhere"
    other.mkdir()
    custom = other / "claude.cmd"
    custom.write_text(FAKE_CLAUDE)
    r = c.put("/api/v1/claude", json={"mode": "cli", "cli_path": str(custom)}).json()
    assert r["cli_path"] == str(custom) and r["status"]["state"] == "online"

    saved = json.loads((tp / "boot" / "machine-settings.json").read_text())
    assert saved["claude"] == {"mode": "cli", "cli_path": str(custom), "model": "claude-sonnet-5-5", "effort": "medium"}


def test_test_button_runs_a_real_but_minimal_call(env):
    c, tp, bin_dir, store, mp = env
    c.put("/api/v1/claude", json={"mode": "cli"})
    r = c.post("/api/v1/claude/test").json()
    assert r["ok"] is True and r["code"] == "ok" and r["detail"] == "OK" and r["version"] == "9.9.9"

    mp.setenv("FAKE_PING_ERROR", "1")
    r = c.post("/api/v1/claude/test").json()
    assert r["ok"] is False and r["code"] == "ping_failed" and "Credit" in r["detail"]


def test_test_requires_a_linked_claude(env):
    c, *_ = env
    assert c.post("/api/v1/claude/test").json() == {"ok": False, "code": "not_configured", "detail": None, "elapsed_ms": 0, "version": None}


# ---------- API key ----------
def test_api_key_is_stored_in_credential_store_and_never_returned(env):
    c, tp, bin_dir, store, mp = env
    assert c.put("/api/v1/claude/api-key", json={"key": "not-a-key"}).status_code == 400
    key = "sk-ant-api03-" + "x" * 40
    r = c.put("/api/v1/claude/api-key", json={"key": key})
    assert r.status_code == 200 and r.json()["has_api_key"] is True
    assert key not in r.text and key not in c.get("/api/v1/claude").text and key not in claude_status(c).__str__()
    assert list(store.values()) == [key]
    # no JSON file on disk may contain the key
    for f in tp.rglob("*.json"):
        assert key not in f.read_text(encoding="utf-8")

    mp.setattr("app.ai.api_key.check_key", lambda k: (True, "ok"))
    r = c.put("/api/v1/claude", json={"mode": "api"}).json()
    assert r["status"]["state"] == "online"
    assert c.post("/api/v1/claude/test").json()["ok"] is True

    mp.setattr("app.ai.api_key.check_key", lambda k: (False, "api_key_invalid"))
    t = c.post("/api/v1/claude/test").json()
    assert t["ok"] is False and t["code"] == "api_key_invalid"

    assert c.delete("/api/v1/claude/api-key").json()["has_api_key"] is False
    assert store == {}
    r = c.put("/api/v1/claude", json={"mode": "api"}).json()
    assert r["status"]["state"] == "not_configured" and r["status"]["code"] == "api_key_missing"


def test_unreachable_api_reports_network(env):
    c, tp, bin_dir, store, mp = env
    c.put("/api/v1/claude/api-key", json={"key": "sk-ant-api03-" + "y" * 40})
    mp.setattr("app.ai.api_key.check_key", lambda k: (False, "network"))
    r = c.put("/api/v1/claude", json={"mode": "api"}).json()
    assert r["status"]["state"] == "error" and r["status"]["code"] == "network"


# ---------- locator details ----------
def test_ide_extension_binaries_pick_newest_version(env):
    c, tp, bin_dir, store, mp = env
    home = tp / "home"
    for v in ("2.1.9", "2.1.312", "2.1.322"):
        d = home / ".vscode" / "extensions" / f"anthropic.claude-code-{v}-win32-x64" / "resources" / "native-binary"
        d.mkdir(parents=True)
        (d / "claude.exe").write_bytes(b"")
    (bin_dir / "claude.cmd").unlink()
    mp.setattr(claude_cli, "version_of", lambda p: "1.0.0")
    found = claude_cli.find_candidates()
    assert len(found) == 1 and "2.1.322" in found[0].path and found[0].source == "ide:.vscode"  # 2.1.322 > 2.1.312 > 2.1.9 (numeric, not text)


def test_child_env_drops_nested_session_markers(monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "x")
    monkeypatch.setenv("CLAUDE_AGENT_SDK_VERSION", "1")
    monkeypatch.setenv("KEEP_ME", "yes")
    env = claude_cli.clean_env()
    assert not any(k.upper().startswith(("CLAUDECODE", "CLAUDE_CODE", "CLAUDE_AGENT")) for k in env)
    assert env["KEEP_ME"] == "yes"


def test_a_chosen_claude_that_disappears_falls_back_to_the_detected_one(env):
    """An editor extension keeps its binary in a versioned folder and deletes it on update: the saved path must not leave Claude 'not found'."""
    c, tp, bin_dir, store, mp = env
    old = tp / "ext-1.0.0" / "claude.cmd"
    old.parent.mkdir()
    old.write_text(FAKE_CLAUDE)
    assert c.put("/api/v1/claude", json={"mode": "cli", "cli_path": str(old)}).json()["status"]["state"] == "online"
    old.unlink()
    old.parent.rmdir()
    st = claude_status(c)
    assert st["state"] == "online", st  # the claude on PATH takes over
