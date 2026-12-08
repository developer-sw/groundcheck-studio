"""Leased comparison of immutable design, mapping and source snapshots."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import asbuilt_registry
from .asbuilt_approvals import require_etag
from .foundation_refs import document, now
from .requirements_extractions import LeaseLost, keep_lease
from .store import Problem, checked, connect, digest, insert_row, read_one

KIND = "as_built_review"
ENGINE = "groundcheck.as_built"
VERSION = "1.1"


def engine_version(db, project, pins):
    cad = db.execute(
        """SELECT 1 FROM scene_entities s JOIN entity_versions e USING(project_id,entity_id,version_id)
           WHERE s.project_id=%s AND s.scene_revision_id=%s
             AND (e.attributes ? 'cad_instance' OR e.attributes ? 'cad_class') LIMIT 1""",
        (project, pins["scene_revision_id"]),
    ).fetchone()
    return "1.2" if cad else VERSION


def enqueue(db, project, actor, body, etag):
    pins = checked("AsBuiltPins", asbuilt_registry.pin(db, project, body, etag))
    asbuilt_registry.allowed(db, project, actor, pins)
    fp = checked(
        "RunFingerprint",
        {
            "engine": ENGINE,
            "engine_version": engine_version(db, project, pins),
            "schema_version": "1.0",
            "execution_mode": "local_rules",
            "model_id": None,
            "prompt_version": None,
            "input_sha256": digest({"project_id": project, "pins": pins}),
        },
    )
    rid = str(uuid4())
    insert_row(
        db,
        "jobs",
        {
            "project_id": project,
            "job_id": rid,
            "kind": KIND,
            "status": "queued",
            "review_context_id": pins["review_context_id"],
        },
    )
    insert_row(
        db,
        "as_built_runs",
        {
            "project_id": project,
            "id": rid,
            "branch_id": pins["branch_id"],
            "actor": actor,
            "context_id": pins["review_context_id"],
            "approval_id": pins["approval_id"],
            "mapping_id": pins["mapping_id"],
            "basis_id": pins["impact_basis_version_id"],
            "pins": Jsonb(pins),
            "fingerprint": Jsonb(fp),
        },
    )
    for change in pins["applied_changes"]:
        insert_row(
            db,
            "as_built_approved_changes",
            {
                "project_id": project,
                "run_id": rid,
                **{k: change[k] for k in ("field_id", "revision_id", "decision_id", "receipt_id")},
            },
        )
    return job_view(db, project, rid)


def job_view(db, project, rid):
    job = read_one(db, "jobs", "job_id", project, rid)
    run = read_one(db, "as_built_runs", "id", project, rid)
    done = job["status"] == "succeeded"
    return checked(
        "Job",
        {
            "project_id": project,
            "job_id": rid,
            "type": KIND,
            "status": job["status"],
            "review_context_id": run["context_id"],
            "attempt": max(1, job["attempt"]),
            "progress_stage": job["status"],
            "result_type": KIND if done else None,
            "result_id": rid if done else None,
            "error_code": job["error_code"],
            "input_sha256": run["fingerprint"]["input_sha256"],
        },
    )


def calculate(db, project, run):
    from .asbuilt_comparison import calculate as compare

    pins = run["pins"]
    mapping = document(db, project, "as_built_mappings", pins["mapping_id"])
    if mapping["sha256"] != pins["mapping_sha256"]:
        raise Problem(
            409, "SNAPSHOT_MISMATCH", "The submitted mapping does not match the reviewed version."
        )
    evidence = {}
    approved_bases = {}
    for item in pins["applied_changes"]:
        if item["design_status"] != "current":
            continue
        for entity in item["target_entity_ids"]:
            evidence.setdefault(entity, []).extend(item["evidence_ids"])
        change = read_one(db, "change_sets", "change_set_id", project, item["change_set_id"])[
            "document"
        ]
        for cmd in change["commands"]:
            entity = cmd.get("entity_id") or cmd.get("entity", {}).get("entity_id")
            if entity:
                evidence.setdefault(entity, []).extend(change.get("evidence_ids", []))
                if entity in item["target_entity_ids"]:
                    approved_bases.setdefault(change["base_scene_revision_id"], set()).add(entity)
    findings = compare(
        db,
        project,
        pins["review_context_id"],
        mapping,
        pins["prior_scene_revision_id"],
        approved_evidence=evidence,
        approved_bases=approved_bases,
    )
    for finding in findings:
        checked("AsBuiltFinding", finding)
    if len({f["finding_id"] for f in findings}) != len(findings):
        raise Problem(
            422, "DUPLICATE_FINDING", "Review mappings produced duplicate finding identifiers."
        )
    return {
        "findings": findings,
        "coverage": {
            state: sum(f["status"] == state for f in findings)
            for state in ("pass", "mismatch", "unknown", "needs_review")
        },
    }


def authorize_run(db, project, run):
    if run["fingerprint"]["engine_version"] != engine_version(db, project, run["pins"]):
        raise Problem(
            409, "ENGINE_VERSION_CHANGED", "Create a new review with the installed engine."
        )
    asbuilt_registry.allowed(db, project, run["actor"], run["pins"])


def run_job(job):
    from .worker import finish

    project, rid = job["project_id"], job["job_id"]
    try:
        with keep_lease(job):
            with connect() as db:
                run = read_one(db, "as_built_runs", "id", project, rid)
                authorize_run(db, project, run)
            with connect() as db:
                result = calculate(db, project, run)
            with connect() as db:
                authorize_run(db, project, run)
                if not finish(db, job, "succeeded"):
                    raise LeaseLost()
                insert_row(
                    db,
                    "as_built_results",
                    {"project_id": project, "run_id": rid, "document": Jsonb(result)},
                )
    except LeaseLost:
        return
    except Exception as exc:  # noqa: BLE001 -- record a safe job failure after rolling back the calculation
        with connect() as db:
            finish(
                db,
                job,
                "failed",
                exc.code if isinstance(exc, Problem) else "AS_BUILT_COMPARISON_FAILED",
            )


def result(db, project, rid):
    run = read_one(db, "as_built_runs", "id", project, rid)
    row = db.execute(
        "SELECT document FROM as_built_results WHERE project_id=%s AND run_id=%s", (project, rid)
    ).fetchone()
    if not row:
        raise Problem(
            409, "RESULT_NOT_READY", "Read the review job for progress or failure details."
        )
    notes = [
        r["document"]
        for r in db.execute(
            "SELECT document FROM as_built_finding_notes WHERE project_id=%s AND run_id=%s ORDER BY revision",
            (project, rid),
        )
    ]
    return checked(
        "AsBuiltReviewRun",
        dict(
            run_id=rid,
            project_id=project,
            branch_id=run["branch_id"],
            freshness=asbuilt_registry.fresh(db, project, run["pins"]),
            pins=run["pins"],
            fingerprint=run["fingerprint"],
            created_at=run["created_at"].isoformat(),
            requested_by=run["actor"],
            notes=notes,
            review_version=len(notes),
            **row["document"],
        ),
    )


def note(db, project, actor, rid, fid, body, etag):
    checked("ReviewAsBuiltFinding", body)
    report = result(db, project, rid)
    require_etag(etag, report["review_version"])
    if report["freshness"] != "current":
        raise Problem(
            409,
            "STALE_REVIEW",
            "Read the historic review and record a new review on the current submission.",
        )
    if not any(f["finding_id"] == fid for f in report["findings"]):
        raise Problem(404, "FINDING_NOT_FOUND", "Select a finding from this exact run.")
    if not body["reason"].strip():
        raise Problem(422, "REASON_REQUIRED", "Record the reviewer's reason.")
    if body["assignee"] is not None:
        read_one(db, "memberships", "user_id", project, body["assignee"])
    rev = report["review_version"] + 1
    item = checked(
        "AsBuiltFindingNote",
        {
            **body,
            "note_id": str(uuid4()),
            "finding_id": fid,
            "revision": rev,
            "actor": actor,
            "created_at": now(),
        },
    )
    insert_row(
        db,
        "as_built_finding_notes",
        {
            "project_id": project,
            "id": item["note_id"],
            "run_id": rid,
            "finding_id": fid,
            "revision": rev,
            "document": Jsonb(item),
        },
    )
    return result(db, project, rid)
