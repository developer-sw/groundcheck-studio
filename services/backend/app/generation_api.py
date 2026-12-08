"""Project-scoped solver runs and retained candidate comparisons."""

from typing import Annotated

from fastapi import APIRouter, Header

from . import generation_decisions, generation_inputs, generation_jobs
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .store import Problem, connect

router = APIRouter(prefix="/api/v1/projects/{project_id}/generations")
ROLES = ("editor", "owner")
ETag = Annotated[str | None, Header(alias="If-Match")]


@router.post("", status_code=202)
def start(
    project_id: str, actor: Actor, key: Key, doc: Document, if_match: ETag = None
):
    return mutate(
        project_id,
        actor,
        key,
        "generate_alternatives",
        {"request": doc.root, "etag": if_match},
        lambda db: generation_jobs.enqueue(db, project_id, actor, doc.root, if_match),
        roles=ROLES,
        authorize_replay=lambda db, saved: generation_inputs.authorize_read(
            db, project_id, saved["job_id"]
        ),
    )


@router.get("")
def list_runs(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 10,
    cursor: Cursor = None,
):
    with connect() as db:
        authorize(db, project_id, actor)
        return generation_jobs.history(db, project_id, branch_id, cursor, limit)


@router.get("/{generation_run_id}")
def read(project_id: str, generation_run_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return generation_jobs.result_view(db, project_id, generation_run_id)


@router.post("/{generation_run_id}/comparisons", status_code=201)
def compare(
    project_id: str, generation_run_id: str, actor: Actor, key: Key, doc: Document
):
    return mutate(
        project_id,
        actor,
        key,
        "compare_alternatives",
        {"generation": generation_run_id, "body": doc.root},
        lambda db: generation_decisions.reweight(
            db, project_id, generation_run_id, actor, doc.root
        ),
        roles=ROLES,
        authorize_replay=lambda db, saved: generation_inputs.authorize_read(
            db, project_id, generation_run_id
        ),
    )


@router.get("/{generation_run_id}/comparisons/{comparison_id}")
def read_comparison(
    project_id: str, generation_run_id: str, comparison_id: str, actor: Actor
):
    with connect() as db:
        authorize(db, project_id, actor)
        generation_inputs.authorize_read(db, project_id, generation_run_id)
        row = db.execute(
            """SELECT document FROM generation_comparisons WHERE project_id=%s AND run_id=%s AND id=%s""",
            (project_id, generation_run_id, comparison_id),
        ).fetchone()
        if not row:
            raise Problem(
                404, "RESOURCE_NOT_FOUND", "Comparison not found for this generation."
            )
        return row["document"]


@router.post(
    "/{generation_run_id}/alternatives/{alternative_id}/revisions", status_code=201
)
def revise(
    project_id: str,
    generation_run_id: str,
    alternative_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    if_match: ETag = None,
):
    return mutate(
        project_id,
        actor,
        key,
        "revise_alternative",
        {
            "generation": generation_run_id,
            "alternative": alternative_id,
            "etag": if_match,
            "body": doc.root,
        },
        lambda db: generation_decisions.revise(
            db, project_id, generation_run_id, alternative_id, actor, doc.root, if_match
        ),
        roles=ROLES,
        authorize_replay=lambda db, saved: generation_inputs.authorize_read(
            db, project_id, generation_run_id
        ),
    )
