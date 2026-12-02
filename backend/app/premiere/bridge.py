"""WebSocket bridge between the backend and the ANM Video Assistant panel inside Premiere Pro.

Protocol (JSON text frames)
  panel -> backend: {"type":"hello"|"status", "app", "version", "project", "sequence"}
  backend -> panel: {"id": int, "cmd": str, "args": {...}}
  panel -> backend: {"type":"result", "id": int, "ok": bool, "data"|"error": ...}
"""
import asyncio
import itertools
import logging
import time
from typing import Any, Optional

from fastapi import WebSocket

from app.core.errors import AppError

log = logging.getLogger("wae.premiere")

HEARTBEAT_TIMEOUT = 20.0  # panel sends a status frame every ~5s


class PremiereBridge:
    def __init__(self) -> None:
        self._ws: Optional[WebSocket] = None
        self._pending: dict[int, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self.info: dict[str, Any] = {}
        self.connected_at: Optional[float] = None
        self.last_seen: float = 0.0

    @property
    def connected(self) -> bool:
        return self._ws is not None and (time.time() - self.last_seen) < HEARTBEAT_TIMEOUT

    async def serve(self, ws: WebSocket) -> None:
        await ws.accept()
        previous = self._ws
        self._ws = ws
        self.connected_at = self.last_seen = time.time()
        self.info = {}
        if previous is not None:  # a newer panel instance replaces the old one
            try:
                await previous.close(code=1000)
            except Exception:
                pass
        log.info("Premiere panel connected")
        try:
            while True:
                msg = await ws.receive_json()
                self.last_seen = time.time()
                kind = msg.get("type")
                if kind in ("hello", "status"):
                    self.info = {k: msg.get(k) for k in ("app", "version", "project", "sequence")}
                elif kind == "result":
                    fut = self._pending.pop(msg.get("id"), None)
                    if fut and not fut.done():
                        fut.set_result(msg)
        except Exception:  # disconnect or malformed frame
            pass
        finally:
            if self._ws is ws:
                self._ws = None
                self.info = {}
                self.connected_at = None
                for fut in self._pending.values():
                    if not fut.done():
                        fut.set_exception(AppError("premiere_disconnected", "Premiere panel disconnected.", 503))
                self._pending.clear()
            log.info("Premiere panel disconnected")

    async def request(self, cmd: str, args: Optional[dict] = None, timeout: float = 15.0) -> Any:
        if not self.connected or self._ws is None:
            raise AppError("premiere_not_connected", "Premiere Pro panel is not connected.", 409)
        req_id = next(self._ids)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        try:
            await self._ws.send_json({"id": req_id, "cmd": cmd, "args": args or {}})
            msg = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise AppError("premiere_timeout", f"Premiere did not answer '{cmd}' in time.", 504) from None
        finally:
            self._pending.pop(req_id, None)
        if not msg.get("ok"):
            raise AppError("premiere_error", str(msg.get("error", "Unknown Premiere error")), 502)
        return msg.get("data")
