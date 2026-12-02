"""Finds, detects and starts Adobe Premiere Pro on Windows."""
import glob
import os
import subprocess
from pathlib import Path
from typing import Optional

PROCESS_NAME = "Adobe Premiere Pro.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_exe() -> Optional[str]:
    override = os.environ.get("WAE_PREMIERE_EXE")
    if override and Path(override).is_file():
        return override
    roots = {os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"), r"C:\Program Files"}
    matches: list[str] = []
    for root in filter(None, roots):
        matches += glob.glob(os.path.join(root, "Adobe", "Adobe Premiere Pro *", PROCESS_NAME))
    return sorted(matches)[-1] if matches else None  # highest version name sorts last


def is_running() -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {PROCESS_NAME}", "/NH"],
            capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return PROCESS_NAME.lower() in out.lower()


def launch(exe: str, project: Optional[str] = None) -> None:
    """Start Premiere detached from this process tree.

    Going through `cmd /c start` leaves Premiere with a dead parent, so when Electron later kills the
    backend's process tree on exit it does NOT take Premiere (and the user's unsaved work) with it.
    """
    cmd = ["cmd", "/c", "start", "", exe] + ([project] if project else [])  # a project file as argument: Premiere opens straight into it
    subprocess.Popen(cmd, creationflags=NO_WINDOW, close_fds=True)
