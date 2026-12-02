"""Helpers shared by the stages: part lists, transcripts, build settings, and prompt assembly."""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from app.build.skill import skill_dir, visual_skill_dir
from app.ai.claude_runner import ClaudeResult
from app.build.store import Paths, fingerprint, read_optional
from app.core.errors import AppError

SKILL_VERSION_FALLBACK = "unknown"
DEFAULT_BUILD = {
    "sentence_gap_seconds": 5.5,  # the user's rule: two consecutive sentences are 5.5 s apart (grouped supporting sentences excepted)
    "inter_part_gap_seconds": 0.0,
    "action_hold_max_seconds": 30.0,  # the LIMIT of a gap that carries real action (never its default); configurable per project, at least 30 s by default
    "timeline_fps": 24.0,  # used only when the footage reports no frame rate
    "frame_tolerance": 1.0,  # frames: how far a final timestamp may be from the frame grid
    "min_hold_extension_seconds": 1.0,
}


@dataclass
class Part:
    index: int
    part_id: str
    name: str
    voice_path: Optional[str]
    footage_folder: str
    mode: str = "legacy"  # "milestone2": footage comes from labelled Own / Stock sources
    sources: list = field(default_factory=list)  # [FootageSource] (milestone 2)
    climax: Any = None  # ClimaxGuide (milestone 2)


def parts(svc, project_id: str) -> list[Part]:
    from app.schemas.models import FootageSource

    status = svc.media.status(project_id)
    out = []
    for i, s in enumerate(status.segments):
        sources = [FootageSource(source_id=x.source_id, path=x.path.path, kind=x.kind, overrides=x.overrides) for x in s.sources]
        out.append(Part(index=i, part_id=s.segment_id, name=s.name, voice_path=s.voice_over.path if s.voice_over else None, footage_folder=s.footage_folder.path,
                        mode=status.mode, sources=sources, climax=s.climax))
    return out


def is_milestone2(svc, project_id: str) -> bool:
    return svc.media.status(project_id).mode == "milestone2"


def climax_span(svc, project_id: str, part: Part) -> Optional[tuple[int, int]]:
    """(first, last) sentence number of the climax of a part, or None while there is none the picture plan may use. The two sentences the user copied are matched
    exactly against the transcript every time (so a changed voice is never read with an old range); raises when they are not found, ambiguous or in the wrong order."""
    from app.build.sentences import sentence_list
    from app.media import sources as src

    c = part.climax
    if c is None:
        return None
    if src.has_texts(c):
        sentences = sentence_list(svc.paths(project_id), part.part_id)
        return src.resolve_texts(c.from_text, c.to_text, sentences, part.name) if sentences else None
    if c.from_sentence is not None and c.to_sentence is not None and (c.range_source == "user" or c.range_confirmed):
        return c.from_sentence, c.to_sentence
    return None


def climax_basis(svc, project_id: str) -> Optional[list]:
    """What the steps that build on the climax depend on: the description, the range as it stands on the CURRENT transcript, and that transcript. Milestone 2 only
    (older projects keep the fingerprints they always had)."""
    if not is_milestone2(svc, project_id):
        return None
    from app.build.sentences import sentence_list
    from app.build.store import fingerprint
    from app.media import sources as src

    out = []
    for p in parts(svc, project_id):
        sl = sentence_list(svc.paths(project_id), p.part_id)
        try:
            span, err = climax_span(svc, project_id, p), None
        except AppError as e:
            span, err = None, e.code
        out.append([p.part_id, src.description_fingerprint(p.climax.description), list(span) if span else None, err,
                    fingerprint([[s["n"], s["text"], round(s["start_seconds"], 2), round(s["end_seconds"], 2)] for s in sl]) if sl else None])
    return out


def build_settings(svc, project_id: str) -> dict[str, float]:
    saved = (read_optional(svc.projects.project_dir(project_id) / "settings.json") or {}).get("build", {})
    return {**DEFAULT_BUILD, **{k: v for k, v in saved.items() if k in DEFAULT_BUILD}}


def reject_duplicate_parts(data: dict) -> None:
    """Every schema asks for ONE entry per part. A second entry with the same part_id would silently replace the first when the answer becomes a dict, and the
    first one's content would be lost. Refuse it: the runner sends this message back to Claude and asks again."""
    ids = [p.get("part_id") for p in data.get("parts", [])]
    dup = sorted({i for i in ids if ids.count(i) > 1}, key=str)
    if dup:
        raise ValueError(f"The part(s) {dup} appear more than once in `parts` ({len(ids)} entries for {len(set(ids))} part(s)). Return exactly ONE entry per part_id and put "
                         "everything for that part (all its beats, boundaries or sequences) inside that single entry.")


def require_json(path: Path, what: str) -> Any:
    data = read_optional(path)
    if data is None:
        raise AppError("missing_input", f"The saved {what} is missing. Run the earlier step again.", 409, {"file": str(path)})
    return data


def transcript(paths: Paths, part_id: str) -> dict:
    return require_json(paths.transcript(part_id), "transcript")


def alignment(paths: Paths, part_id: str) -> dict:
    return require_json(paths.alignment(part_id), "audio alignment")


