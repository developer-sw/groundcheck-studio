"""Location comments, review meetings, branch comparisons and fixed-version downloads."""

from uuid import UUID, uuid4

from fastapi import APIRouter, Response
from psycopg.types.json import Jsonb

from . import branch_merge, fixed_exports, review_snapshot
from .access import Actor, Document, Key, authorize, mutate
from .asbuilt_api import Match
from .foundation_refs import now
from .projects_api import Cursor, Limit
from .store import Problem, checked, connect, insert_row, read_one
from .workspace import page

router = APIRouter(prefix="/api/v1/projects/{project_id}")
CONTRIBUTORS = ("owner", "editor", "reviewer")


def issue_access(db, p, iid):
    row = read_one(db, "spatial_issues", "id", p, iid)
    review_snapshot.context_access(db, p, row["context_id"])
    return row


@router.get("/issues/{issue_id}/comments")
def comments(
    project_id: str,
    issue_id: str,
    actor: Actor,
    cursor: Cursor = None,
    limit: Limit = 50,
):
    with connect() as db:
        authorize(db, project_id, actor)
        issue_access(db, project_id, issue_id)
        position = 0
        if cursor:
            row = read_one(db, "issue_comments", "id", project_id, cursor)
            if row["issue_id"] != issue_id:
                review_snapshot.mismatch()
            position = row["sequence"]
        rows = db.execute(
            "SELECT document FROM issue_comments WHERE project_id=%s AND issue_id=%s AND sequence>%s ORDER BY sequence LIMIT %s",
            (project_id, issue_id, position, limit + 1),
        )
        return page([r["document"] for r in rows], limit, "comment_id")


@router.post("/issues/{issue_id}/comments", status_code=201)
def add_comment(project_id: str, issue_id: str, actor: Actor, key: Key, doc: Document):
    def save(db):
        issue_access(db, project_id, issue_id)
        body = checked("CreateComment", doc.root)
        if not body["body"].strip() or len(body["body"]) > 5000:
            raise Problem(
                422, "INVALID_INPUT", "Enter a comment of up to 5000 characters."
            )
        if reply := body.get("reply_to"):
            if (
                read_one(db, "issue_comments", "id", project_id, reply)["issue_id"]
                != issue_id
            ):
                review_snapshot.mismatch()
        value = checked(
            "Comment",
            dict(
                comment_id=str(uuid4()),
                issue_id=issue_id,
                author_user_id=actor,
                created_at=now(),
                **body,
            ),
        )
        insert_row(
            db,
            "issue_comments",
            dict(
                project_id=project_id,
                issue_id=issue_id,
                id=value["comment_id"],
                document=Jsonb(value),
            ),
        )
        return value

    return mutate(
        project_id,
        actor,
        key,
        "review_comment",
        {"issue": issue_id, "body": doc.root},
        save,
        roles=CONTRIBUTORS,
        authorize_replay=lambda db, v: issue_access(db, project_id, issue_id),
    )


@router.post("/review-requests", status_code=201)
def request_review(project_id: str, actor: Actor, key: Key, doc: Document):
    def save(db):
        b = checked("CreateReviewRequest", doc.root)
        bid = b.get("branch_id", "branch_main")
        cid = b["review_context_id"]
        review_snapshot.owned_context(db, project_id, bid, cid)
        for user in b["reviewer_user_ids"]:
            if authorize(db, project_id, user) not in ("reviewer", "owner"):
                raise Problem(422, "REVIEWER_REQUIRED", "Select a project reviewer.")
        if not b["reviewer_user_ids"] or not b["note"].strip():
            raise Problem(
                422,
                "REVIEWER_REQUIRED",
                "Choose a reviewer and enter the decision question.",
            )
        v = checked(
            "ReviewRequest",
            dict(
                **b,
                review_request_id=str(uuid4()),
                status="requested",
                created_at=now(),
                created_by=actor,
            )
            | {"branch_id": bid},
        )
        insert_row(
            db,
            "review_requests",
            dict(
                project_id=project_id,
                id=v["review_request_id"],
                branch_id=bid,
                context_id=cid,
                document=Jsonb(v),
            ),
        )
        return v

    return mutate(
        project_id,
        actor,
        key,
        "request_meeting_review",
        doc.root,
        save,
        roles=CONTRIBUTORS,
        authorize_replay=lambda db, v: review_snapshot.context_access(
            db, project_id, v["review_context_id"]
        ),
    )


