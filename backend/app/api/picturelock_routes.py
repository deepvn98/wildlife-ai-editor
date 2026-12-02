"""Picture Lock endpoints. They read Premiere through the existing bridge and write only inside the project folder."""
from typing import Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel

router = APIRouter(prefix="/api/v1/projects/{project_id}/picture-lock")


class RelockRequest(BaseModel):
    allow_target_change: bool = False


def _svc(request: Request):
    return request.app.state.picture_lock


@router.get("")
def picture_lock_status(project_id: str, request: Request):
    """The stored state only (no Premiere access, no polling of Premiere)."""
    return _svc(request).status(project_id)


@router.post("/lock")
async def picture_lock_lock(project_id: str, request: Request):
    return await _svc(request).lock(project_id)


@router.post("/check")
async def picture_lock_check(project_id: str, request: Request):
    return await _svc(request).check(project_id)


@router.post("/relock")
async def picture_lock_relock(project_id: str, request: Request, body: Optional[RelockRequest] = None):
    return await _svc(request).relock(project_id, bool(body and body.allow_target_change))
