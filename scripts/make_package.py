"""Builds the portable package of Wildlife AI Editor: a zip with the app source, the Premiere panel and the one-time Setup (no installer toolchain, no binaries).
Left out on purpose: backend/.venv, node_modules, dist (all rebuilt by Setup), test scratch, logs, caches, every backup folder, and anything of the
machine or the user (workspace, projects, settings, keys: the app keeps those outside this folder).
Run:  backend\\.venv\\Scripts\\python.exe scripts\\make_package.py [output_dir]"""
import hashlib
import json
import sys
import zipfile
from datetime import date
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
PANEL = APP.parent / "anm-premiere-panel"
SKIP_DIRS = {"node_modules", ".venv", "dist", "__pycache__", ".pytest_cache", "probe_out", ".git", ".vscode"}
SKIP_FILES = {"start.log"}
SKIP_SUFFIX = {".pyc", ".tmp", ".log"}
EXTRA = {"Setup.ps1": APP / "scripts" / "Setup.ps1", "Setup.bat": APP / "scripts" / "Setup.bat", "HUONG_DAN_CAI_DAT.md": APP / "scripts" / "HUONG_DAN_CAI_DAT.md"}


def files(base: Path):
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base)
        if p.is_dir() or any(part in SKIP_DIRS or part.startswith(("skills-backup", "_backup")) for part in rel.parts) or p.name in SKIP_FILES or p.suffix in SKIP_SUFFIX:
            continue
        yield p, rel


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else APP.parent / "release"
    out_dir.mkdir(parents=True, exist_ok=True)
    version = json.loads((APP / "package.json").read_text(encoding="utf-8"))["version"]
    name = f"WildlifeAIEditor_{version}_{date.today().isoformat()}"
    target = out_dir / f"{name}.zip"
    manifest = []
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for base, prefix in ((APP, f"{name}/wildlife-ai-editor"), (PANEL, f"{name}/anm-premiere-panel")):
            for p, rel in files(base):
                arc = f"{prefix}/{rel.as_posix()}"
                z.write(p, arc)
                manifest.append((arc, hashlib.sha256(p.read_bytes()).hexdigest()[:16]))
        for arc, p in EXTRA.items():
            z.write(p, f"{name}/{arc}")
            manifest.append((f"{name}/{arc}", hashlib.sha256(p.read_bytes()).hexdigest()[:16]))
        z.writestr(f"{name}/MANIFEST.txt", f"Wildlife AI Editor {version} built {date.today().isoformat()}\n{len(manifest)} files\n\n" + "\n".join(f"{h}  {a}" for a, h in manifest))
    print(f"{target}  ({target.stat().st_size / 1e6:.1f} MB, {len(manifest)} files)")


if __name__ == "__main__":
    main()
