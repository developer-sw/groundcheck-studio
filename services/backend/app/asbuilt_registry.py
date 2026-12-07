"""Publish bounded submissions and bind a run to its approved design lineage."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import asbuilt_approvals, impact_pins, spatial_jobs
from .foundation_refs import document, now
from .store import Problem, checked, digest, insert_row, read_one


def newest_mapping(db, project, branch_id, series_id):
    return db.execute(
        """SELECT id FROM as_built_mappings WHERE project_id=%s AND branch_id=%s
        AND series_id=%s ORDER BY sequence DESC LIMIT 1""",
        (project, branch_id, series_id),
    ).fetchone()


def publish_mapping(db, project, actor, body, etag):
    from .asbuilt_sources import prepare

    checked("AsBuiltMappingInput", body)
    branch_id, cid = body["branch_id"], body["review_context_id"]
    asbuilt_approvals.current_branch(db, project, branch_id, cid, etag)
    spatial_jobs.authorize_run(db, project, actor, cid, None)
    prior = newest_mapping(db, project, branch_id, body["series_id"])
    if body["supersedes_mapping_id"] != (prior["id"] if prior else None):
        raise Problem(
            409,
            "MAPPING_SUPERSEDED",
            "Open the latest version of this submission before replacing it.",
        )
    prepared = prepare(db, project, body)
    identifier = str(uuid4())
    # Mapping sequence is scoped to this submission series.
    version = (
        1 if not prior else document(db, project, "as_built_mappings", prior["id"])["sequence"] + 1
    )
    doc = {
        **prepared,
        "project_id": project,
        "mapping_id": identifier,
        "sequence": version,
        "reviewed_by": actor,
        "created_at": now(),
    }
    doc = checked("AsBuiltMappingVersion", {**doc, "sha256": digest(doc)})
    insert_row(
        db,
        "as_built_mappings",
        {
            "project_id": project,
            "id": identifier,
            "branch_id": branch_id,
            "context_id": cid,
            "series_id": body["series_id"],
            "supersedes_id": body["supersedes_mapping_id"],
            "document": Jsonb(doc),
        },
    )
    for source in doc["sources"]:
        insert_row(
            db,
            "as_built_sources",
            {
                "project_id": project,
                "mapping_id": identifier,
                "source_id": source["source_version_id"],
                "import_id": source["import_result_id"],
            },
        )
    source_policy(db, project, identifier)
    return doc


def source_policy(db, project, mapping_id):
    if db.execute(
        """SELECT 1 FROM as_built_sources f JOIN source_versions s
       ON (s.project_id,s.id)=(f.project_id,f.source_id) JOIN projects p ON p.project_id=f.project_id
       WHERE f.project_id=%s AND f.mapping_id=%s AND p.document->>'data_policy'='synthetic_only'
       AND s.document->>'synthetic'='false' LIMIT 1""",
        (project, mapping_id),
    ).fetchone():
        raise Problem(
            403,
            "SOURCE_POLICY_DENIED",
            "This submission contains a source outside the project's data policy.",
        )


def allowed(db, project, actor, pins):
    spatial_jobs.authorize_run(db, project, actor, pins["review_context_id"], None)
    source_policy(db, project, pins["mapping_id"])
    if basis_id := pins["impact_basis_version_id"]:
        basis = read_one(db, "impact_basis_versions", "id", project, basis_id)
        impact_pins.authorize_business_manifest(db, project, basis["manifest_id"])

    for item in pins["applied_changes"]:
        if item["impact_run_id"]:
            run = read_one(db, "change_impact_runs", "id", project, item["impact_run_id"])
            impact_pins.authorize(db, project, actor, run["pins"])
    evidence_ids = [e for item in pins["applied_changes"] for e in item["evidence_ids"]]
    if (
        evidence_ids
        and db.execute(
            """SELECT 1 FROM evidence e JOIN source_versions s
       ON s.project_id=e.project_id AND s.id=e.document->>'source_version_id'
       JOIN projects p ON p.project_id=e.project_id
       WHERE e.project_id=%s AND e.id=ANY(%s) AND p.document->>'data_policy'='synthetic_only'
       AND s.document->>'synthetic'='false' LIMIT 1""",
            (project, evidence_ids),
        ).fetchone()
    ):
        raise Problem(
            403, "SOURCE_POLICY_DENIED", "A field-change source falls outside the project policy."
        )


def pin(db, project, body, etag):
    from .field_changes import approved_changes

    checked("CreateAsBuiltReview", body)
    bid, cid = body["branch_id"], body["review_context_id"]
    branch = asbuilt_approvals.current_branch(db, project, bid, cid, etag)
    approval = read_one(db, "planning_approvals", "id", project, body["approval_id"])
    latest = asbuilt_approvals.latest(db, project, bid, cid)
    basis_id = branch["active_impact_basis_version_id"]
    if (
        not latest
        or latest["id"] != approval["id"]
        or approval["document"]["decision"] == "changes_requested"
        or approval["branch_version"] != branch["branch_version"]
        or approval["basis_id"] != basis_id
    ):
        raise Problem(
            409,
            "STALE_DESIGN_APPROVAL",
            "Select a current planning approval for this branch and business basis.",
        )
    if body["impact_basis_version_id"] != basis_id:
        raise Problem(409, "STALE_IMPACT_BASIS", "The reviewed business basis changed.")
    mapping = document(db, project, "as_built_mappings", body["mapping_id"])
    if (mapping["branch_id"], mapping["review_context_id"]) != (bid, cid):
        raise Problem(
            409, "MAPPING_CONTEXT_MISMATCH", "Review the selected mapping against this design."
        )
    if newest_mapping(db, project, bid, mapping["series_id"])["id"] != mapping["mapping_id"]:
        raise Problem(
            409, "MAPPING_SUPERSEDED", "Use the latest submission in this document series."
        )
    changes = approved_changes(db, project, bid, cid)
    if set(body["field_decision_ids"]) != {item["decision_id"] for item in changes}:
        raise Problem(
            422,
            "APPROVED_CHANGES_MISMATCH",
            "Select exactly the approved, applied changes in this design history.",
        )
    ctx = read_one(db, "contexts", "review_context_id", project, cid)
    scene_row = read_one(db, "scenes", "scene_revision_id", project, ctx["scene_revision_id"])
    basis = document(db, project, "impact_basis_versions", basis_id) if basis_id else {}
    return {
        **body,
        "branch_version": branch["branch_version"],
        "scene_revision_id": ctx["scene_revision_id"],
        "prior_scene_revision_id": scene_row["parent_revision_id"],
        "approval": approval["document"],
        "applied_changes": changes,
        "graph_version_id": basis.get("graph_version_id"),
        "impact_basis_sha256": basis.get("sha256"),
        "graph_sha256": basis.get("graph_sha256"),
        "context": ctx,
        "mapping_sha256": mapping["sha256"],
        "series_id": mapping["series_id"],
        "source_manifest_version_id": ctx["source_manifest_version_id"],
        "source_hashes": {s["source_version_id"]: s["source_sha256"] for s in mapping["sources"]},
    }


def fresh(db, project, pins):
    branch = read_one(db, "branches", "branch_id", project, pins["branch_id"])
    if (
        branch["active_review_context_id"],
        branch["branch_version"],
        branch["active_impact_basis_version_id"],
    ) != (pins["review_context_id"], pins["branch_version"], pins["impact_basis_version_id"]):
        return "stale"
    if (
        newest_mapping(db, project, pins["branch_id"], pins["series_id"])["id"]
        != pins["mapping_id"]
    ):
        return "stale"
    approval = asbuilt_approvals.latest(db, project, pins["branch_id"], pins["review_context_id"])
    return "current" if approval and approval["id"] == pins["approval_id"] else "stale"
