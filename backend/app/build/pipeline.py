"""The editing pipeline: twelve ordered stages, each saving its result to files so it can be reused.

Rules (agreed with the user):
  * A stage that finishes saves its data; it is reused until its inputs change.
  * A stage that fails stops the whole run right there. Later stages do not start (they stay pending) until the
    failed stage is run again and succeeds; the run then continues automatically to the end.
  * Redoing a finished stage makes only the stages that depend on its *changed* output stale, and the run continues.
  * State lives in files (`pipeline.json` is only an index), so closing the app loses nothing; a stage that was
    running when the app closed shows as `interrupted` with a retry button instead of a fake "done".
"""
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.build.jobs import Job, JobCancelled, JobContext, JobManager
from app.build.store import Paths, fingerprint, read_optional
from app.core.errors import AppError
from app.schemas.models import PipelineStage, PipelineStatus, StageError
from app.storage.file_storage import write_json_atomic

log = logging.getLogger("wae.pipeline")

ORDER = ["transcribe", "story_map", "pacing_pass_a", "footage_index", "pacing_pass_b", "voice_timeline", "action_sequence", "visual_plan", "sequence_review", "validate", "review", "execute"]

# Steps that call Claude (the plan page shows which model and effort each one uses).
CLAUDE_STAGES = ["story_map", "pacing_pass_a", "footage_index", "pacing_pass_b", "action_sequence", "visual_plan", "sequence_review"]

# Data dependencies. A stage is fresh only while every stage it reads from is fresh and unchanged.
# (footage_index reads only the footage, so redoing the story or the pauses never re-analyses footage.)
DEPS: dict[str, list[str]] = {
    "transcribe": [],
    "story_map": ["transcribe"],
    "pacing_pass_a": ["story_map"],
    "footage_index": [],
    "pacing_pass_b": ["pacing_pass_a", "footage_index"],
    "voice_timeline": ["pacing_pass_b"],
    "action_sequence": ["voice_timeline", "story_map", "footage_index"],
    "visual_plan": ["voice_timeline", "story_map", "footage_index", "action_sequence"],
    "sequence_review": ["visual_plan", "action_sequence"],
    "validate": ["visual_plan", "sequence_review"],
    "review": ["validate"],
    "execute": ["review"],
}

# Capabilities a stage needs in order to *run* (a finished stage stays done even if a tool disappears later).
NEEDS: dict[str, list[str]] = {
    "transcribe": ["asr", "ffmpeg"],
    "story_map": ["claude"],
    "pacing_pass_a": ["claude"],
    "footage_index": ["ffmpeg", "ffprobe", "claude"],
    "pacing_pass_b": ["claude"],
    "voice_timeline": ["ffmpeg", "ffprobe"],
    "action_sequence": ["claude"],
    "visual_plan": ["claude"],
    "sequence_review": ["claude"],
    "validate": [],
    "review": [],
    "execute": [],  # Premiere is started on demand
}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _duration(started: Optional[str], finished: Optional[str]) -> Optional[float]:
    """Seconds from the start of a step's last attempt to its end. A finished_at older than started_at belongs to an earlier attempt (the step is running again): no duration then."""
    from datetime import datetime

    try:
        a = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
        b = datetime.fromisoformat(str(finished).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    s = (b - a).total_seconds()
    return round(s, 1) if s >= 0 else None


@dataclass
class StageOutcome:
    output_fp: str  # fingerprint of what the stage produced; dependents compare against it
    summary: dict


class BuildServices:
    """Everything a stage may use. Built once in main.py."""

    def __init__(self, projects, media, shared, transcripts, runner, bridge, linker, jobs, capabilities: Callable[[], dict[str, str]]) -> None:
        self.projects, self.media, self.shared, self.transcripts = projects, media, shared, transcripts
        self.runner, self.bridge, self.linker, self.jobs = runner, bridge, linker, jobs
        self.capabilities = capabilities
        self.loop = None  # the server's event loop; set at startup so worker threads can await Premiere

    def paths(self, project_id: str) -> Paths:
        return Paths(self.projects.project_dir(project_id))

    def run_async(self, coro, timeout: float):
        """Runs a coroutine on the server's event loop from a worker thread (the Premiere bridge lives there)."""
        import asyncio

        if self.loop is None:
            coro.close()
            raise AppError("server_not_ready", "The server event loop is not available.", 500)
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)