@router.post("/merge-previews")
def merge(
    project_id: str, actor: Actor, key: Key, doc: Document, if_match: Match = None
):
    def replay(db, v):
        for k in ("source_branch_id", "target_branch_id"):
            b = read_one(db, "branches", "branch_id", project_id, doc.root[k])
            review_snapshot.context_access(
                db, project_id, b["active_review_context_id"]
            )
        review_snapshot.context_access(
            db, project_id, doc.root["base_review_context_id"]
        )
        if v["change_set_id"]:
            branch_merge.guard(
                db,
                project_id,
                read_one(
                    db, "change_sets", "change_set_id", project_id, v["change_set_id"]
                )["document"],
            )

    return mutate(
        project_id,
        actor,
        key,
        "merge_review",
        {"body": doc.root, "etag": if_match},
        lambda db: branch_merge.compare(db, project_id, actor, doc.root, if_match),
        roles=("owner", "editor"),
        authorize_replay=replay,
    )


@router.post("/exports", status_code=202)
def export(project_id: str, actor: Actor, key: Key, doc: Document):
    proof = fixed_exports.landscape_proof(project_id, actor, doc.root)
    return mutate(
        project_id,
        actor,
        key,
        "fixed_export",
        doc.root,
        lambda db: fixed_exports.enqueue(db, project_id, actor, doc.root, proof),
        roles=CONTRIBUTORS,
        authorize_replay=lambda db, v: fixed_exports.run_access(
            db, project_id, actor, v["job_id"]
        ),
    )


@router.get("/exports")
def exports(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    cursor: Cursor = None,
    limit: Limit = 50,
):
    with connect() as db:
        authorize(db, project_id, actor)
        after = (
            read_one(db, "export_runs", "id", project_id, cursor) if cursor else None
        )
        if after and after["branch_id"] != branch_id:
            review_snapshot.mismatch()
        rows = db.execute(
            """SELECT id,snapshot FROM export_runs WHERE project_id=%s AND branch_id=%s AND (%s::bigint IS NULL OR sequence<%s) ORDER BY sequence DESC""",
            (
                project_id,
                branch_id,
                after and after["sequence"],
                after and after["sequence"],
            ),
        )
        visible = []
        for r in rows:
            try:
                review_snapshot.access(db, project_id, actor, r["snapshot"])
            except Problem as e:
                if e.status == 403:
                    continue
                raise
            visible.append(
                fixed_exports.job_view(
                    db, project_id, r["id"], detailed="detail_manifest" in r["snapshot"]
                )
            )
            if len(visible) > limit:
                break
        return page(visible, limit, "job_id")


@router.get("/artifacts/{artifact_id}")
def artifact(project_id: str, actor: Actor, artifact_id: str):
    with connect() as db:
        return fixed_exports.artifact(db, project_id, actor, artifact_id)


@router.get("/exports/reopen")
def reopen_json(project_id: str, sha256: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        row = db.execute(
            """SELECT id FROM export_artifacts WHERE project_id=%s
             AND document->>'format'='json' AND document->>'sha256'=%s ORDER BY id LIMIT 1""",
            (project_id, sha256),
        ).fetchone()
        if not row:
            raise Problem(
                404,
                "UNKNOWN_PACKAGE",
                "Choose an intact JSON package published for this project.",
            )
        return fixed_exports.artifact(db, project_id, actor, row["id"])


@router.get("/artifacts/{artifact_id}/download")
def download(project_id: str, actor: Actor, artifact_id: str):
    with connect() as db:
        return fixed_exports.ticket(db, project_id, actor, artifact_id)


@router.get("/artifacts/{artifact_id}/content")
def content(project_id: str, actor: Actor, artifact_id: str, ticket: UUID):
    with connect() as db:
        a, data = fixed_exports.content(db, project_id, actor, artifact_id, ticket)
    prefix = (
        "groundcheck-detail" if a["input_manifest"].get("detail_glb") else "groundcheck"
    )
    return Response(
        data,
        media_type=fixed_exports.MIME[a["format"]],
        headers={
            "Content-Disposition": f'attachment; filename="{prefix}-{a["artifact_id"]}.{a["format"]}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/briefing")
def briefing(
    project_id: str,
    review_context_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
):
    from .meeting import meeting

    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        authorize(db, project_id, actor)
        return meeting(db, project_id, branch_id, review_context_id, actor)
