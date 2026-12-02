from typing import Any

from fastapi import APIRouter, Request

from app.schemas.models import BuildPreflight, PartTranscriptStatus, PipelineStatus, RunRequest, TaskInfo, TranscribeRequest

router = APIRouter(prefix="/api/v1/projects/{project_id}/build")
tasks_router = APIRouter(prefix="/api/v1/tasks")


# Sync handlers: they run in the thread pool because they call ffprobe, walk footage folders and read artifacts.
@router.get("/preflight", response_model=BuildPreflight)
def preflight(project_id: str, request: Request):
    return request.app.state.preflight.run(project_id)


@router.get("/transcripts", response_model=list[PartTranscriptStatus])
def transcripts(project_id: str, request: Request):
    return request.app.state.transcripts.statuses(project_id)


@router.post("/transcribe", response_model=TaskInfo)
def transcribe(project_id: str, request: Request, body: TranscribeRequest | None = None):
    """Starts (or returns the already running) transcription job for every part."""
    job = request.app.state.transcripts.start(project_id, force=bool(body and body.force))
    return job.info()


@router.get("/parts/{part_id}/transcript")
def part_transcript(project_id: str, part_id: str, request: Request) -> Any:
    return request.app.state.transcripts.read_part(project_id, part_id)


# ---- the editing pipeline ----
@router.get("/pipeline", response_model=PipelineStatus)
def pipeline_status(project_id: str, request: Request):
    return request.app.state.pipeline.status(project_id)


@router.post("/run", response_model=TaskInfo)
def run_pipeline(project_id: str, request: Request, body: RunRequest | None = None):
    """Runs every stage that is not up to date, in order, stopping at the first failure. Safe to call again to continue."""
    return request.app.state.pipeline.run(project_id, force_stage=body.force_stage if body else None).info()


@router.get("/stages/{stage}/output")
def stage_output(project_id: str, stage: str, request: Request) -> Any:
    return request.app.state.pipeline.stage_output(project_id, stage)


# ---- background tasks ----
@tasks_router.get("/{task_id}", response_model=TaskInfo)
def get_task(task_id: str, request: Request):
    return request.app.state.jobs.get(task_id).info()


@tasks_router.post("/{task_id}/cancel", response_model=TaskInfo)
def cancel_task(task_id: str, request: Request):
    return request.app.state.jobs.cancel(task_id).info()