class StageCtx:
    """What a running stage sees: its project, services, and progress mapped into the stage's slice of the whole run."""

    def __init__(self, svc: BuildServices, project_id: str, stage: str, job: JobContext, base: float, span: float, force: bool) -> None:
        self.svc, self.project_id, self.stage, self.force = svc, project_id, stage, force
        self.paths = svc.paths(project_id)
        self._job, self._base, self._span = job, base, span

    def progress(self, fraction: float, message: Optional[str] = None, code: Optional[str] = None, params: Optional[dict] = None) -> None:
        self._job.progress(self._base + self._span * max(0.0, min(1.0, fraction)), message, code, {**(params or {}), "stage": self.stage} if message is not None else None)

    def check_cancel(self) -> None:
        self._job.check_cancel()


def _modules() -> dict[str, Any]:
    from app.build.stages import action, execute, footage, pacing, review, sequence_review, story, transcribe, validate, visual, voice

    return {
        "transcribe": transcribe, "story_map": story, "pacing_pass_a": pacing.PassA, "footage_index": footage, "pacing_pass_b": pacing.PassB,
        "voice_timeline": voice, "action_sequence": action, "visual_plan": visual, "sequence_review": sequence_review, "validate": validate, "review": review, "execute": execute,
    }


class Pipeline:
    def __init__(self, svc: BuildServices) -> None:
        self.svc = svc
        self._lock = threading.Lock()
        self._mods: Optional[dict[str, Any]] = None

    @property
    def mods(self) -> dict[str, Any]:
        if self._mods is None:
            self._mods = _modules()
        return self._mods

    # ------------------------------------------------------------------ state file
    def _load(self, project_id: str) -> dict:
        data = read_optional(self.svc.paths(project_id).pipeline) or {}
        data.setdefault("schema_version", 1)
        data.setdefault("project_id", project_id)
        data.setdefault("stages", {})
        return data

    def _update(self, project_id: str, stage: str, **fields: Any) -> None:
        with self._lock:
            data = self._load(project_id)
            data["stages"].setdefault(stage, {}).update(fields)
            data["updated_at"] = now_iso()
            write_json_atomic(self.svc.paths(project_id).pipeline, data)

    # ------------------------------------------------------------------ evaluation
    def evaluate(self, project_id: str) -> list[PipelineStage]:
        data = self._load(project_id)
        caps = self.svc.capabilities()
        active = self.svc.jobs.active_job(f"pipeline:{project_id}") is not None
        outputs: dict[str, Optional[str]] = {}
        views: list[PipelineStage] = []
        for sid in ORDER:
            mod = self.mods[sid]
            rec = data["stages"].get(sid) or {}
            dep_fps = {d: outputs.get(d) for d in DEPS[sid]}
            expected = fingerprint({"own": mod.own_input(self.svc, project_id), "deps": dep_fps}) if all(v is not None for v in dep_fps.values()) else None
            derived = mod.derived_output(self.svc, project_id) if hasattr(mod, "derived_output") else None

            state, error, detail = "pending", None, None
            if rec.get("state") == "running":
                state = "running" if active else "interrupted"
            elif derived is not None and rec.get("state") != "failed":
                state = "done"  # stage whose freshness is judged from its own artifacts (transcription)
                outputs[sid] = derived
            elif rec.get("state") == "failed":
                state = "failed"
                error = StageError(**rec["error"]) if rec.get("error") else None
            elif rec.get("state") == "done":
                if expected is not None and rec.get("input_fp") == expected:
                    state = "done"
                    outputs[sid] = rec.get("output_fp")
                else:
                    state = "stale"
            missing = [c for c in NEEDS[sid] if caps.get(c) == "blocked"]
            if missing and state in ("pending", "stale", "failed", "interrupted"):
                if state in ("pending", "stale"):
                    state, detail = "blocked", "Missing: " + ", ".join(missing)
                else:
                    detail = "Missing: " + ", ".join(missing)
            views.append(PipelineStage(
                id=sid, state=state, needs=NEEDS[sid], detail=detail, error=error, attempts=int(rec.get("attempts", 0)),
                started_at=rec.get("started_at"), finished_at=rec.get("finished_at"), duration_seconds=_duration(rec.get("started_at"), rec.get("finished_at")),
                has_output=bool(mod.has_output(self.svc, project_id)),
            ))
        return views

    def status(self, project_id: str) -> PipelineStatus:
        job = self.svc.jobs.active_job(f"pipeline:{project_id}")
        model, effort = self.svc.runner.config()
        efforts = {sid: self.svc.runner.config(sid)[1] for sid in CLAUDE_STAGES}
        return PipelineStatus(stages=self.evaluate(project_id), running_task=job.info() if job else None, claude_model=model, claude_effort=effort, claude_efforts=efforts)

    def stage_output(self, project_id: str, stage: str) -> dict:
        if stage not in ORDER:
            raise AppError("unknown_stage", "Unknown stage.", 404)
        return self.mods[stage].output(self.svc, project_id)

    # ------------------------------------------------------------------ running
    @staticmethod
    def check_climax_guide(status) -> None:
        """A milestone-2 project never silently falls back to the old behaviour: every part needs a climax description and/or a sentence range. Legacy projects are not asked."""
        if status.mode != "milestone2":
            return
        missing = [s.name for s in status.segments if not s.climax_provided]
        if missing:
            raise AppError("climax_guide_missing", "Every part needs a climax guide before building: describe the action, or choose the first and last voice sentence of the climax.", 422,
                           {"parts": missing})

    def run(self, project_id: str, force_stage: Optional[str] = None) -> Job:
        if force_stage is not None and force_stage not in ORDER:
            raise AppError("unknown_stage", "Unknown stage.", 404)
        status = self.svc.media.status(project_id)
        if not status.segments:
            raise AppError("no_parts", "The project has no parts to build.", 422)
        self.check_climax_guide(status)
        return self.svc.jobs.start("pipeline", project_id, lambda ctx: self._run(ctx, project_id, force_stage), key=f"pipeline:{project_id}")

    def _run(self, job: JobContext, project_id: str, force_stage: Optional[str]) -> dict:
        n = len(ORDER)
        forced = {force_stage} if force_stage else set()
        self.svc.capabilities(0.0)  # a run must see what is linked/installed right now, not a cached answer
        for i, sid in enumerate(ORDER):
            job.check_cancel()
            view = next(v for v in self.evaluate(project_id) if v.id == sid)
            if sid not in forced and view.state == "done":
                job.progress((i + 1) / n, f"Stage {sid}: reusing saved result", "stage_reused", {"stage": sid, "n": i + 1, "total": n})
                continue
            if view.state == "blocked":
                err = AppError("capability_missing", view.detail or "A required tool is missing.", 409, {"needs": view.needs})
                self._fail(project_id, sid, err)
                raise err
            expected = self._expected_fp(project_id, sid)
            prev = self._load(project_id)["stages"].get(sid, {})
            self._update(project_id, sid, state="running", attempts=int(prev.get("attempts", 0)) + 1, started_at=now_iso(), error=None)
            job.progress(i / n, f"Stage {sid}", "stage_start", {"stage": sid, "n": i + 1, "total": n})
            ctx = StageCtx(self.svc, project_id, sid, job, i / n, 1 / n, force=sid in forced)
            try:
                outcome: StageOutcome = self.mods[sid].run(ctx)
            except JobCancelled:
                self._update(project_id, sid, state="interrupted", finished_at=now_iso())
                raise
            except AppError as e:
                self._fail(project_id, sid, e)
                raise
            except Exception as e:  # noqa: BLE001 - a bug in one stage must surface as a retryable failure, not a crash
                log.exception("Stage %s crashed", sid)
                err = AppError("stage_crashed", f"Unexpected error in this step: {e}", 500)
                self._fail(project_id, sid, err)
                raise err from e
            self._update(
                project_id, sid, state="done", input_fp=expected, output_fp=outcome.output_fp, finished_at=now_iso(), error=None,
                summary=outcome.summary,
            )
            forced.discard(sid)
        return {"completed": True}

    def _expected_fp(self, project_id: str, sid: str) -> str:
        data = self._load(project_id)
        # dependency outputs as they are now (all upstream stages are done or just finished when we get here)
        fps = {}
        for d in DEPS[sid]:
            derived = self.mods[d].derived_output(self.svc, project_id) if hasattr(self.mods[d], "derived_output") else None
            fps[d] = derived if derived is not None else data["stages"].get(d, {}).get("output_fp")
        return fingerprint({"own": self.mods[sid].own_input(self.svc, project_id), "deps": fps})

    def _fail(self, project_id: str, sid: str, err: AppError) -> None:
        self._update(project_id, sid, state="failed", finished_at=now_iso(), error={"code": err.code, "message": err.message, "details": err.details})
