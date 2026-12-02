import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.ai.link import ClaudeLink
from app.api.build_routes import router as build_router, tasks_router
from app.api.claude_routes import router as claude_router
from app.api.picturelock_routes import router as picture_lock_router
from app.api.sfx_routes import router as sfx_router, settings_router as sfx_settings_router
from app.api.routes import router
from app.core import config
from app.core.errors import AppError
from app.ai.claude_runner import ClaudeRunner
from app.build.jobs import JobManager
from app.build.pipeline import BuildServices, Pipeline
from app.build.preflight import PreflightService
from app.build.transcribe import TranscriptionService
from app.media.locations import LocationMemory
from app.media.manager import ProjectMediaManager
from app.media.shared import SharedMediaManager
from app.picturelock.service import PictureLockService
from app.premiere.bridge import PremiereBridge
from app.premiere.linker import PremiereLinker
from app.projects.manager import ProjectManager
from app.sfx.service import SfxService
from app.workspace.manager import WorkspaceManager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("wae")


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app_: FastAPI):
        app_.state.build_services.loop = asyncio.get_running_loop()  # lets pipeline worker threads await the Premiere bridge
        yield

    app = FastAPI(title="Wildlife AI Editor Backend", version=config.APP_VERSION, lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "null"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        # Shared secret from Electron keeps other local processes/web pages out.
        if config.APP_TOKEN and request.method != "OPTIONS":
            if request.headers.get("x-wae-token") != config.APP_TOKEN:
                return JSONResponse({"error": {"code": "unauthorized", "message": "Missing or invalid token."}}, status_code=401)
        return await call_next(request)

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message, "details": exc.details}}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError):
        msg = "; ".join(f"{'.'.join(str(x) for x in e['loc'][1:])}: {e['msg']}" for e in exc.errors())
        return JSONResponse({"error": {"code": "validation_error", "message": msg}}, status_code=422)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("Unhandled error")
        return JSONResponse({"error": {"code": "internal_error", "message": str(exc)}}, status_code=500)

    app.state.bridge = PremiereBridge()

    @app.websocket("/ws/premiere")
    async def premiere_ws(ws: WebSocket):
        # Middleware does not cover WebSockets, so check the shared secret here.
        if config.APP_TOKEN and ws.query_params.get("token") != config.APP_TOKEN:
            await ws.close(code=1008)
            return
        await app.state.bridge.serve(ws)

    app.state.workspace = WorkspaceManager()
    app.state.projects = ProjectManager(app.state.workspace)
    app.state.shared = SharedMediaManager(app.state.workspace)
    app.state.locations = LocationMemory(app.state.projects, app.state.shared)
    app.state.media = ProjectMediaManager(app.state.projects, app.state.shared, app.state.locations)
    app.state.linker = PremiereLinker(app.state.projects, app.state.media, app.state.bridge)
    app.state.claude = ClaudeLink()
    app.state.jobs = JobManager()
    app.state.transcripts = TranscriptionService(app.state.projects, app.state.media, app.state.jobs)
    app.state.preflight = PreflightService(app.state.media, app.state.shared, app.state.bridge, app.state.claude, app.state.transcripts)
    app.state.runner = ClaudeRunner(app.state.claude)
    app.state.build_services = BuildServices(
        app.state.projects, app.state.media, app.state.shared, app.state.transcripts, app.state.runner, app.state.bridge,
        app.state.linker, app.state.jobs, app.state.preflight.capability_states,
    )
    app.state.pipeline = Pipeline(app.state.build_services)
    app.state.picture_lock = PictureLockService(app.state.projects, app.state.bridge)
    app.state.sfx = SfxService(app.state.projects, app.state.bridge, app.state.picture_lock, app.state.jobs)
    app.state.preflight.pipeline = app.state.pipeline
    app.include_router(router)
    app.include_router(claude_router)
    app.include_router(build_router)
    app.include_router(picture_lock_router)
    app.include_router(sfx_router)
    app.include_router(sfx_settings_router)
    app.include_router(tasks_router)
    return app


app = create_app()
