"""Planning approvals, reviewed as-built document sets, immutable calculation and review history."""

from typing import Annotated

from fastapi import APIRouter, Header
from psycopg import sql

from . import asbuilt_approvals, asbuilt_jobs, asbuilt_registry, spatial_jobs
from .access import Actor, Document, Key, authorize, mutate
from .foundation_refs import document
from .projects_api import Cursor, Limit
from .store import Problem, connect, read_one

router = APIRouter(prefix="/api/v1/projects/{project_id}")
Match = Annotated[str | None, Header(alias="If-Match")]


def versioned(project, actor, key, op, body, etag, action, roles, **identifiers):
    return mutate(
        project, actor, key, op, {"body": body, "etag": etag, **identifiers}, action, roles=roles
    )


def history(db, project, table, branch, limit, cursor):
    # Only internal callers choose a table. Cursors are scoped to the project and branch.
    seq = None
    if cursor:
        row = read_one(db, table, "id", project, cursor)
        if branch and row["branch_id"] != branch:
            raise Problem(422, "INVALID_CURSOR", "Select a cursor from this branch.")
        seq = row["sequence"]
    complete = (
        sql.SQL(
            "AND EXISTS(SELECT 1 FROM as_built_results s WHERE (s.project_id,s.run_id)=(r.project_id,r.id))"
        )
        if table == "as_built_runs"
        else sql.SQL("")
    )
    rows = db.execute(
        sql.SQL("""SELECT * FROM {} r WHERE project_id=%s AND (%s::text IS NULL OR branch_id=%s)
         AND (%s::bigint IS NULL OR sequence<%s) {} ORDER BY sequence DESC LIMIT %s""").format(
            sql.Identifier(table), complete
        ),
        (project, branch, branch, seq, seq, limit + 1),
    ).fetchall()
    items = [
        asbuilt_jobs.result(db, project, r["id"]) if table == "as_built_runs" else r["document"]
        for r in rows[:limit]
    ]
    return {"items": items, "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None}


@router.post("/approvals", status_code=201)
def record_approval(
    project_id: str, actor: Actor, key: Key, doc: Document, if_match: Match = None
):
    from .review_snapshot import approval_access

    return mutate(
        project_id,
        actor,
        key,
        "create_approval",
        {"body": doc.root, "etag": if_match},
        lambda db: asbuilt_approvals.record(db, project_id, actor, doc.root, if_match),
        roles=asbuilt_approvals.REVIEWERS,
        authorize_replay=lambda db, d: approval_access(db, project_id, d),
    )


@router.get("/approvals")
def approvals(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    from .review_snapshot import approval_access
    from .workspace import page

    with connect() as db:
        authorize(db, project_id, actor)
        before = (
            read_one(db, "planning_approvals", "id", project_id, cursor)["sequence"]
            if cursor
            else None
        )
        values = []
        for r in db.execute(
            "SELECT document FROM planning_approvals WHERE project_id=%s AND (%s::bigint IS NULL OR sequence<%s) ORDER BY sequence DESC",
            (project_id, before, before),
        ):
            try:
                approval_access(db, project_id, r["document"])
            except Problem as exc:
                if exc.status == 403:
                    continue
                raise
            values.append(r["document"])
            if len(values) > limit:
                break
        return page(values, limit, "approval_id")


@router.post("/as-built-mappings", status_code=201)
def create_mapping(
    project_id: str, actor: Actor, key: Key, doc: Document, if_match: Match = None
):
    return versioned(
        project_id,
        actor,
        key,
        "publish_as_built_mapping",
        doc.root,
        if_match,
        lambda db: asbuilt_registry.publish_mapping(
            db, project_id, actor, doc.root, if_match
        ),
        asbuilt_approvals.REVIEWERS,
    )


@router.get("/as-built-mappings")
def mappings(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 50,
    cursor: Cursor = None,
):
    with connect() as db:
        authorize(db, project_id, actor)
        return history(db, project_id, "as_built_mappings", branch_id, limit, cursor)


@router.get("/as-built-mappings/{mapping_id}")
def mapping(project_id: str, mapping_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return document(db, project_id, "as_built_mappings", mapping_id)


@router.post("/as-built-reviews", status_code=202)
def create_review(project_id: str, actor: Actor, key: Key, doc: Document, if_match: Match = None):
    return versioned(
        project_id,
        actor,
        key,
        "create_as_built_review",
        doc.root,
        if_match,
        lambda db: asbuilt_jobs.enqueue(db, project_id, actor, doc.root, if_match),
        spatial_jobs.ROLES,
    )


@router.get("/as-built-reviews")
def reviews(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 50,
    cursor: Cursor = None,
):
    with connect() as db:
        authorize(db, project_id, actor)
        return history(db, project_id, "as_built_runs", branch_id, limit, cursor)


@router.get("/as-built-reviews/{run_id}")
def get_review(project_id: str, run_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return asbuilt_jobs.result(db, project_id, run_id)


@router.post("/as-built-reviews/{run_id}/findings/{finding_id}/notes")
def add_note(
    project_id: str,
    run_id: str,
    finding_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    if_match: Match = None,
):
    return versioned(
        project_id,
        actor,
        key,
        "review_as_built_finding",
        doc.root,
        if_match,
        lambda db: asbuilt_jobs.note(db, project_id, actor, run_id, finding_id, doc.root, if_match),
        asbuilt_approvals.REVIEWERS,
        run_id=run_id,
        finding_id=finding_id,
    )
