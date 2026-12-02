"""Stage 9: approval (skill step 13).

The skill normally requires a human to approve before anything is executed. The user decided that approval should be
automatic and the plan should go straight to Premiere. That decision is recorded explicitly in the approved plan
(`approved_by: auto_policy`) so it is always traceable, and the plan files are copied to plans/approved/.
"""
import shutil

from app.core.errors import AppError

from app.build.pipeline import StageCtx, StageOutcome
from app.build.stages import common
from app.build.store import fingerprint, read_optional
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

POLICY_VERSION = 2
MIN_AUTO_APPROVE_COVERAGE_PERCENT = 10.0  # below this much of the film covered by pictures the plan is not approved automatically (project setting build.min_auto_approve_coverage_percent)


def own_input(svc, project_id: str) -> dict:
    return {"policy": "auto_approve", "v": POLICY_VERSION}


def has_output(svc, project_id: str) -> bool:
    return svc.paths(project_id).approval.exists()


def output(svc, project_id: str) -> dict:
    return {"approval": read_optional(svc.paths(project_id).approval)}


def run(ctx: StageCtx) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    plan = common.require_json(paths.master_editing_plan, "master editing plan")
    saved = (read_optional(svc.projects.project_dir(pid) / "settings.json") or {}).get("build", {})
    floor = float(saved.get("min_auto_approve_coverage_percent", MIN_AUTO_APPROVE_COVERAGE_PERCENT))
    cov = float(plan.get("totals", {}).get("coverage_percent", 100.0))
    if cov < floor:
        review = read_optional(paths.sequence_review) or {}
        c = review.get("counts", {})
        raise AppError("coverage_too_low", f"The picture plan covers only {cov:.1f}% of the film ({plan.get('totals', {}).get('shots', 0)} shots), below the {floor:g}% needed for automatic approval. "
                       f"Sequence review: {review.get('verdict', 'not run')} ({c.get('major', 0)} major). Add footage or run the picture step again.", 422,
                       {"coverage_percent": cov, "required_percent": floor, "shots": plan.get("totals", {}).get("shots", 0), "review": review.get("verdict")})
    plan_fp = fingerprint({"shots": [[s["media_id"], s["verified_source_in_seconds"], s["verified_source_out_seconds"], s["project_start_seconds"]] for s in plan["shots"]],
                           "total": plan["total_duration_seconds"]})
    paths.approved.mkdir(parents=True, exist_ok=True)
    for src in (paths.master_editing_plan, paths.master_voice_timeline, paths.review_report, paths.missing_footage):
        shutil.copy2(src, paths.approved / src.name)
    for p in common.parts(svc, pid):  # the rendered voices are now the approved ones
        tl = common.require_json(paths.voice_timeline(p.part_id), "voice timeline")
        tl["render_status"] = "approved_rendered"
        write_json_atomic(paths.voice_timeline(p.part_id), tl)
    stamp = now_iso()
    write_json_atomic(paths.approval, {
        "schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "approved", "review_state": "auto_approved", "revision": 1,
        "approved_by": "auto_policy", "approved_at": stamp, "plan_fingerprint": plan_fp,
        "policy": "The user chose automatic approval: the plan goes to Premiere without a manual review step.",
        "skill_requirement_overridden": "references/quality-gates.md: 'Premiere execution disabled unless approved' - approval is granted by this policy.",
    })
    ctx.progress(1.0, "Plan approved automatically", "stage_saved", {})
    return StageOutcome(output_fp=plan_fp, summary={"approved_by": "auto_policy"})
