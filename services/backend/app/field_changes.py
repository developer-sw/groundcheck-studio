"""Immutable field requests, site reports and their separately versioned decisions."""

from uuid import uuid4

from psycopg import sql
from psycopg.types.json import Jsonb

from . import impact_jobs, impact_pins
from .foundation_refs import References, now
from .store import Problem, checked, insert_row, read_one

EDITORS = ("owner", "editor")
REVIEWERS = ("owner", "reviewer")
PARTICIPANTS = ("owner", "reviewer", "editor")


def conflict(message):
    raise Problem(409, "FIELD_CHANGE_CONFLICT", message)


def etag(actual, supplied):
    if supplied is None:
        raise Problem(428, "ETAG_REQUIRED", "Send the ETag of the version you reviewed.")
    if supplied != f'"{actual}"':
        raise Problem(
            412, "ETAG_MISMATCH", "Reload the field request and branch before continuing."
        )


def head(db, project, field_id, supplied, revision_id):
    current = read_one(db, "field_change_records", "id", project, field_id)
    etag(current["version"], supplied)
    if current["revision_id"] != revision_id:
        conflict("The field request revision has changed.")
    return current


def revision_document(db, project, field_id, revision_id):
    row = db.execute(
        """SELECT document FROM field_change_revisions
        WHERE project_id=%s AND field_id=%s AND id=%s""",
        (project, field_id, revision_id),
    ).fetchone()
    if not row:
        raise Problem(404, "RESOURCE_NOT_FOUND", "Field revision was not found in this request.")
    return row["document"]


def history(db, table, project, field_id):
    query = sql.SQL(
        "SELECT document FROM {} WHERE project_id=%s AND field_id=%s ORDER BY version"
    ).format(sql.Identifier(table))
    return [row["document"] for row in db.execute(query, (project, field_id))]


def design_state(db, project, receipt, selected_scene_id):
    """Compare an immutable Apply receipt with the selected historical or current design."""
    if receipt["scene_revision_id"] == selected_scene_id:
        return "current"
    row = db.execute(
        """WITH RECURSIVE lineage(id) AS (
              SELECT %(scene)s::text
              UNION SELECT s.parent_revision_id FROM scenes s JOIN lineage l ON s.scene_revision_id=l.id
              WHERE s.project_id=%(p)s AND s.parent_revision_id IS NOT NULL)
           SELECT EXISTS (
              SELECT 1 FROM undo_proposals u JOIN events e USING(project_id,change_set_id)
              JOIN contexts c ON c.project_id=e.project_id AND c.review_context_id=e.review_context_id
              JOIN lineage l ON l.id=c.scene_revision_id
              WHERE u.project_id=%(p)s AND u.target_change_set_id=%(change)s) AS reverted,
              EXISTS (SELECT 1 FROM lineage WHERE id=%(original)s) AS on_ancestry,
              EXISTS (
                SELECT 1 FROM previews pv
                CROSS JOIN LATERAL jsonb_array_elements_text(pv.document->'changed_entity_ids') AS target(entity_id)
                LEFT JOIN scene_entities original ON original.project_id=pv.project_id
                  AND original.scene_revision_id=%(original)s AND original.entity_id=target.entity_id
                LEFT JOIN scene_entities selected ON selected.project_id=pv.project_id
                  AND selected.scene_revision_id=%(scene)s AND selected.entity_id=target.entity_id
                WHERE pv.project_id=%(p)s AND pv.candidate_scene_id=%(original)s
                  AND original.version_id IS DISTINCT FROM selected.version_id) AS target_changed""",
        {
            "p": project,
            "scene": selected_scene_id,
            "original": receipt["scene_revision_id"],
            "change": receipt["change_set_id"],
        },
    ).fetchone()
    if row["reverted"]:
        return "reverted"
    return "changed_since_apply" if row["target_changed"] or not row["on_ancestry"] else "current"


def detail(db, project, field_id):
    record = read_one(db, "field_change_records", "id", project, field_id)
    application = db.execute(
        "SELECT document FROM field_change_applications WHERE project_id=%s AND field_id=%s",
        (project, field_id),
    ).fetchone()
    status = "never_applied"
    if application:
        branch = read_one(db, "branches", "branch_id", project, record["branch_id"])
        status = design_state(
            db, project, application["document"]["receipt"], branch["head_revision_id"]
        )
    return checked(
        "FieldChangeRecord",
        {
            "project_id": project,
            "field_id": field_id,
            "branch_id": record["branch_id"],
            "version": record["version"],
            "revision_id": record["revision_id"],
            "review_status": record["review_status"],
            "action_status": record["action_status"],
            "design_status": status,
            "revisions": history(db, "field_change_revisions", project, field_id),
            "decisions": history(db, "field_change_decisions", project, field_id),
            "actions": history(db, "field_change_actions", project, field_id),
            "application": application["document"] if application else None,
        },
    )


