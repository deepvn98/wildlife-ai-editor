"""Synthetic test media (ffmpeg). Video has no audio track so no linked audio lands on the timeline unexpectedly."""
import shutil
import subprocess
from pathlib import Path

FILES = {
    "stock_a": ("stock_a.mp4", ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=40", "-an"]),
    "stock_b": ("stock_b.mp4", ["-f", "lavfi", "-i", "smptebars=size=1280x720:rate=25:duration=40", "-an"]),
    "target": ("target.mp4", ["-f", "lavfi", "-i", "mandelbrot=size=1280x720:rate=25", "-t", "30", "-an"]),
    "dup": ("dup.mp4", ["-f", "lavfi", "-i", "gradients=size=1280x720:rate=25", "-t", "30", "-an"]),
    "split": ("split.mp4", ["-f", "lavfi", "-i", "cellauto=size=1280x720:rate=25", "-t", "30", "-an"]),
    "voice": ("voice.wav", ["-f", "lavfi", "-i", "sine=frequency=220:duration=30"]),
    "music": ("music.wav", ["-f", "lavfi", "-i", "sine=frequency=330:duration=30"]),
    "sfx": ("sfx.wav", ["-f", "lavfi", "-i", "sine=frequency=880:duration=1"]),
}


def make_media(folder: Path) -> dict[str, str]:
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg not found on PATH (needed to generate the synthetic test media)")
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for key, (name, args) in FILES.items():
        p = folder / name
        if not p.exists():
            cmd = [ff, "-y", "-v", "error", *args]
            if name.endswith(".mp4"):
                cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
            cmd.append(str(p))
            subprocess.run(cmd, check=True, timeout=180)
        out[key] = str(p).replace("\\", "/")
    return out


# The probe layout (seconds). `tag` names a clip in the report. c04 and c06 are TWINS: same file, same source In/Out.
LAYOUT = [
    {"tag": "c01", "media": "stock_a", "in": 0.0, "out": 4.0, "at": 0.0, "track": 0},
    {"tag": "c02", "media": "stock_b", "in": 0.0, "out": 4.0, "at": 4.0, "track": 0},
    {"tag": "T", "media": "target", "in": 10.0, "out": 14.0, "at": 8.0, "track": 0},
    {"tag": "twin1", "media": "stock_a", "in": 5.0, "out": 8.0, "at": 12.0, "track": 0},
    {"tag": "c05", "media": "stock_b", "in": 0.0, "out": 3.0, "at": 15.0, "track": 0},
    {"tag": "twin2", "media": "stock_a", "in": 5.0, "out": 8.0, "at": 18.0, "track": 0},
    {"tag": "c07", "media": "stock_b", "in": 20.0, "out": 24.0, "at": 21.0, "track": 0},
    {"tag": "D", "media": "dup", "in": 0.0, "out": 4.0, "at": 32.0, "track": 0},
    {"tag": "SP", "media": "split", "in": 0.0, "out": 4.0, "at": 38.0, "track": 0},
    {"tag": "v2a", "media": "stock_b", "in": 30.0, "out": 33.0, "at": 2.0, "track": 1},
]
