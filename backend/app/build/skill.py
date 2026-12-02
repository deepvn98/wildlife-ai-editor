"""The Wildlife Documentary Editor skill that ships inside the app (skills/wildlife-documentary-editor)."""
import os
import re
from pathlib import Path

from app.schemas.models import SkillInfo

SKILL_DIRNAME = "wildlife-documentary-editor"
VISUAL_SKILL_DIRNAME = "wildlife-visual-sequence-planner"


def skill_dir() -> Path:
    override = os.environ.get("WAE_SKILL_DIR")
    if override:
        return Path(override)
    # backend/app/build/skill.py -> <app root>/skills/wildlife-documentary-editor
    return Path(__file__).resolve().parents[3] / "skills" / SKILL_DIRNAME


def visual_skill_dir() -> Path:
    override = os.environ.get("WAE_VISUAL_SKILL_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / "skills" / VISUAL_SKILL_DIRNAME


def skill_info() -> SkillInfo:
    d = skill_dir()
    md = d / "SKILL.md"
    if not md.is_file():
        return SkillInfo(found=False, path=str(d))
    text = md.read_text(encoding="utf-8", errors="replace")
    front = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    meta = {}
    if front:
        for line in front.group(1).splitlines():
            m = re.match(r"^(name|version):\s*(.+?)\s*$", line)
            if m:
                meta[m.group(1)] = m.group(2)
    return SkillInfo(found=True, name=meta.get("name"), version=meta.get("version"), path=str(d))
