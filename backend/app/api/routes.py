from fastapi import APIRouter, Request

from app.core.config import APP_VERSION
from app.schemas.models import (
    ComponentStatus,
    DialogKind,
    PathSuggestion,
    PremiereStatus,
    ProjectCreate,
    ProjectDetail,
    ClimaxSet,
    MediaModeSet,
    ProjectMediaStatus,
    ProjectPatch,
    ProjectSummary,
    SegmentAdd,
    SegmentReorder,
    SegmentVoice,
    SharedFolderAdd,
    SharedKind,
    SharedMediaStatus,
    SourceAdd,
    SourceKindSet,
    SourceOverrideSet,
    SystemStatus,
    WorkspaceInfo,
    WorkspaceSelect,
)

router = APIRouter(prefix="/api/v1")


def _ws(request: Request):
    return request.app.state.workspace


def _projects(request: Request):
    return request.app.state.projects


# ---- system ----
@router.get("/health")
def health():
    return {"status": "ok", "version": APP_VERSION}


@router.get("/system/status", response_model=SystemStatus)
def system_status(request: Request):
    ws = _ws(request).info()
    if not ws.configured:
        ws_status = ComponentStatus(state="not_configured")
    elif ws.valid:
        ws_status = ComponentStatus(state="online", detail=ws.path)
    else:
        ws_status = ComponentStatus(state="error", detail=ws.error)
    return SystemStatus(
        version=APP_VERSION,
        backend=ComponentStatus(state="online"),
        workspace=ws_status,
        # No integrations exist yet in Phase 1, so report the truth.
        claude=request.app.state.claude.cached(),
        premiere=_premiere_component(request),
    )


def _premiere_component(request: Request) -> ComponentStatus:
    bridge = request.app.state.bridge
    if not bridge.connected:
        return ComponentStatus(state="offline", detail="Open Premiere Pro with the ANM Video Assistant panel.")
    i = bridge.info
    return ComponentStatus(state="online", detail=f"{i.get('app') or 'Premiere Pro'} {i.get('version') or ''} - {i.get('project') or 'no project'}".strip())


# ---- premiere ----
@router.get("/premiere/status", response_model=PremiereStatus)
def premiere_status(request: Request):
    b = request.app.state.bridge
    i = b.info if b.connected else {}
    return PremiereStatus(connected=b.connected, app_version=i.get("version"), project_name=i.get("project"), sequence_name=i.get("sequence"))


@router.get("/premiere/project")
async def premiere_project(request: Request):
    """Live, read-only query answered by Premiere through the panel."""
    return await request.app.state.bridge.request("getProjectInfo")


# ---- workspace ----
@router.get("/workspace", response_model=WorkspaceInfo)
def get_workspace(request: Request):
    return _ws(request).info()


@router.post("/workspace/select", response_model=WorkspaceInfo)
def select_workspace(body: WorkspaceSelect, request: Request):
    return _ws(request).select(body.path)


@router.get("/workspace/validate", response_model=WorkspaceInfo)
def validate_workspace(request: Request):
    return _ws(request).info()


# ---- projects ----
@router.get("/projects", response_model=list[ProjectSummary])
def list_projects(request: Request):
    return _projects(request).list()


@router.post("/projects", response_model=ProjectDetail, status_code=201)
def create_project(body: ProjectCreate, request: Request):
    return _projects(request).create(body)


@router.get("/projects/{project_id}", response_model=ProjectDetail)
def get_project(project_id: str, request: Request):
    return _projects(request).get(project_id)


@router.patch("/projects/{project_id}", response_model=ProjectDetail)
def patch_project(project_id: str, body: ProjectPatch, request: Request):
    return _projects(request).update(project_id, body)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str, request: Request):
    _projects(request).delete(project_id)


# ---- save project ----
@router.post("/projects/{project_id}/save")
def save_project(project_id: str, request: Request):
    """Validate the inputs and save. Does not start or touch Premiere."""
    return request.app.state.linker.save_project(project_id)


# ---- Premiere project (create/open the .prproj) ----
@router.post("/projects/{project_id}/premiere/open")
async def open_in_premiere(project_id: str, request: Request):
    """Start Premiere if needed, then create/open this project's .prproj. Used by the build flow."""
    return await request.app.state.linker.save_and_open(project_id)


# ---- project parts (footage folder + voice-over) ----
def _media(request: Request):
    return request.app.state.media


@router.get("/projects/{project_id}/media", response_model=ProjectMediaStatus)
def get_media(project_id: str, request: Request):
    return _media(request).status(project_id)


@router.post("/projects/{project_id}/segments", response_model=ProjectMediaStatus)
def add_segment(project_id: str, body: SegmentAdd, request: Request):
    return _media(request).add_segment(project_id, body.footage_folder, body.voice_over, body.kind)


# ---- footage sources (Own / Stock), the climax guide and the milestone-2 mode ----
@router.post("/projects/{project_id}/segments/{segment_id}/sources", response_model=ProjectMediaStatus)
def add_source(project_id: str, segment_id: str, body: SourceAdd, request: Request):
    return _media(request).add_source(project_id, segment_id, body.path, body.kind)


@router.put("/projects/{project_id}/segments/{segment_id}/sources/{source_id}", response_model=ProjectMediaStatus)
def set_source_kind(project_id: str, segment_id: str, source_id: str, body: SourceKindSet, request: Request):
    return _media(request).set_source_kind(project_id, segment_id, source_id, body.kind)


@router.delete("/projects/{project_id}/segments/{segment_id}/sources/{source_id}", response_model=ProjectMediaStatus)
def remove_source(project_id: str, segment_id: str, source_id: str, request: Request):
    return _media(request).remove_source(project_id, segment_id, source_id)


