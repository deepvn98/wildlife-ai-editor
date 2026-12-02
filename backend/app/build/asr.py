"""Speech-to-text engine (faster-whisper) and its model cache.

The model is large (~1.5 GB) so it lives in a per-machine folder (never in a workspace, which may be synced
or copied) and is downloaded once, the first time a transcription is requested.
"""
import os
import threading
from importlib.util import find_spec
from pathlib import Path
from typing import Callable, Optional

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # Windows without symlink rights still works, just uses more disk

MODEL_NAME = "medium.en"  # English narration. Chosen with the user; larger/multilingual models are a later option.
MODEL_CACHE_DIRNAME = "models--Systran--faster-whisper-medium.en"
APPROX_MODEL_BYTES = 1_530_000_000

Progress = Callable[..., None]  # progress(fraction, english_message, code, params)


def models_dir() -> Path:
    override = os.environ.get("WAE_MODELS_DIR")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "WildlifeAIEditor" / "models"


def engine_installed() -> bool:
    return find_spec("faster_whisper") is not None


def model_snapshot() -> Optional[Path]:
    snapshots = models_dir() / MODEL_CACHE_DIRNAME / "snapshots"
    if snapshots.is_dir():
        for d in snapshots.iterdir():
            if (d / "model.bin").is_file():
                return d
    return None


def model_downloaded() -> bool:
    return model_snapshot() is not None


def _dir_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def download_model(progress: Optional[Progress] = None) -> Path:
    from faster_whisper.utils import download_model as hf_download

    done = threading.Event()
    target = models_dir() / MODEL_CACHE_DIRNAME

    def watch() -> None:  # the download call itself reports nothing, so watch the folder grow
        while not done.wait(1.0):
            size = _dir_size(target)
            if progress:
                progress(
                    min(size / APPROX_MODEL_BYTES, 0.99),
                    f"Downloading the speech model {MODEL_NAME} (first run only): {size / 1e6:.0f} of ~{APPROX_MODEL_BYTES / 1e6:.0f} MB",
                    "downloading_model", {"mb": int(size / 1e6), "total_mb": int(APPROX_MODEL_BYTES / 1e6)},
                )

    threading.Thread(target=watch, daemon=True).start()
    try:
        return Path(hf_download(MODEL_NAME, cache_dir=str(models_dir())))
    finally:
        done.set()


class Engine:
    """Thin wrapper so the rest of the app depends on a tiny interface (easy to replace or fake in tests)."""

    def __init__(self, model_path: Path, device: str, compute_type: str) -> None:
        import faster_whisper
        from faster_whisper import WhisperModel

        self.device, self.compute_type = device, compute_type
        self._version = faster_whisper.__version__
        self._model = WhisperModel(str(model_path), device=device, compute_type=compute_type)

    def transcribe(self, path: str, language: str = "en"):
        # Word timestamps are required. VAD filtering stays off so no narration is ever dropped silently, and
        # conditioning on previous text stays off to avoid the repetition loops it can cause on long files.
        return self._model.transcribe(
            path, language=language, beam_size=5, word_timestamps=True, vad_filter=False, condition_on_previous_text=False,
        )

    def provenance(self) -> dict:
        return {
            "engine": "faster-whisper", "version": self._version, "model": MODEL_NAME, "device": self.device,
            "compute_type": self.compute_type, "options": {"beam_size": 5, "word_timestamps": True, "vad_filter": False, "condition_on_previous_text": False},
        }


_engine: Optional[Engine] = None
_lock = threading.Lock()


def get_engine(progress: Optional[Progress] = None) -> Engine:
    global _engine
    with _lock:
        if _engine is None:
            if not model_downloaded():
                download_model(progress)
            snapshot = model_snapshot()
            if snapshot is None:
                raise RuntimeError("The speech model is not available after download.")
            if progress:
                progress(0.0, "Loading the speech model…", "loading_model", {})
            device = os.environ.get("WAE_ASR_DEVICE", "cpu")
            _engine = Engine(snapshot, device, "int8_float16" if device == "cuda" else "int8")
        return _engine