def list_records(db, project, branch, cursor, limit):
    read_one(db, "branches", "branch_id", project, branch)
    rows = db.execute(
        """SELECT id FROM field_change_records WHERE project_id=%s
                      AND branch_id=%s AND id>%s ORDER BY id LIMIT %s""",
        (project, branch, cursor or "", limit + 1),
    ).fetchall()
    return checked(
        "FieldChangePage",
        {
            "items": [detail(db, project, r["id"]) for r in rows[:limit]],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
        },
    )


def validate_proof(db, project, proof):
    evidence = set(proof["evidence_ids"])
    evidence.update(m["evidence_id"] for m in proof["measurements"] if m.get("evidence_id"))
    refs = References(db, project)
    source_ids = set(proof["photo_version_ids"])
    for identifier in evidence:
        source_ids.add(refs.doc("evidence", identifier)["source_version_id"])
    policy = db.execute(
        "SELECT document->>'data_policy' AS policy FROM projects WHERE project_id=%s", (project,)
    ).fetchone()["policy"]
    for source_id in source_ids:
        source = refs.source(source_id)
        if source_id in proof["photo_version_ids"] and source["kind"] != "image":
            raise Problem(
                422, "FIELD_EXPECTED_PHOTO", "Select a version of an image for a site photograph."
            )
        if policy == "synthetic_only" and not source["synthetic"]:
            raise Problem(
                403, "SOURCE_POLICY_DENIED", "This project excludes non-synthetic source material."
            )


def current_basis(branch, request):
    if (
        branch["active_review_context_id"] != request["base_review_context_id"]
        or branch["active_impact_basis_version_id"] != request["impact_basis_version_id"]
    ):
        conflict("The branch design or business basis has changed. Review a new request revision.")


def bound_impact(db, project, branch, request, actor):
    report = impact_jobs.result_view(db, project, request["impact_run_id"])
    pins = report["pins"]
    if (
        report["freshness"] != "candidate"
        or report["branch_id"] != branch["branch_id"]
        or pins["base_review_context_id"] != request["base_review_context_id"]
        or pins["impact_basis_version_id"] != request["impact_basis_version_id"]
        or pins["branch_version"] != branch["branch_version"]
    ):
        conflict(
            "Select a current impact run for this exact branch, request base and business basis."
        )
    impact_pins.authorize(db, project, actor, pins)
    preview = read_one(db, "previews", "preview_id", project, pins["preview_id"])["document"]
    changed = set(preview["changed_entity_ids"])
    if not changed or changed - set(request["target_entity_ids"]):
        conflict("The preview changes entities outside the field request's stated scope.")
    return report


def revise(db, project, actor, supplied, body, field_id=None):
    data = dict(checked("ReviseFieldChange" if field_id else "CreateFieldChange", body))
    if field_id:
        current = head(db, project, field_id, supplied, data.pop("revision_id"))
        if db.execute(
            "SELECT 1 FROM field_change_applications WHERE project_id=%s AND field_id=%s",
            (project, field_id),
        ).fetchone():
            conflict("Open a new field request for changes after an applied decision.")
        branch_id = current["branch_id"]
    else:
        current = None
        branch_id = data.pop("branch_id")
        field_id = str(uuid4())
    branch = read_one(db, "branches", "branch_id", project, branch_id)
    if current is None:
        etag(branch["branch_version"], supplied)
    current_basis(branch, data)
    refs = References(db, project, context_id=data["base_review_context_id"])
    for entity in data["target_entity_ids"]:
        refs.local("scene_entity", entity)
    validate_proof(db, project, data)
    if data.get("location"):
        stored = read_one(db, "scenes", "scene_revision_id", project, branch["head_revision_id"])
        if data["location"]["frame_version_id"] != stored["frame_version_id"]:
            raise Problem(
                422, "FIELD_LOCATION_FRAME", "Use the coordinate frame of the selected design."
            )
    data.setdefault("location", None)
    data.setdefault("impact_run_id", None)
    report = bound_impact(db, project, branch, data, actor) if data["impact_run_id"] else None
    version = current["version"] + 1 if current else 1
    rid = str(uuid4())
    document = checked(
        "FieldChangeRevision",
        {
            **data,
            "revision_id": rid,
            "previous_revision_id": current["revision_id"] if current else None,
            "version": version,
            "actor": actor,
            "created_at": now(),
            "branch_version": branch["branch_version"],
            "base_scene_revision_id": branch["head_revision_id"],
        },
    )
    if current is None:
        insert_row(
            db,
            "field_change_records",
            {
                "project_id": project,
                "id": field_id,
                "branch_id": branch_id,
                "revision_id": rid,
                "version": version,
                "review_status": "draft",
                "action_status": "not_reported",
            },
        )
    else:
        previous = revision_document(db, project, field_id, current["revision_id"])
        same_site = (
            set(previous["target_entity_ids"]) == set(data["target_entity_ids"])
            and previous["location"] == data["location"]
            and previous["base_scene_revision_id"] == branch["head_revision_id"]
        )
        action_status = current["action_status"] if same_site else "not_reported"
        db.execute(
            """UPDATE field_change_records SET revision_id=%s,version=%s,review_status='draft',action_status=%s
                   WHERE project_id=%s AND id=%s""",
            (rid, version, action_status, project, field_id),
        )
    insert_row(
        db,
        "field_change_revisions",
        {
            "project_id": project,
            "field_id": field_id,
            "id": rid,
            "version": version,
            "parent_id": document["previous_revision_id"],
            "context_id": data["base_review_context_id"],
            "basis_id": data["impact_basis_version_id"],
            "impact_run_id": data["impact_run_id"],
            "document": Jsonb(document),
        },
    )
    if report:
        change = report["pins"]["change_set_id"]
        db.execute(
            """INSERT INTO field_change_links(project_id,change_set_id,field_id) VALUES (%s,%s,%s)
                   ON CONFLICT DO NOTHING""",
            (project, change, field_id),
        )
        if (
            read_one(db, "field_change_links", "change_set_id", project, change)["field_id"]
            != field_id
        ):
            conflict("This change set is already owned by another field request.")
    return detail(db, project, field_id)


