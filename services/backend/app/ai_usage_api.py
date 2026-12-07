"""Project-authorized reads of the selected provider and per-job accounting."""

from fastapi import APIRouter

from . import ai_accounting as ledger
from .access import Actor, authorize
from .store import Problem, checked, connect, read_one

router = APIRouter(prefix="/api/v1/projects/{project_id}")


def amount(value):
    return format(value, "f") if value is not None else None


@router.get("/ai-provider")
def configuration(project_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        spent, held = ledger.totals(db)
    provider, model = ledger.configured_provider()
    issue = None if model else "AI_NOT_CONFIGURED"
    limit = None
    if provider == "anthropic" and model:
        try:
            limit, _ = ledger.policy(model)
            if spent + held >= limit:
                issue = "AI_BUDGET_EXHAUSTED"
        except ledger.ProviderError as exc:
            issue = exc.code
    return checked(
        "AiProviderConfig",
        dict(
            provider=provider,
            model=model,
            issue=issue,
            team_limit_usd=amount(limit),
            estimated_spent_usd=amount(spent),
            held_usd=amount(held),
            available_usd=amount(max(0, limit - spent - held))
            if limit is not None
            else None,
        ),
    )


@router.get("/jobs/{job_id}/ai-usage")
def usage(project_id: str, job_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        job = read_one(db, "jobs", "job_id", project_id, job_id)
        table = {
            "requirement_extraction": "extraction_runs",
            "scene_proposal": "proposal_runs",
        }.get(job["kind"])
        if not table:
            raise Problem(
                404, "RESOURCE_NOT_FOUND", "This job has no AI execution record."
            )
        fp = read_one(db, table, "id", project_id, job_id)["fingerprint"]
        row = (
            db.execute(
                "SELECT * FROM ai_usage_runs WHERE project_id=%s AND job_id=%s",
                (project_id, job_id),
            ).fetchone()
            or {}
        )
    provider = next((k for k, v in ledger.ENGINE.items() if v == fp["engine"]), None)
    return checked(
        "AiExecutionUsage",
        dict(
            version=1,
            job_id=job_id,
            status=job["status"],
            mode=fp["execution_mode"],
            provider=provider,
            input_sha256=fp["input_sha256"],
            wire_sha256=row.get("wire_sha256"),
            requested_model=row.get("requested_model", fp["model_id"]),
            actual_model=row.get("actual_model"),
            state=row.get("state", "no_record"),
            usage=row.get("usage"),
            reserved_usd=amount(row.get("reserved_usd")),
            cost_usd=amount(row.get("cost_usd")),
            pricing=row.get("pricing"),
            started_at=row["started_at"].isoformat() if row else None,
            finished_at=row["finished_at"].isoformat()
            if row.get("finished_at")
            else None,
            error_code=job["error_code"] or row.get("error_code"),
        ),
    )
