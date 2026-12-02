"""Auto SFX endpoints. Analysis and planning run locally in a background job; writing to Premiere goes through the existing bridge and only after the Picture Lock verifies."""
from typing import Optional

from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.core.errors import AppError
from app.schemas.models import TaskInfo

router = APIRouter(prefix="/api/v1/projects/{project_id}/sfx")
settings_router = APIRouter(prefix="/api/v1/sfx")


class SfxSettings(BaseModel):
    library_path: Optional[str] = None
    analysis_python: Optional[str] = None
    yolo_weights: Optional[str] = None
    voice_gain_db: Optional[float] = None


def _svc(request: Request):
    return request.app.state.sfx


@router.get("")
def sfx_status(project_id: str, request: Request):
    """The stored state only (no Premiere access)."""
    return _svc(request).status(project_id)


@router.post("/analyse", response_model=TaskInfo)
async def sfx_analyse(project_id: str, request: Request):
    """Verifies the Picture Lock, then analyses the footage and plans the SFX + Ambience in a background job."""
    job = await _svc(request).start_analysis(project_id)
    return job.info()


@router.post("/narration-tags", response_model=TaskInfo)
async def sfx_narration_tags(project_id: str, request: Request, force: bool = False):
    """Labels the narration of the saved beats for the Sound Designer (Claude, one call per part that needs it). Does not re-run Step 3 and does not touch the pipeline state."""
    job = await _svc(request).start_tagging(project_id, request.app.state.build_services, force=force)
    return job.info()


@router.post("/apply")
async def sfx_apply(project_id: str, request: Request):
    return await _svc(request).apply(project_id)


@router.post("/remove")
async def sfx_remove(project_id: str, request: Request):
    return await _svc(request).remove(project_id)


@settings_router.get("/settings")
def get_settings(request: Request):
    p = _svc(request).paths()
    return {"library_path": str(p.library) if p.library else None, "analysis_python": str(p.analysis_python) if p.analysis_python else None,
            "yolo_weights": str(p.yolo_weights) if p.yolo_weights else None, "problems": p.problems, "voice_gain_db": p.voice_gain_db}


@settings_router.put("/settings")
def put_settings(body: SfxSettings, request: Request):
    from app.ai import machine_settings
    if body.library_path and not Path(body.library_path).is_dir():
        raise AppError("folder_not_found", "The SFX folder does not exist.", 400)
    changes = {k: (v if k == "voice_gain_db" else (v or None)) for k, v in body.model_dump(exclude_unset=True).items()}      # 0.0 dB is a real value, null switches the narration level off
    machine_settings.update_sfx(**changes)
    return get_settings(request)
