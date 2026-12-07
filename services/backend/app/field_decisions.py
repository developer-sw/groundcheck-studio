"""Review and apply one exact revision through the ordinary ChangeSet engine."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import commands, field_changes
from .access import authorize
from .foundation_refs import now
from .store import Problem, checked, digest, insert_row, read_one

ALLOWED = {
    "draft": {"submitted", "withdrawn"},
    "submitted": {"in_review", "withdrawn"},
    "in_review": {"approved", "rejected", "withdrawn"},
}
PINS = ("preview_id", "payload_sha256", "candidate_sha256")


def matching_run(db, project, branch, revision, actor):
    if revision["impact_run_id"] is None:
        field_changes.conflict("Attach the reviewed impact run in a new request revision.")
    field_changes.current_basis(branch, revision)
    if branch["branch_version"] != revision["branch_version"]:
        field_changes.conflict("The branch has changed since this request revision.")
    return field_changes.bound_impact(db, project, branch, revision, actor)


def decide(db, project, actor, field_id, supplied, body):
    choice = checked("DecideFieldChange", body)
    current = field_changes.head(db, project, field_id, supplied, choice["revision_id"])
    status = choice["status"]
    if status not in ALLOWED.get(current["review_status"], set()):
        field_changes.conflict("This review status transition is unavailable.")
    revision = field_changes.revision_document(db, project, field_id, current["revision_id"])
    version = current["version"] + 1
    decision = {
        **choice,
        "decision_id": str(uuid4()),
        "version": version,
        "actor": actor,
        "created_at": now(),
        "impact_run_id": revision["impact_run_id"],
        "preview_id": None,
        "payload_sha256": None,
        "candidate_sha256": None,
        "candidate_review_context_id": None,
        "change_set_id": None,
        "impact_basis_version_id": revision["impact_basis_version_id"],
        "base_review_context_id": revision["base_review_context_id"],
        "impact_result_sha256": None,
        "review_notes": choice.get("review_notes", []),
    }
    if status == "approved":
        branch = read_one(db, "branches", "branch_id", project, current["branch_id"])
        run = matching_run(db, project, branch, revision, actor)
        pins = run["pins"]
        if choice.get("impact_run_id") != run["run_id"] or any(
            choice.get(k) != pins[k] for k in PINS
        ):
            field_changes.conflict(
                "Approve the exact impact run and candidate hashes shown for this field revision."
            )
        findings = run["graph"]["findings"]
        reviewed = [n["finding_index"] for n in decision["review_notes"]]
        required = {
            n
            for n, f in enumerate(findings)
            if f["status"] in ("mismatch", "missing", "unverified")
        }
        if (
            len(set(reviewed)) != len(reviewed)
            or any(n >= len(findings) for n in reviewed)
            or required - set(reviewed)
        ):
            raise Problem(
                422,
                "FIELD_REVIEW_INCOMPLETE",
                "Record the disposition of each mismatch or unresolved finding.",
            )
        decision.update(
            {k: pins[k] for k in (*PINS, "candidate_review_context_id", "change_set_id")}
        )
        decision["impact_result_sha256"] = digest(
            {k: run[k] for k in ("graph", "economics", "schedule")}
        )
    else:
        if any(choice.get(k) is not None for k in ("impact_run_id", *PINS)) or choice.get(
            "review_notes"
        ):
            raise Problem(
                422,
                "FIELD_DECISION_PINS",
                "Only an approval may attest to a reviewed candidate and findings.",
            )
        if status in ("submitted", "in_review"):
            branch = read_one(db, "branches", "branch_id", project, current["branch_id"])
            field_changes.current_basis(branch, revision)
            if branch["branch_version"] != revision["branch_version"]:
                field_changes.conflict("Revise the request against the current branch.")
    checked("FieldChangeDecision", decision)
    insert_row(
        db,
        "field_change_decisions",
        {
            "project_id": project,
            "field_id": field_id,
            "revision_id": current["revision_id"],
            "id": decision["decision_id"],
            "version": version,
            "impact_run_id": decision["impact_run_id"],
            "preview_id": decision["preview_id"],
            "document": Jsonb(decision),
        },
    )
    db.execute(
        "UPDATE field_change_records SET review_status=%s,version=%s WHERE project_id=%s AND id=%s",
        (status, version, project, field_id),
    )
    return field_changes.detail(db, project, field_id)


def require_apply_path(db, project, change_id, field_decision_id):
    # Earlier-schema migration tests exercise the real command engine on historical snapshots.
    if (
        db.execute(
            "SELECT to_regclass(format('%I.field_change_links',current_schema())) AS links"
        ).fetchone()["links"]
        is None
    ):
        return
    link = db.execute(
        "SELECT field_id FROM field_change_links WHERE project_id=%s AND change_set_id=%s",
        (project, change_id),
    ).fetchone()
    if not link:
        if field_decision_id is not None:
            field_changes.conflict("This change set does not belong to the field decision.")
        return
    if (
        not field_decision_id
        or not db.execute(
            """SELECT 1 FROM field_change_records r
        JOIN field_change_decisions d ON d.project_id=r.project_id AND d.field_id=r.id AND d.revision_id=r.revision_id
        WHERE r.project_id=%s AND r.id=%s AND r.review_status='approved' AND d.id=%s
        AND d.document->>'status'='approved' AND d.document->>'change_set_id'=%s""",
            (project, link["field_id"], field_decision_id, change_id),
        ).fetchone()
    ):
        field_changes.conflict("Apply this bound candidate from the approved field request.")


def apply(db, project, actor, field_id, supplied, body):
    approved = checked("ApplyFieldChange", body)
    current = field_changes.head(db, project, field_id, supplied, approved["revision_id"])
    if current["review_status"] != "approved":
        field_changes.conflict("This request revision has no current approval.")
    if db.execute(
        "SELECT 1 FROM field_change_applications WHERE project_id=%s AND field_id=%s",
        (project, field_id),
    ).fetchone():
        field_changes.conflict("The approved field change was already applied.")
    found = db.execute(
        """SELECT document FROM field_change_decisions
        WHERE project_id=%s AND field_id=%s AND revision_id=%s AND id=%s AND document->>'status'='approved'""",
        (project, field_id, current["revision_id"], approved["decision_id"]),
    ).fetchone()
    if not found:
        field_changes.conflict("The approval does not belong to this request and revision.")
    decision = found["document"]
    if authorize(db, project, decision["actor"]) not in field_changes.REVIEWERS:
        raise Problem(
            403,
            "FIELD_APPROVAL_AUTHORITY_REVOKED",
            "The recorded approver no longer has decision authority.",
        )
    branch = read_one(db, "branches", "branch_id", project, current["branch_id"])
    revision = field_changes.revision_document(db, project, field_id, current["revision_id"])
    report = matching_run(db, project, branch, revision, actor)
    pins = report["pins"]
    if (
        report["run_id"] != decision["impact_run_id"]
        or any(decision[k] != pins[k] for k in PINS)
        or digest({k: report[k] for k in ("graph", "economics", "schedule")})
        != decision["impact_result_sha256"]
    ):
        field_changes.conflict("The current candidate differs from the signed review.")
    payload = {k: pins[k] for k in (*PINS, "base_review_context_id")}
    payload["acknowledged_finding_ids"] = []
    branch_etag = f'"{revision["branch_version"]}"'
    change_id = pins["change_set_id"]
    receipt = commands.apply(
        db,
        project,
        actor,
        current["branch_id"],
        change_id,
        branch_etag,
        payload,
        field_decision_id=decision["decision_id"],
    )
    # Keep the ordinary Apply ledger/event available to E10/E11 and other command consumers.
    canonical = {
        "branch_id": current["branch_id"],
        "change_set_id": change_id,
        "body": payload,
        "if_match": branch_etag,
    }
    key = "field-apply-" + str(uuid4())
    insert_row(
        db,
        "command_receipts",
        {
            "project_id": project,
            "actor": actor,
            "operation": "apply_change_set",
            "key": key,
            "request_sha256": digest(canonical),
            "response": Jsonb(receipt),
        },
    )
    version = current["version"] + 1
    document = checked(
        "FieldChangeApplication",
        {**approved, "actor": actor, "created_at": now(), "version": version, "receipt": receipt},
    )
    insert_row(
        db,
        "field_change_applications",
        {
            "project_id": project,
            "field_id": field_id,
            "revision_id": approved["revision_id"],
            "decision_id": approved["decision_id"],
            "receipt_id": receipt["receipt_id"],
            "event_sequence": receipt["event_sequence"],
            "actor": actor,
            "operation": "apply_change_set",
            "key": key,
            "document": Jsonb(document),
        },
    )
    db.execute(
        "UPDATE field_change_records SET version=%s WHERE project_id=%s AND id=%s",
        (version, project, field_id),
    )
    return field_changes.detail(db, project, field_id)
