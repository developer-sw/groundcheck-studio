"""Keep business inputs and their activation history separate from the scene context."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from .foundation_refs import document, invalid, now, save_version
from .store import Problem, checked, digest, editable_branch, read_one


def create(db, p, actor, body):
    checked("CreateImpactBasis", body)
    graph = document(db, p, "dependency_graph_versions", body["graph_version_id"])
    inputs = document(db, p, "economic_input_versions", body["input_version_id"])
    manifest = document(db, p, "source_manifests", body["source_manifest_version_id"])
    if graph["status"] != "published":
        raise Problem(
            409, "GRAPH_NOT_PUBLISHED", "Select a published graph of verified relationships."
        )
    if {graph["source_manifest_version_id"], inputs["source_manifest_version_id"]} != {
        body["source_manifest_version_id"]
    }:
        invalid(
            "BASIS_MANIFEST_MISMATCH",
            "The graph and economic input must use the same business originals.",
        )
    if inputs["scope"] != body["scope"]:
        invalid(
            "BASIS_SCOPE_MISMATCH",
            "The basis must have the scope of the registered economic input.",
        )
    sources = db.execute(
        """SELECT id, document->>'sha256' AS sha256 FROM source_versions
           WHERE project_id=%s AND id=ANY(%s) ORDER BY id""",
        (p, manifest["source_version_ids"]),
    ).fetchall()
    if {r["id"] for r in sources} != set(manifest["source_version_ids"]):
        invalid("MISSING_SOURCE", "The business manifest has a missing source version.")
    value = {
        **body,
        "graph_sha256": graph["sha256"],
        "input_sha256": inputs["sha256"],
        "manifest_sha256": digest({"manifest": manifest, "originals": sources}),
        "created_by": actor,
        "created_at": now(),
    }
    return save_version(
        db,
        p,
        "impact_basis_versions",
        "ImpactBasisVersion",
        "impact_basis_version_id",
        value,
        graph_id=body["graph_version_id"],
        input_id=body["input_version_id"],
        manifest_id=body["source_manifest_version_id"],
    )


def active(db, project, branch_id):
    row = read_one(db, "branches", "branch_id", project, branch_id)
    return checked(
        "BranchImpactBasis",
        {
            k: row[k]
            for k in ("project_id", "branch_id", "branch_version", "active_impact_basis_version_id")
        },
    )


def activate(db, p, actor, branch_id, etag, body):
    editable_branch(db, p, branch_id)
    checked("ActivateImpactBasis", body)
    branch = active(db, p, branch_id)
    if etag is None:
        raise Problem(428, "ETAG_REQUIRED", "Send the current branch ETag.")
    if etag != f'"{branch["branch_version"]}"':
        raise Problem(
            412, "ETAG_MISMATCH", "The branch changed. Reload its scene and business basis."
        )
    target = body["impact_basis_version_id"]
    if target == branch["active_impact_basis_version_id"]:
        raise Problem(409, "BASIS_ALREADY_ACTIVE", "This business basis is already active.")
    if target is not None:
        document(db, p, "impact_basis_versions", target)
    row = db.execute(
        """UPDATE branches SET active_impact_basis_version_id=%s, branch_version=branch_version+1
           WHERE project_id=%s AND branch_id=%s AND branch_version=%s RETURNING branch_version""",
        (target, p, branch_id, branch["branch_version"]),
    ).fetchone()
    if not row:
        raise Problem(412, "ETAG_MISMATCH", "Another command advanced the branch.")
    receipt = checked(
        "ImpactBasisReceipt",
        {
            "receipt_id": str(uuid4()),
            "project_id": p,
            "branch_id": branch_id,
            **row,
            "previous_basis_version_id": branch["active_impact_basis_version_id"],
            "active_impact_basis_version_id": target,
            "actor": actor,
            "activated_at": now(),
        },
    )
    db.execute(
        """INSERT INTO impact_basis_activations
           (project_id,branch_id,branch_version,previous_basis_id,basis_id,receipt_id,document)
           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (
            p,
            branch_id,
            row["branch_version"],
            receipt["previous_basis_version_id"],
            target,
            receipt["receipt_id"],
            Jsonb(receipt),
        ),
    )
    return receipt
