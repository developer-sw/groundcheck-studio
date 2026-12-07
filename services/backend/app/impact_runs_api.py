"""Run and read version-pinned impact comparisons without modifying scene branches."""

from typing import Annotated

from fastapi import APIRouter, Header

from . import impact_jobs, spatial_jobs
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .store import connect

router = APIRouter(prefix="/api/v1/projects/{project_id}")


@router.post("/change-impact-runs", status_code=202)
def start(
    project_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    if_match: Annotated[str | None, Header()] = None,
):
    return mutate(
        project_id,
        actor,
        key,
        "create_change_impact_run",
        {"etag": if_match, "body": doc.root},
        lambda db: impact_jobs.enqueue(db, project_id, actor, doc.root, if_match),
        roles=spatial_jobs.ROLES,
    )


@router.get("/change-impact-runs/{run_id}")
def read_result(project_id: str, run_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return impact_jobs.result_view(db, project_id, run_id)


@router.get("/change-impact-runs")
def list_results(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 50,
    cursor: Cursor = None,
):
    with connect() as db:
        authorize(db, project_id, actor)
        return impact_jobs.history(db, project_id, branch_id, cursor, limit)
