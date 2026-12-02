from fastapi import APIRouter, Request

from app.schemas.models import ApiKeyBody, ClaudeInfo, ClaudeTestResult, ClaudeUpdate

router = APIRouter(prefix="/api/v1/claude")


def _link(request: Request):
    return request.app.state.claude


# Sync handlers run in FastAPI's thread pool, so slow subprocess/network checks never block other requests.
@router.get("", response_model=ClaudeInfo)
def get_claude(request: Request):
    return _link(request).info()


@router.put("", response_model=ClaudeInfo)
def update_claude(body: ClaudeUpdate, request: Request):
    return _link(request).update(body.mode, body.cli_path, body.model, body.effort)


@router.post("/detect", response_model=ClaudeInfo)
def detect_claude(request: Request):
    return _link(request).rescan()


@router.put("/api-key", response_model=ClaudeInfo)
def save_api_key(body: ApiKeyBody, request: Request):
    return _link(request).save_key(body.key)


@router.delete("/api-key", response_model=ClaudeInfo)
def delete_api_key(request: Request):
    return _link(request).remove_key()


@router.post("/test", response_model=ClaudeTestResult)
def test_claude(request: Request):
    return _link(request).test()