def provenance(svc, stage: str, prompt_version: str, calls: list) -> dict:
    model, effort = svc.runner.config(stage)
    return {
        "stage": stage, "model": model, "effort": effort, "prompt_version": prompt_version, "skill": "wildlife-documentary-editor",
        "claude_calls": [{"attempts": c.attempts, "elapsed_ms": c.elapsed_ms, "cost_usd": c.cost_usd} for c in calls],
    }


def skill_text(*reference_files: str, visual: bool = False) -> str:
    """The skill text a stage needs, read from the skill folders shipped with the app.

    Normal stages get the documentary-editor SKILL.md plus the references they name. Picture stages (`visual=True`) get the
    visual-sequence-planner SKILL.md instead; a reference written `visual:references/x.md` comes from that skill, any other
    from the documentary-editor skill.
    """
    root, vroot = skill_dir(), visual_skill_dir()
    names = ["visual:SKILL.md" if visual else "SKILL.md", *reference_files]
    chunks = []
    for name in names:
        base, rel = (vroot, name[len("visual:"):]) if name.startswith("visual:") else (root, name)
        f = base / rel
        if f.is_file():
            chunks.append(f"--- {name} ---\n{f.read_text(encoding='utf-8', errors='replace').strip()}")
        elif name.startswith("visual:"):
            raise AppError("skill_missing", f"The visual sequence skill file {rel} is missing from the app ({vroot}).", 500)
    return "\n\n".join(chunks)


def _part_cache_file(paths: Paths, stage: str, part_id: str) -> Path:
    return paths.ai_calls.parent / "part_cache" / f"{stage}_{part_id}.json"


def call_cached(svc, paths: Paths, stage: str, part_id: str, prompt: str, schema: dict, validate, timeout: float) -> tuple[ClaudeResult, bool]:
    """One Claude call for ONE part. The accepted answer is saved under the exact prompt it was given for, so when a later part fails and the step is run again, the parts
    that already succeeded are read from disk instead of asked again. A saved answer is used only if the prompt (skill, task and input), the model and the effort are
    identical and it still passes the same validation. Returns (result, came_from_cache)."""
    from app.storage.file_storage import write_json_atomic

    model, effort = svc.runner.config(stage)
    key = fingerprint([stage, model, effort, prompt])
    f = _part_cache_file(paths, stage, part_id)
    saved = read_optional(f)
    if isinstance(saved, dict) and saved.get("key") == key and isinstance(saved.get("data"), dict):
        try:
            validate(saved["data"])
            return ClaudeResult(data=saved["data"], model=model, effort=effort, elapsed_ms=0, cost_usd=0.0, attempts=0), True
        except (ValueError, KeyError, TypeError):
            pass
    res = svc.runner.call(stage=stage, prompt=prompt, schema=schema, validate=validate, log_dir=paths.ai_calls, timeout=timeout)
    f.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(f, {"key": key, "data": res.data, "model": res.model, "effort": res.effort, "cost_usd": res.cost_usd, "attempts": res.attempts})
    return res, False


def clear_part_cache(paths: Paths, stage: str) -> None:
    """The step finished: the saved per-part answers have done their job (a deliberate re-run must ask Claude again)."""
    d = paths.ai_calls.parent / "part_cache"
    if d.is_dir():
        for f in d.glob(f"{stage}_*.json"):
            try:
                f.unlink()
            except OSError:
                pass


def make_prompt(stage: str, task: str, input_obj: dict, *references: str, visual: bool = False) -> str:
    """Every stage prompt has the same shape; the INPUT block is machine-readable on purpose."""
    return (
        f"### STAGE: {stage}\n"
        "You are the editorial brain of the Wildlife AI Editor, working under the skill below. "
        "Follow it exactly. Never invent facts, media, timestamps or animal identities; if the evidence is not there, say so.\n\n"
        f"### SKILL\n{skill_text(*references, visual=visual)}\n\n"
        f"### TASK\n{task.strip()}\n\n"
        "### INPUT_JSON\n```json\n" + json.dumps(input_obj, ensure_ascii=False, indent=1) + "\n```\n\n"
        "Return only the JSON object required by the schema."
    )


def clip_text(words: list[dict], start_id: str, end_id: str) -> str:
    on, out = False, []
    for w in words:
        if w["word_id"] == start_id:
            on = True
        if on:
            out.append(w["text"])
        if w["word_id"] == end_id:
            break
    return " ".join(out)


def _natural_key(name: str) -> tuple:
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", name.lower()) if t != "")


def clip_orders(clips: list[dict]) -> dict[str, dict]:
    """Footage files are often numbered in shooting order, so the natural sort of the file name is a weak hint of the
    order the clips may belong in. Returns {clip_id: {"file_name": ..., "story_order": 1-based rank}}."""
    named = [(Path(c.get("relpath") or c.get("path") or c["clip_id"]).name, c["clip_id"]) for c in clips]
    ranked = sorted(named, key=lambda x: _natural_key(x[0]))
    return {cid: {"file_name": name, "story_order": i + 1} for i, (name, cid) in enumerate(ranked)}
