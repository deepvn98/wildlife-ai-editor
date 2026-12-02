"""Transport to Premiere without the production Bridge.

Any CEP page that Premiere runs exposes Chrome DevTools on its debug port (the .debug file of the installed ANM extensions gives 8088 for the
panel and 8089 for the invisible loader). We open one of those pages over the DevTools WebSocket and call `__adobe_cep__.evalScript(...)` in it,
which runs ExtendScript inside Premiere. Nothing is installed or changed: probe.jsx is evaluated from its file path ($.evalFile).

`Link` has an injectable `evaluate` so the rest of the probe can be tested without Premiere.
"""
import asyncio
import json
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

PORTS = range(8088, 8100)
DEFAULT_TIMEOUT = 120.0  # seconds per ExtendScript call. Never raised automatically: a slow call is a finding, not something to wait out.


class ProbeError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def discover() -> list[dict]:
    """CEP pages reachable on the debug ports: [{port, title, ws}]."""
    found = []
    for port in PORTS:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=0.8) as r:
                for page in json.loads(r.read().decode("utf-8")):
                    if page.get("webSocketDebuggerUrl"):
                        found.append({"port": port, "title": page.get("title", ""), "ws": page["webSocketDebuggerUrl"], "url": page.get("url", "")})
        except Exception:
            continue
    return found


async def _evaluate(ws_url: str, script: str, timeout: float) -> str:
    import websockets  # in the backend venv

    expr = ("new Promise(function(res){ try { window.__adobe_cep__.evalScript(" + json.dumps(script) + ", function(r){ res(String(r)); }); } "
            "catch(e){ res('CEP_EVAL_THROW: ' + e); } })")
    async with websockets.connect(ws_url, max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": expr, "awaitPromise": True, "returnByValue": True}}))
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
            if msg.get("id") == 1:
                break
    if "error" in msg:
        raise ProbeError("cdp_error", json.dumps(msg["error"]))
    res = msg["result"]
    if res.get("exceptionDetails"):
        raise ProbeError("cdp_exception", json.dumps(res["exceptionDetails"])[:400])
    return res["result"].get("value", "")


class Link:
    def __init__(self, probe_jsx: Path, evaluate: Optional[Callable[[str, float], str]] = None, timeout: float = DEFAULT_TIMEOUT):
        self.probe_jsx = Path(probe_jsx)
        self.timeout = timeout
        self._evaluate = evaluate
        self._injected = evaluate is not None  # tests inject a fake; a real link rediscovers the page on every connect()
        self.calls: list[dict] = []  # every call with its duration and size: the raw material of the performance report
        self.loaded = False

    # ---- connecting
    def connect(self) -> dict:
        if not self._injected:
            pages = discover()
            if not pages:
                raise ProbeError("no_cep_page", "No CEP debug page found on ports 8088-8099. Is Premiere running with the ANM extensions installed (install.ps1) and restarted?")
            pages.sort(key=lambda p: (0 if "loader" in p["url"] else 1))  # the invisible loader is always running; the panel may be closed
            page = pages[0]
            self.page = page
            ws = page["ws"]
            self._evaluate = lambda script, timeout: asyncio.run(_evaluate(ws, script, timeout))
        return self.load()

    def load(self) -> dict:
        path = str(self.probe_jsx.resolve()).replace("\\", "/")
        raw = self._raw("$.evalFile(" + json.dumps(path) + "); typeof ANMPROBE === 'undefined' ? 'NOT_LOADED' : ANMPROBE.version", "load")
        if raw.strip() != "0.1.0" and not raw.strip()[:1].isdigit():
            raise ProbeError("probe_not_loaded", f"probe.jsx did not load: {raw[:300]}")
        self.loaded = True
        return {"probe_version": raw.strip()}

    def _raw(self, script: str, label: str) -> str:
        import time

        t0 = time.time()
        try:
            out = self._evaluate(script, self.timeout)
        except asyncio.TimeoutError:
            self.calls.append({"cmd": label, "seconds": round(time.time() - t0, 3), "bytes": 0, "timeout": True})
            raise ProbeError("timeout", f"'{label}' did not return within {self.timeout:g} s (not retried, not extended)") from None
        except OSError as e:
            raise ProbeError("connection_lost", str(e)) from None
        self.calls.append({"cmd": label, "seconds": round(time.time() - t0, 3), "bytes": len(out.encode("utf-8", "replace")), "timeout": False})
        return out

    # ---- commands
    def call(self, cmd: str, args: Optional[dict] = None) -> Any:
        script = "ANMPROBE.call(" + json.dumps(cmd) + "," + json.dumps(json.dumps(args or {})) + ")"
        raw = self._raw(script, cmd)
        if raw in ("EvalScript error.", "", "undefined"):
            raise ProbeError("evalscript_error", f"'{cmd}' returned {raw!r}")
        try:
            msg = json.loads(raw)
        except ValueError:
            raise ProbeError("bad_response", raw[:300]) from None
        if not msg.get("ok"):
            raise ProbeError("premiere_error", str(msg.get("error")))
        return msg["data"]