def action(db, project, actor, field_id, supplied, body):
    report = checked("ReportFieldAction", body)
    current = head(db, project, field_id, supplied, report["revision_id"])
    prior = current["action_status"]
    status = report["status"]
    if status == "verified":
        if prior != "reported_done" or not (
            report["photo_version_ids"] or any(m.get("evidence_id") for m in report["measurements"])
        ):
            conflict(
                "Verification requires a completion report and a site photograph or source-backed measurement."
            )
    elif prior == "verified" or (
        status == "not_started" and prior not in ("not_reported", "not_started")
    ):
        conflict("The reported action cannot make this transition.")
    validate_proof(db, project, report)
    version = current["version"] + 1
    document = checked(
        "FieldActionReport",
        {
            **report,
            "action_id": str(uuid4()),
            "actor": actor,
            "created_at": now(),
            "version": version,
        },
    )
    insert_row(
        db,
        "field_change_actions",
        {
            "project_id": project,
            "field_id": field_id,
            "revision_id": report["revision_id"],
            "id": document["action_id"],
            "version": version,
            "document": Jsonb(document),
        },
    )
    db.execute(
        "UPDATE field_change_records SET action_status=%s, version=%s WHERE project_id=%s AND id=%s",
        (status, version, project, field_id),
    )
    return detail(db, project, field_id)


def approved_changes(db, project, branch_id, context_id):
    """Only product-approved and applied requests in this branch's selected design lineage."""
    selected_scene_id = read_one(db, "contexts", "review_context_id", project, context_id)[
        "scene_revision_id"
    ]
    rows = db.execute(
        """WITH RECURSIVE lineage(scene_id) AS (
        SELECT scene_revision_id FROM contexts WHERE project_id=%(p)s AND review_context_id=%(ctx)s
        UNION SELECT s.parent_revision_id FROM scenes s JOIN lineage l ON s.scene_revision_id=l.scene_id
        WHERE s.project_id=%(p)s AND s.parent_revision_id IS NOT NULL)
        SELECT a.field_id,a.revision_id,a.decision_id,a.receipt_id,r.document AS revision,
               d.document AS decision, a.document->'receipt' AS receipt
        FROM field_change_applications a JOIN field_change_records f ON f.project_id=a.project_id AND f.id=a.field_id
        JOIN field_change_revisions r ON r.project_id=a.project_id AND r.field_id=a.field_id AND r.id=a.revision_id
        JOIN field_change_decisions d ON d.project_id=a.project_id AND d.field_id=a.field_id AND d.id=a.decision_id
        JOIN lineage l ON l.scene_id=a.document->'receipt'->>'scene_revision_id'
        WHERE a.project_id=%(p)s AND f.branch_id=%(branch)s AND d.document->>'status'='approved'
        ORDER BY a.event_sequence""",
        {"p": project, "ctx": context_id, "branch": branch_id},
    ).fetchall()
    return [
        {
            **{k: r[k] for k in ("field_id", "revision_id", "decision_id", "receipt_id")},
            **{
                k: r["receipt"][k]
                for k in ("review_context_id", "scene_revision_id", "change_set_id")
            },
            **{
                k: r["decision"][k]
                for k in ("base_review_context_id", "candidate_review_context_id")
            },
            **{k: r["revision"][k] for k in ("impact_run_id", "target_entity_ids", "evidence_ids")},
            "design_status": status,
        }
        for r in rows
        if (status := design_state(db, project, r["receipt"], selected_scene_id)) != "reverted"
    ]
