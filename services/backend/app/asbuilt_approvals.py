"""Planning decisions pin authoritative E07 checks on the saved branch."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import spatial_jobs
from .foundation_refs import now
from .store import Problem, checked, insert_row, read_one

REVIEWERS = ("owner", "reviewer")


def require_etag(etag, version):
    if etag is None:
        raise Problem(
            428, "ETAG_REQUIRED", "Send the version you reviewed in If-Match."
        )
    if etag != f'"{version}"':
        raise Problem(
            412, "ETAG_MISMATCH", "The reviewed version changed. Reload its history."
        )


def current_branch(db, project, branch_id, context_id, etag):
    branch = read_one(db, "branches", "branch_id", project, branch_id)
    require_etag(etag, branch["branch_version"])
    if branch["active_review_context_id"] != context_id:
        raise Problem(
            409, "STALE_CONTEXT", "Select the current saved design on this branch."
        )
    return branch


def record(db, project, actor, body, etag):
    checked("CreateApproval", body)
    context_id, branch_id = body["review_context_id"], body["branch_id"]
    branch = current_branch(db, project, branch_id, context_id, etag)
    spatial_jobs.authorize_run(db, project, actor, context_id, None)
    if not body["reason"].strip() or not body["check_run_ids"]:
        raise Problem(
            422,
            "CHECK_REQUIRED",
            "Select a completed design check and record the decision reason.",
        )
    adverse, hard = set(), set()
    for identifier in body["check_run_ids"]:
        run = read_one(db, "spatial_runs", "id", project, identifier)
        if (run["kind"], run["branch_id"], run["context_id"]) != (
            spatial_jobs.CHECK,
            branch_id,
            context_id,
        ):
            raise Problem(
                422, "INVALID_CHECK", "Use checks from this saved design and branch."
            )
        report = read_one(db, "spatial_results", "run_id", project, identifier)[
            "document"
        ]
        for item in report["findings"]:
            if item["outcome"] in ("fail", "unknown"):
                adverse.add(item["finding_id"])
                if item["enforcement"] == "hard":
                    hard.add(item["finding_id"])
    acknowledged = set(body["unresolved_finding_ids"])
    from .review_snapshot import capture

    snapshot = capture(db, project, actor, body)
    from .store import digest

    generation = snapshot["records"].get("generation", {})
    selected = next(
        (
            a
            for a in generation.get("alternatives", [])
            if a["alternative_id"] == generation["selected_id"]
        ),
        None,
    )
    conditions = sorted(hard)
    if (
        selected
        and body["decision"] in ("approved_for_planning", "approved_with_conditions")
        and selected["preview"]["candidate_scene_revision_id"]
        != branch["head_revision_id"]
    ):
        raise Problem(
            422,
            "ALTERNATIVE_NOT_ADOPTED",
            "Approve the saved branch that contains the selected layout.",
        )
    if selected and selected["constraint_status"] != "satisfied":
        conditions.append("선택한 후보의 필수 조건 " + selected["constraint_status"])
    if body["decision"] == "approved_for_planning" and conditions:
        raise Problem(
            422,
            "UNRESOLVED_CHECKS",
            "A complete planning approval requires reviewed mandatory conditions.",
        )
    if not hard <= acknowledged <= adverse or (
        body["decision"] == "approved_for_planning" and acknowledged
    ):
        raise Problem(
            422,
            "UNRESOLVED_CHECKS",
            "Record outstanding hard findings and review conditions before approval.",
        )
    value = checked(
        "Approval",
        {k: v for k, v in body.items() if k != "branch_id"}
        | {
            "approval_id": str(uuid4()),
            "project_id": project,
            "actor_user_id": actor,
            "created_at": now(),
            "branch_id": branch_id,
            "branch_version": branch["branch_version"],
            "impact_basis_version_id": branch["active_impact_basis_version_id"],
            "graph_version_id": (snapshot["business_basis"] or {}).get(
                "graph_version_id"
            ),
            "conditions": conditions,
            "reviewed_input_sha256": digest(snapshot),
            "record_versions": {k: digest(v) for k, v in snapshot["records"].items()},
            "reviewer_user_ids": sorted(
                {
                    actor,
                    *[
                        u
                        for r in snapshot["records"]["review_requests"]
                        for u in r["reviewer_user_ids"]
                    ],
                }
            ),
            "reviewed_record_ids": {
                "source_versions": snapshot["sources_used"],
                "contexts": snapshot["contexts_used"],
                "field_decisions": [
                    d["decision_id"]
                    for f in snapshot["records"]["field_changes"]
                    for d in f["decisions"]
                ],
                "field_actions": [
                    d["action_id"]
                    for f in snapshot["records"]["field_changes"]
                    for d in f["actions"]
                ],
                "as_built_notes": [
                    n["note_id"]
                    for r in snapshot["records"]["as_built"]
                    for n in r["notes"]
                ],
                "findings": sorted(
                    {
                        f["finding_id"]
                        for r in snapshot["spatial"]
                        for f in r["result"].get("findings", [])
                    }
                ),
            },
        },
    )
    insert_row(
        db,
        "planning_approvals",
        {
            "project_id": project,
            "id": value["approval_id"],
            "branch_id": branch_id,
            "context_id": context_id,
            "branch_version": branch["branch_version"],
            "basis_id": branch["active_impact_basis_version_id"],
            "document": Jsonb(value),
        },
    )
    return value


def latest(db, project, branch_id, context_id):
    return db.execute(
        """SELECT * FROM planning_approvals WHERE project_id=%s AND branch_id=%s
        AND context_id=%s ORDER BY sequence DESC LIMIT 1""",
        (project, branch_id, context_id),
    ).fetchone()
