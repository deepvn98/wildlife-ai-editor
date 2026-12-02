"""Where the Sound Designer finds its inputs. Nothing is searched outside the places listed here, and a missing piece is reported by name (never silently replaced)."""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from app.core.config import bootstrap_dir

WORKER = Path(__file__).resolve().parent / "vision" / "worker.py"


def sfx_data_dir() -> Path:
    """Per-machine files of the Sound Designer (library index cache, the user's override files, stats cache): next to the bootstrap file, never in the workspace or the SFX folder."""
    return bootstrap_dir() / "sfx"


# The ambience classification decided for the shared SFX library (which files are beds for day / night, season, habitat). Without it the file names alone give no usable bed for the usual layers,
# so a new machine would get NO ambience at all: it ships with the app.
DEFAULT_AMBIENCE_OVERRIDES = Path(__file__).with_name("data") / "ambience_overrides.json"


def ambience_overrides_file(machine_dir: Path) -> Path:
    """The machine's own ambience_overrides.json when it has one, else the shipped classification."""
    own = machine_dir / "ambience_overrides.json"
    return own if own.is_file() else DEFAULT_AMBIENCE_OVERRIDES


@dataclass
class SfxPaths:
    library: Optional[Path]
    analysis_python: Optional[Path]
    yolo_weights: Optional[Path]
    ambience_overrides: Path
    footstep_overrides: Path
    library_cache: Path
    stats_cache: Path
    problems: list[dict]
    voice_gain_db: Optional[float] = 10.0


def _first_existing(cands: list[Optional[Path]]) -> Optional[Path]:
    for c in cands:
        if c and Path(c).exists():
            return Path(c)
    return None


def resolve(settings: Optional[dict[str, Any]] = None, load: Optional[Callable[[], dict]] = None) -> SfxPaths:
    if settings is None:
        from app.ai import machine_settings
        settings = (load or machine_settings.load)().get("sfx", {})
    d = sfx_data_dir()
    problems: list[dict] = []
    lib = Path(settings["library_path"]) if settings.get("library_path") else None
    if lib is None or not lib.is_dir():
        problems.append({"code": "sfx_library_missing", "message": "The SFX folder is not set or does not exist."})
        lib = None
    env_py = os.environ.get("WAE_SFX_PYTHON")
    py = _first_existing([Path(settings["analysis_python"]) if settings.get("analysis_python") else None, Path(env_py) if env_py else None, d / "env" / "Scripts" / "python.exe", d / "env" / "bin" / "python"])
    if py is None:
        problems.append({"code": "analysis_env_missing", "message": "The local analysis environment (python with torch, ultralytics, transformers) was not found."})
    yolo = _first_existing([Path(settings["yolo_weights"]) if settings.get("yolo_weights") else None, (py.parent.parent.parent / "yolov8s.pt") if py else None, d / "yolov8s.pt"])
    if yolo is None:
        problems.append({"code": "yolo_weights_missing", "message": "yolov8s.pt was not found."})
    return SfxPaths(lib, py, yolo, ambience_overrides_file(d), d / "sfx_overrides.json", d / "library_index.json", d / "bed_stats_cache.json", problems, settings.get("voice_gain_db", 10.0))
