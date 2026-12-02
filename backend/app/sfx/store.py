"""Files of the Sound Designer inside one project folder: <project>/sfx/ ... Everything is plain JSON; nothing here talks to Premiere."""
import json
from pathlib import Path
from typing import Optional

from app.storage.file_storage import read_json, write_json_atomic


class SfxStore:
    def __init__(self, project_dir: Path):
        self.root = Path(project_dir) / "sfx"

    @property
    def analysis_dir(self) -> Path:
        return self.root / "analysis"

    @property
    def work_dir(self) -> Path:
        return self.root / "work"

    def plan_versions(self) -> list[int]:
        d = self.root / "plans"
        return sorted(int(p.stem.split("_v")[1]) for p in d.glob("plan_v*.json")) if d.exists() else []

    def save_plan(self, doc: dict) -> int:
        n = (self.plan_versions() or [0])[-1] + 1
        doc = {**doc, "plan_version": n}
        write_json_atomic(self.root / "plans" / f"plan_v{n:04d}.json", doc)
        write_json_atomic(self.root / "current_plan.json", {"plan_version": n})
        return n

    def load_plan(self, version: Optional[int] = None) -> Optional[dict]:
        if version is None:
            try:
                version = int(read_json(self.root / "current_plan.json")["plan_version"])
            except (FileNotFoundError, KeyError, ValueError):
                return None
        try:
            return read_json(self.root / "plans" / f"plan_v{version:04d}.json")
        except FileNotFoundError:
            return None

    def save_applied(self, doc: dict) -> None:
        write_json_atomic(self.root / "applied.json", doc)

    def load_applied(self) -> Optional[dict]:
        try:
            return read_json(self.root / "applied.json")
        except FileNotFoundError:
            return None

    def clear_applied(self) -> None:
        f = self.root / "applied.json"
        if f.exists():
            f.unlink()

    def log(self, entry: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / "attempts.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
