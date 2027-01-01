"""Choose a saved baseline or explicitly fork an editable study from a pinned context."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import generation_inputs, impact_pins, spatial_jobs
from .foundation_refs import document, now
from .store import Problem, branch_document, checked, insert_row, read_one
from .workspace import page

RESTRICTED_CAD = """EXISTS (
    SELECT 1 FROM source_manifests m JOIN cad_bundle_members member ON member.project_id=m.project_id
    AND m.document->'cad_bundle_ids' ? member.bundle_id
    LEFT JOIN cad_conversions conv ON conv.project_id=member.project_id AND conv.id=member.conversion_id
    JOIN source_versions source ON source.project_id=member.project_id AND source.id IN (member.source_id,conv.original_id)
    WHERE m.project_id=c.project_id AND m.id=c.source_manifest_version_id AND source.document->>'synthetic'='false'
)"""

# A branch can still point to a generated scene after its evaluation was applied
# or forked. The source policy covers that scene and the branch's current basis.
VISIBLE = f"""
SELECT b.*, COALESCE(a.id=b.branch_id,false) AS is_evaluated,
       CASE WHEN b.branch_id='branch_main' THEN 0 WHEN a.id=b.branch_id THEN 2 ELSE 1 END AS priority
FROM branches b JOIN projects p USING(project_id)
JOIN contexts c ON c.project_id=b.project_id AND c.review_context_id=b.active_review_context_id
LEFT JOIN impact_basis_versions basis ON basis.project_id=b.project_id AND basis.id=b.active_impact_basis_version_id
LEFT JOIN previews v ON v.project_id=b.project_id AND v.candidate_context_id=b.active_review_context_id
LEFT JOIN generation_alternatives a ON a.project_id=v.project_id AND a.preview_id=v.preview_id
LEFT JOIN generation_runs r ON r.project_id=a.project_id AND r.id=a.run_id
WHERE b.project_id=%s AND (p.document->>'data_policy'<>'synthetic_only' OR (
    NOT EXISTS (
        SELECT 1 FROM source_manifests m JOIN source_versions s
        ON s.project_id=m.project_id AND m.document->'source_version_ids' ? s.id
        WHERE m.project_id=b.project_id AND m.id IN (c.source_manifest_version_id,basis.manifest_id)
        AND s.document->>'synthetic'='false')
    AND NOT {RESTRICTED_CAD} AND (r.id IS NULL OR {generation_inputs.READ_POLICY})
))"""


def visible_branch(db, project, bid):
    row = db.execute(
        f"SELECT * FROM ({VISIBLE}) branches WHERE branch_id=%s", (project, bid)
    ).fetchone()
    if row:
        return row
    read_one(db, "branches", "branch_id", project, bid)
    raise Problem(
        403,
        "SOURCE_POLICY_DENIED",
        "The current project policy excludes this branch's sources.",
    )


def list_branches(db, project, cursor, limit):
    priority = visible_branch(db, project, cursor)["priority"] if cursor else -1
    rows = db.execute(
        f"""SELECT * FROM ({VISIBLE}) branches WHERE (priority,branch_id)>(%s,%s)
            ORDER BY priority,branch_id LIMIT %s""",
        (project, priority, cursor or "", limit + 1),
    )
    return page([branch_document(row) for row in rows], limit, "branch_id")


def authorize_source(db, project, actor, cid):
    spatial_jobs.authorize_run(db, project, actor, cid, None)
    generation_inputs.authorize_resource(db, project, "context", cid)
    if db.execute(
        f"""SELECT 1 FROM contexts c JOIN projects p USING(project_id)
            WHERE c.project_id=%s AND c.review_context_id=%s AND p.document->>'data_policy'='synthetic_only'
            AND {RESTRICTED_CAD}""",
        (project, cid),
    ).fetchone():
        raise Problem(
            403,
            "SOURCE_POLICY_DENIED",
            "The project policy excludes a CAD bundle source.",
        )


def create(db, project, actor, body):
    checked("CreateBranch", body)
    name = body["name"].strip()
    if not name:
        raise Problem(422, "INVALID_INPUT", "Use a visible branch name.")
    cid, bid, version = (
        body["from_review_context_id"],
        body.get("from_branch_id"),
        body.get("from_branch_version"),
    )
    if version is not None and not bid:
        raise Problem(
            422, "INVALID_REFERENCE", "A source branch version requires its branch ID."
        )
    ctx = read_one(db, "contexts", "review_context_id", project, cid)
    authorize_source(db, project, actor, cid)
    if bid:
        source = visible_branch(db, project, bid)
        if version is not None and version != source["branch_version"]:
            raise Problem(
                412,
                "ETAG_MISMATCH",
                "The source branch changed. Review its current version.",
            )
    parents = db.execute(
        """SELECT b.*, EXISTS(SELECT 1 FROM generation_alternatives a WHERE a.project_id=b.project_id
           AND a.id=b.branch_id) AS is_evaluated FROM branch_review_contexts h
           JOIN branches b USING(project_id,branch_id) WHERE h.project_id=%s AND h.context_id=%s
           AND (%s::text IS NULL OR h.branch_id=%s)""",
        (project, cid, bid, bid),
    ).fetchall()
    if not parents:
        raise Problem(
            422,
            "UNREVIEWED_BRANCH_CONTEXT",
            "Choose a saved branch context or an evaluated alternative.",
        )
    evaluated = db.execute(
        """SELECT a.document->>'constraint_status' AS status FROM generation_alternatives a
           JOIN previews v USING(project_id,preview_id) WHERE v.project_id=%s AND v.candidate_context_id=%s""",
        (project, cid),
    ).fetchone()
    if evaluated and evaluated["status"] == "violated":
        raise Problem(
            409,
            "ALTERNATIVE_INFEASIBLE",
            "Resolve the failed mandatory conditions before creating a study.",
        )
    # A ReviewContext alone does not identify the business basis when a branch
    # has advanced. A frozen candidate or a checked live branch version does.
    choices = {
        row["active_impact_basis_version_id"]
        if row["active_review_context_id"] == cid
        and (
            row["is_evaluated"]
            or row["branch_version"] == 1
            or version == row["branch_version"]
        )
        else None
        for row in parents
    }
    inherited = choices.pop() if len(choices) == 1 else None
    if inherited:
        basis = document(db, project, "impact_basis_versions", inherited)
        impact_pins.authorize_business_manifest(
            db, project, basis["source_manifest_version_id"]
        )
    result = {
        "project_id": project,
        "branch_id": str(uuid4()),
        "name": name,
        "active_review_context_id": cid,
        "head_revision_id": ctx["scene_revision_id"],
        "branch_version": 1,
        "active_impact_basis_version_id": inherited,
    }
    insert_row(db, "branches", result)
    if len(parents) == 1:
        from .site_lineage import inherit

        inherit(db, project, (parents[0]["branch_id"], cid), (result["branch_id"], cid))
    if inherited:
        receipt = checked(
            "ImpactBasisReceipt",
            {
                "receipt_id": str(uuid4()),
                "project_id": project,
                "branch_id": result["branch_id"],
                "branch_version": 1,
                "previous_basis_version_id": None,
                "active_impact_basis_version_id": inherited,
                "actor": actor,
                "activated_at": now(),
            },
        )
        insert_row(
            db,
            "impact_basis_activations",
            {
                "project_id": project,
                "branch_id": result["branch_id"],
                "branch_version": 1,
                "previous_basis_id": None,
                "basis_id": inherited,
                "receipt_id": receipt["receipt_id"],
                "document": Jsonb(receipt),
            },
        )
    return branch_document({**result, "is_evaluated": False})


def authorize_replay(db, project, actor, saved):
    visible_branch(db, project, saved["branch_id"])
    cid = saved["active_review_context_id"]
    authorize_source(db, project, actor, cid)
