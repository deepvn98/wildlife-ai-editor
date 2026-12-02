"""Per-clip analysis cache and the runner of the local analysis worker.

A clip's analysis is keyed by its source file (path, size, mtime), its source range and the analysis version: change any of them and the clip is analysed again; otherwise the stored
result is used and nothing is recomputed. The worker is a separate Python process (see vision/worker.py); the backend only reads its JSON results.
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from app.core.errors import AppError
from app.sfx.vision.defs import ANALYSIS_VERSION


def clip_key(media_path: str, in_s: float, out_s: float) -> str:
    try:
        st = os.stat(media_path)
        sig = f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        sig = "missing"
    raw = f"{os.path.normcase(os.path.abspath(media_path))}|{round(in_s, 3)}|{round(out_s, 3)}|{sig}|{ANALYSIS_VERSION}"
    return "a" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def load_cached(cache_dir: Path, key: str) -> Optional[dict]:
    f = Path(cache_dir) / f"{key}.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if d.get("analysis_version") == ANALYSIS_VERSION else None


def run_worker(python: Path, yolo: Path, clips: list[dict], out_dir: Path, work_dir: Path, on_event: Optional[Callable[[dict], None]] = None,
               cancel: Optional[threading.Event] = None, worker: Optional[Path] = None, max_s: float = 12.0) -> dict:
    """Runs the worker on `clips` ([{key, path, in_s, out_s}]) and relays its progress lines. Returns {'done': n, 'failed': {key: error}, 'fatal': str|None}."""
    from app.sfx.config import WORKER
    worker = worker or WORKER
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    req = work_dir / "request.json"
    req.write_text(json.dumps({"clips": clips, "out_dir": str(out_dir), "yolo_weights": str(yolo), "max_s": max_s}, ensure_ascii=False), encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen([str(python), str(worker), "--request", str(req)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", creationflags=flags)
    done, failed, fatal = 0, {}, None
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if cancel is not None and cancel.is_set():
                proc.kill()
                raise AppError("cancelled", "The analysis was cancelled.", 409)
            if not line.startswith("PROGRESS "):
                continue
            try:
                ev = json.loads(line[9:])
            except ValueError:
                continue
            if on_event:
                on_event(ev)
            if ev.get("event") == "clip_done":
                done += 1
            elif ev.get("event") == "clip_failed":
                failed[ev.get("key")] = ev.get("error")
            elif ev.get("event") == "fatal":
                fatal = ev.get("error")
        rc = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
    if rc not in (0, 1) and not fatal:
        fatal = f"the analysis worker stopped unexpectedly (exit code {rc})"
    return {"done": done, "failed": failed, "fatal": fatal}