@router.put("/projects/{project_id}/segments/{segment_id}/sources/{source_id}/override", response_model=ProjectMediaStatus)
def set_source_override(project_id: str, segment_id: str, source_id: str, body: SourceOverrideSet, request: Request):
    return _media(request).set_override(project_id, segment_id, source_id, body.path, body.kind)


@router.get("/projects/{project_id}/segments/{segment_id}/library")
def segment_library(project_id: str, segment_id: str, request: Request):
    """What the part's footage looks like with the labels applied (counts, sub-folders, duplicates). Walks the folders, so it is a separate call."""
    return _media(request).library(project_id, segment_id)


@router.get("/projects/{project_id}/segments/{segment_id}/sentences")
def segment_sentences(project_id: str, segment_id: str, request: Request):
    """The numbered sentences of the part's voice (after the transcription step), for choosing the climax range."""
    from app.build.sentences import sentence_list

    from app.core.errors import AppError
    from app.media import sources as src

    seg = _media(request).segment(project_id, segment_id)  # 404 for an unknown part
    sentences = sentence_list(request.app.state.pipeline.svc.paths(project_id), segment_id)
    resolved, error = None, None
    if sentences is not None and src.has_texts(seg.climax):  # where the two sentences the user copied sit in the voice
        try:
            a, b = src.resolve_texts(seg.climax.from_text, seg.climax.to_text, sentences, "")
            resolved = {"from_sentence": a, "to_sentence": b, "from_seconds": sentences[a - 1]["start_seconds"], "to_seconds": sentences[b - 1]["end_seconds"]}
        except AppError as e:
            error = {"code": e.code, "message": e.message}
    return {"available": sentences is not None, "count": len(sentences or []), "sentences": sentences or [], "resolved": resolved, "error": error}


@router.put("/projects/{project_id}/segments/{segment_id}/climax", response_model=ProjectMediaStatus)
def set_climax(project_id: str, segment_id: str, body: ClimaxSet, request: Request):
    from app.build.sentences import sentence_list

    sentences = sentence_list(request.app.state.pipeline.svc.paths(project_id), segment_id)
    return _media(request).set_climax(project_id, segment_id, body.description, body.from_sentence, body.to_sentence, len(sentences) if sentences is not None else None, body.from_text, body.to_text, body.no_climax)


@router.post("/projects/{project_id}/segments/{segment_id}/climax/confirm", response_model=ProjectMediaStatus)
def confirm_climax(project_id: str, segment_id: str, request: Request):
    """The user confirms the sentence range Claude proposed (once; it stays confirmed while the description does not change)."""
    return _media(request).confirm_climax(project_id, segment_id)


@router.get("/projects/{project_id}/segments/{segment_id}/own-order")
def own_order(project_id: str, segment_id: str, request: Request):
    """The Own clips in the order the app will keep, and whether that order is clear from the file names or needs the user's confirmation."""
    return _media(request).own_order(project_id, segment_id)


@router.post("/projects/{project_id}/segments/{segment_id}/own-order/confirm", response_model=ProjectMediaStatus)
def confirm_own_order(project_id: str, segment_id: str, request: Request):
    return _media(request).confirm_own_order(project_id, segment_id)


@router.put("/projects/{project_id}/media/mode", response_model=ProjectMediaStatus)
def set_media_mode(project_id: str, body: MediaModeSet, request: Request):
    return _media(request).set_mode(project_id, body.mode)


@router.post("/projects/{project_id}/segments/reorder", response_model=ProjectMediaStatus)
def reorder_segments(project_id: str, body: SegmentReorder, request: Request):
    return _media(request).reorder(project_id, body.ids)


@router.post("/projects/{project_id}/segments/{segment_id}/voice", response_model=ProjectMediaStatus)
def set_segment_voice(project_id: str, segment_id: str, body: SegmentVoice, request: Request):
    return _media(request).set_voice(project_id, segment_id, body.path)


@router.delete("/projects/{project_id}/segments/{segment_id}/voice", response_model=ProjectMediaStatus)
def clear_segment_voice(project_id: str, segment_id: str, request: Request):
    return _media(request).clear_voice(project_id, segment_id)


@router.delete("/projects/{project_id}/segments/{segment_id}", response_model=ProjectMediaStatus)
def remove_segment(project_id: str, segment_id: str, request: Request):
    return _media(request).remove_segment(project_id, segment_id)


@router.get("/projects/{project_id}/suggest-voice", response_model=PathSuggestion)
def suggest_voice(project_id: str, folder: str, request: Request):
    return PathSuggestion(path=_media(request).suggest_voice(project_id, folder))


# ---- music / sfx shared by all projects ----
@router.get("/shared-media", response_model=SharedMediaStatus)
def get_shared(request: Request):
    return request.app.state.shared.status()


@router.post("/shared-media/folders", response_model=SharedMediaStatus)
def add_shared_folder(body: SharedFolderAdd, request: Request):
    status = request.app.state.shared.add_folder(body.kind, body.path)
    request.app.state.locations.record(body.kind, body.path)
    return status


@router.delete("/shared-media/folders", response_model=SharedMediaStatus)
def remove_shared_folder(kind: SharedKind, path: str, request: Request):
    return request.app.state.shared.remove_folder(kind, path)


# ---- remembered file-dialog location ----
@router.get("/dialog-dir", response_model=PathSuggestion)
def dialog_dir(kind: DialogKind, request: Request, project_id: str | None = None):
    return PathSuggestion(path=request.app.state.locations.get(kind, project_id))
