"""Stage 1 of the pipeline: transcription (skill steps 2 and 5). Freshness is judged from the transcripts themselves."""
from pathlib import Path
from typing import Optional

from app.build import asr
from app.build.pipeline import StageCtx, StageOutcome
from app.build.stages import common
from app.build.store import file_sha256, fingerprint
from app.core.errors import AppError


def own_input(svc, project_id: str) -> dict:
    out = []
    for p in common.parts(svc, project_id):
        st = Path(p.voice_path).stat() if p.voice_path and Path(p.voice_path).is_file() else None
        out.append([p.part_id, p.voice_path, st.st_size if st else None, st.st_mtime_ns if st else None])
    return {"parts": out, "model": asr.MODEL_NAME}


def derived_output(svc, project_id: str) -> Optional[str]:
    """Fingerprint of the transcripts when every part has an up-to-date one, else None."""
    if not svc.transcripts.all_done(project_id):
        return None
    paths = svc.paths(project_id)
    return fingerprint([[p.part_id, file_sha256(paths.transcript(p.part_id))] for p in common.parts(svc, project_id)])


def has_output(svc, project_id: str) -> bool:
    paths = svc.paths(project_id)
    return any(paths.transcript(p.part_id).exists() for p in common.parts(svc, project_id))


def run(ctx: StageCtx) -> StageOutcome:
    svc = ctx.svc
    if not asr.engine_installed():
        raise AppError("asr_unavailable", "No speech-to-text engine is installed (faster-whisper).", 409)
    result = svc.transcripts._run(ctx, ctx.project_id, ctx.force)  # raises transcription_failed when nothing worked
    failed = [p for p in result["parts"] if p["state"] == "failed"]
    if failed:
        raise AppError("part_failed", "Some parts could not be transcribed, so the next steps cannot start.", 422, {"parts": failed})
    return StageOutcome(output_fp=derived_output(svc, ctx.project_id) or "", summary={"parts": result["parts"]})


def output(svc, project_id: str) -> dict:
    return {"transcripts": [s.model_dump() for s in svc.transcripts.statuses(project_id)]}
