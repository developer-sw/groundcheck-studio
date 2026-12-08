"""Human decisions annotate an immutable finding; they never change the rule engine's result."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import spatial_jobs
from .access import authorize
from .store import Problem, checked, insert_row, read_one, scene

FINAL = ("resolved", "waived")
REVIEWERS = ("owner", "reviewer")


def member(db, p, actor):
    if (
        actor is not None
        and not db.execute(
            "SELECT 1 FROM memberships WHERE project_id=%s AND user_id=%s", (p, actor)
        ).fetchone()
    ):
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "The assignee must be a project member."
        )


def view(db, p, issue_id):
    row = read_one(db, "spatial_issues", "id", p, issue_id)
    entries = db.execute(
        """SELECT status,actor,reason,assignee,updated_at FROM issue_decisions
                          WHERE project_id=%s AND issue_id=%s ORDER BY sequence DESC""",
        (p, issue_id),
    ).fetchall()
    latest = entries[0]
    return checked(
        "Issue",
        {
            **row["document"],
            "status": latest["status"],
            "resolution_reason": latest["reason"],
            "review_version": len(entries),
            "action_receipt_ids": [
                r["receipt_id"]
                for r in db.execute(
                    "SELECT receipt_id FROM issue_comment_receipts WHERE project_id=%s AND issue_id=%s ORDER BY sequence",
                    (p, issue_id),
                )
            ],
            "assignee_user_id": latest["assignee"],
            "history": [
                {
                    "status": e["status"],
                    "actor": e["actor"],
                    "reason": e["reason"],
                    "updated_at": e["updated_at"].isoformat(),
                }
                for e in entries
            ],
        },
    )


def save_decision(db, p, issue_id, actor, status, reason, assignee):
    insert_row(
        db,
        "issue_decisions",
        {
            "project_id": p,
            "issue_id": issue_id,
            "actor": actor,
            "status": status,
            "reason": reason,
            "assignee": assignee,
        },
    )
    return view(db, p, issue_id)


def finding_run(db, p, bid, cid, ids, selected):
    if not ids and selected is None:
        return None, []
    row = db.execute(
        """SELECT r.id,s.document FROM spatial_runs r JOIN spatial_results s
                        ON r.project_id=s.project_id AND r.id=s.run_id
                      WHERE r.project_id=%s AND r.branch_id=%s AND r.kind='spatial_check' AND r.context_id=%s
                        AND (%s::text IS NULL OR r.id=%s)
                        AND NOT EXISTS(SELECT 1 FROM unnest(%s::text[]) id
                                       WHERE NOT EXISTS(SELECT 1 FROM jsonb_array_elements(s.document->'findings') f
                                                        WHERE f->>'finding_id'=id))
                      ORDER BY r.sequence DESC LIMIT 1""",
        (p, bid, cid, selected, selected, ids),
    ).fetchone()
    if not row:
        raise Problem(
            422,
            "INVALID_FINDING_REFERENCE",
            "Select findings from one completed check in this context and branch.",
        )
    return row["id"], [f for f in row["document"]["findings"] if f["finding_id"] in ids]


def create(db, p, actor, body):
    from . import review_snapshot
    from .foundation_refs import now

    checked("CreateIssue", body)
    cid, bid = body["review_context_id"], body.get("branch_id", "branch_main")
    context = spatial_jobs.require_context(db, p, bid, cid)
    model = scene(db, p, context["scene_revision_id"])
    ids = set(body["entity_ids"])
    if ids - {e["entity_id"] for e in model["entities"]}:
        raise Problem(
            422,
            "CROSS_PROJECT_REFERENCE",
            "Select objects from this issue's pinned scene.",
        )
    rid, findings = finding_run(
        db, p, bid, cid, body["finding_ids"], body.get("check_run_id")
    )
    if findings and ids - {eid for f in findings for eid in f["entity_ids"]}:
        raise Problem(
            422,
            "INVALID_FINDING_REFERENCE",
            "Issue objects do not belong to the selected findings.",
        )
    if not body["title"].strip() or not body["description"].strip():
        raise Problem(
            422, "INVALID_INPUT", "An issue requires a title and description."
        )
    member(db, p, body["assignee_user_id"])
    context = review_snapshot.context_access(db, p, cid)
    req = read_one(
        db, "requirement_sets", "id", p, context["requirement_set_version_id"]
    )["document"]
    if set(body.get("requirement_ids", [])) - {
        r["requirement_id"] for r in req["requirements"]
    }:
        review_snapshot.mismatch()
    manifest = read_one(
        db, "source_manifests", "id", p, context["source_manifest_version_id"]
    )["document"]
    for anchor in body.get("evidence_ids", []):
        if (
            read_one(db, "evidence", "id", p, anchor)["source_version_id"]
            not in manifest["source_version_ids"]
        ):
            review_snapshot.mismatch()
    links = body.get("links", {})
    selection = {
        plural: [links[key]]
        for key, plural in (
            ("impact_run_id", "impact_run_ids"),
            ("as_built_run_id", "as_built_run_ids"),
            ("field_revision_id", "field_revision_ids"),
            ("receipt_id", "receipt_ids"),
        )
        if key in links
    }
    if selection:
        review_snapshot.capture(
            db,
            p,
            actor,
            dict(branch_id=bid, review_context_id=cid, selection=selection),
        )
    iid = str(uuid4())
    doc = {
        "project_id": p,
        "issue_id": iid,
        "review_context_id": cid,
        "branch_id": bid,
        "entity_ids": body["entity_ids"],
        "finding_ids": body["finding_ids"],
        "title": body["title"],
        "description": body["description"],
        "status": "open",
        "assignee_user_id": body["assignee_user_id"],
        "resolution_reason": None,
        "created_by": actor,
        "created_at": now(),
        **{
            k: body[k]
            for k in ("position", "due_on", "requirement_ids", "evidence_ids", "links")
            if k in body
        },
    }
    if rid:
        doc["check_run_id"] = rid
    insert_row(
        db,
        "spatial_issues",
        {
            "project_id": p,
            "branch_id": bid,
            "id": iid,
            "run_id": rid,
            "context_id": cid,
            "document": Jsonb(doc),
        },
    )
    return save_decision(db, p, iid, actor, "open", None, body["assignee_user_id"])


def update(db, p, actor, iid, body):
    checked("UpdateIssue", body)
    current = view(db, p, iid)
    from . import review_snapshot

    review_snapshot.context_access(db, p, current["review_context_id"])
    if (
        body.get("expected_version", current["review_version"])
        != current["review_version"]
    ):
        raise Problem(412, "ETAG_MISMATCH", "Another reviewer updated the issue.")
    if rid := body.get("receipt_id"):
        receipt = review_snapshot.receipt(db, p, rid, current["branch_id"])
        affected = read_one(
            db, "change_sets", "change_set_id", p, receipt["change_set_id"]
        )["document"]
        from .editing import target_id

        if current["entity_ids"] and not set(current["entity_ids"]).intersection(
            target_id(c) for c in affected["commands"]
        ):
            review_snapshot.mismatch()
        db.execute(
            "INSERT INTO issue_comment_receipts(project_id,issue_id,receipt_id,actor) VALUES (%s,%s,%s,%s)",
            (p, iid, rid, actor),
        )
    role = authorize(db, p, actor)
    if (
        current["status"] in FINAL or body["status"] in FINAL
    ) and role not in REVIEWERS:
        raise Problem(
            403, "FORBIDDEN", "A reviewer must make or reopen a final issue decision."
        )
    reason = (body["resolution_reason"] or "").strip() or None
    if body["status"] in FINAL and not reason:
        raise Problem(
            422,
            "REVIEW_NOTE_REQUIRED",
            "Record the reason for this final issue decision.",
        )
    member(db, p, body["assignee_user_id"])
    return save_decision(
        db, p, iid, actor, body["status"], reason, body["assignee_user_id"]
    )


def history(db, p, bid, cursor, limit):
    read_one(db, "branches", "branch_id", p, bid)
    before = None
    if cursor:
        row = read_one(db, "spatial_issues", "id", p, cursor)
        if row["branch_id"] != bid:
            raise Problem(
                422,
                "INVALID_CURSOR",
                "Issue history is specific to the selected branch.",
            )
        before = row["sequence"]
    rows = db.execute(
        """SELECT id,context_id FROM spatial_issues WHERE project_id=%s AND branch_id=%s
                       AND (%s::bigint IS NULL OR sequence<%s) ORDER BY sequence DESC""",
        (p, bid, before, before),
    )
    from .review_snapshot import context_access

    visible = []
    for r in rows:
        try:
            context_access(db, p, r["context_id"])
        except Problem as exc:
            if exc.status == 403:
                continue
            raise
        visible.append(r)
        if len(visible) > limit:
            break
    return {
        "items": [view(db, p, r["id"]) for r in visible[:limit]],
        "next_cursor": visible[limit - 1]["id"] if len(visible) > limit else None,
    }
