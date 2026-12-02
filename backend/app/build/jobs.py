"""Small in-memory background job runner with progress and cancellation.

Long steps (transcription, footage scans, renders) must never block the UI or an API request. Job state is
only for the live session: everything a job produces is written to files in the workspace, and the real
state of a project is always derived from those files, so a restart loses nothing.
"""
import logging
import threading
import time
import uuid
from typing import Any, Callable, Optional

from app.core.errors import AppError
from app.schemas.models import TaskError, TaskInfo

log = logging.getLogger("wae.jobs")
KEEP = 50


class JobCancelled(Exception):
    pass


class JobContext:
    """Handed to the running function so it can report progress and notice a cancel request."""

    def __init__(self, job: "Job") -> None:
        self._job = job

    def progress(self, fraction: float, message: Optional[str] = None, code: Optional[str] = None, params: Optional[dict] = None) -> None:
        self._job.progress = max(0.0, min(1.0, fraction))
        if message is not None:
            self._job.message, self._job.message_code, self._job.message_params = message, code, params
        self._job.updated_at = time.time()

    def check_cancel(self) -> None:
        if self._job.cancel_requested.is_set():
            raise JobCancelled()


class Job:
    def __init__(self, kind: str, project_id: str, key: str) -> None:
        self.id = f"task_{uuid.uuid4().hex[:12]}"
        self.kind = kind
        self.project_id = project_id
        self.key = key
        self.state = "queued"  # queued | running | done | failed | cancelled
        self.progress = 0.0
        self.message: Optional[str] = None
        self.message_code: Optional[str] = None
        self.message_params: Optional[dict] = None
        self.error: Optional[TaskError] = None
        self.result: Optional[dict[str, Any]] = None
        self.created_at = self.updated_at = time.time()
        self.cancel_requested = threading.Event()

    def info(self) -> TaskInfo:
        return TaskInfo(
            id=self.id, kind=self.kind, project_id=self.project_id, state=self.state, progress=round(self.progress, 4),
            message=self.message, message_code=self.message_code, message_params=self.message_params, error=self.error, result=self.result, created_at=self.created_at, updated_at=self.updated_at,
        )

    @property
    def active(self) -> bool:
        return self.state in ("queued", "running")


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(self, kind: str, project_id: str, run: Callable[[JobContext], Optional[dict]], key: Optional[str] = None) -> Job:
        """Starts `run` in a thread. A second request with the same key while one is active returns that job (idempotent)."""
        key = key or f"{kind}:{project_id}"
        with self._lock:
            for j in self._jobs.values():
                if j.key == key and j.active:
                    return j
            job = Job(kind, project_id, key)
            self._jobs[job.id] = job
            for old in sorted((j for j in self._jobs.values() if not j.active), key=lambda j: j.updated_at)[: max(0, len(self._jobs) - KEEP)]:
                self._jobs.pop(old.id, None)
        threading.Thread(target=self._run, args=(job, run), daemon=True, name=job.id).start()
        return job

    def _run(self, job: Job, run: Callable[[JobContext], Optional[dict]]) -> None:
        job.state = "running"
        job.updated_at = time.time()
        try:
            job.result = run(JobContext(job))
            job.progress = 1.0
            job.state = "done"
        except JobCancelled:
            job.state = "cancelled"
            job.message = job.message_code = job.message_params = None
        except AppError as e:
            job.state, job.error = "failed", TaskError(code=e.code, message=e.message)
        except Exception as e:  # noqa: BLE001 - a job must never crash the server
            log.exception("Job %s failed", job.id)
            job.state, job.error = "failed", TaskError(code="internal_error", message=str(e))
        job.updated_at = time.time()

    def active_job(self, key: str) -> Optional[Job]:
        with self._lock:
            for j in self._jobs.values():
                if j.key == key and j.active:
                    return j
        return None

    def get(self, job_id: str) -> Job:
        job = self._jobs.get(job_id)
        if not job:
            raise AppError("task_not_found", "Task not found.", 404)
        return job

    def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        if job.active:
            job.cancel_requested.set()
        return job
