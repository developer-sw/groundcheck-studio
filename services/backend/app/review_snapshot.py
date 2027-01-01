"""Resolve project-scoped records once for a meeting, approval or fixed export."""

from . import (
    asbuilt_jobs,
    asbuilt_registry,
    generation_inputs,
    impact_jobs,
    impact_pins,
    spatial_issues,
    spatial_jobs,
)
from .access import authorize
from .foundation_refs import document
from .store import Problem, read_one
from .study_branches import RESTRICTED_CAD


def mismatch():
    raise Problem(
        422,
        "REVIEW_VERSION_MISMATCH",
        "Choose completed records for the same branch, design and business basis.",
    )


def context_access(db, p, cid):
    generation_inputs.authorize_resource(db, p, "context", cid)
    ctx = read_one(db, "contexts", "review_context_id", p, cid)
    impact_pins.authorize_business_manifest(db, p, ctx["source_manifest_version_id"])
    if db.execute(
        f"""SELECT 1 FROM contexts c JOIN projects p USING(project_id)
            WHERE c.project_id=%s AND c.review_context_id=%s AND p.document->>'data_policy'='synthetic_only'
            AND {RESTRICTED_CAD}""",
        (p, cid),
    ).fetchone():
        raise Problem(
            403,
            "SOURCE_POLICY_DENIED",
            "This CAD source is outside the current policy.",
        )
    return ctx


def owned_context(db, p, bid, cid):
    if not db.execute(
        "SELECT 1 FROM branch_review_contexts WHERE project_id=%s AND branch_id=%s AND context_id=%s",
        (p, bid, cid),
    ).fetchone():
        mismatch()
    return context_access(db, p, cid)


def source_access(db, p, ids):
    if (
        ids
        and db.execute(
            """SELECT 1 FROM source_versions s JOIN projects p USING(project_id)
        WHERE s.project_id=%s AND s.id=ANY(%s) AND s.document->>'synthetic'='false'
        AND p.document->>'data_policy'='synthetic_only'""",
            (p, list(ids)),
        ).fetchone()
    ):
        raise Problem(
            403,
            "SOURCE_POLICY_DENIED",
            "A selected source falls outside the current project policy.",
        )


def references(value):
    """Collect source and evidence references even in linked field work and detector output."""
    evidence, sources = set(), set()
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            for key, v in item.items():
                if key in (
                    "evidence_id",
                    "evidence_ids",
                    "source_version_id",
                    "source_version_ids",
                    "photo_version_ids",
                ):
                    ids = v if isinstance(v, list) else [v]
                    (evidence if key.startswith("evidence") else sources).update(
                        x for x in ids if isinstance(x, str)
                    )
                if isinstance(v, (dict, list)):
                    pending.append(v)
    return evidence, sources


def receipt(db, p, rid, bid=None):
    row = db.execute(
        """SELECT r.response,c.branch_id FROM command_receipts r JOIN events e
        ON e.project_id=r.project_id AND e.review_context_id=r.response->>'review_context_id'
        JOIN change_sets c ON c.project_id=e.project_id AND c.change_set_id=e.change_set_id
        WHERE r.project_id=%s AND r.response->>'receipt_id'=%s AND r.response->>'change_set_id'=e.change_set_id""",
        (p, rid),
    ).fetchone()
    if not row:
        row = db.execute(
            """SELECT a.document->'receipt' AS response,f.branch_id
            FROM field_change_applications a JOIN field_change_revisions r ON (a.project_id,a.revision_id)=(r.project_id,r.id)
            JOIN field_change_records f ON (f.project_id,f.id)=(r.project_id,r.field_id)
            WHERE a.project_id=%s AND a.document->'receipt'->>'receipt_id'=%s""",
            (p, rid),
        ).fetchone()
    if not row or (bid and bid != row["branch_id"]):
        mismatch()
    return row["response"]


def basis_for(db, p, bid, cid, branch, sel):
    if branch["active_review_context_id"] == cid:
        return branch["active_impact_basis_version_id"]
    attested = set()
    for aid in sel.get("approval_ids", []):
        a = read_one(db, "planning_approvals", "id", p, aid)
        if (a["branch_id"], a["context_id"]) != (bid, cid):
            mismatch()
        attested.add(a["basis_id"])
    if run_id := sel.get("generation_run_id"):
        r = read_one(db, "generation_runs", "id", p, run_id)
        if (r["branch_id"], r["context_id"]) == (bid, cid):
            attested.add(r["basis_id"])
    for rid in sel.get("impact_run_ids", []):
        r = read_one(db, "change_impact_runs", "id", p, rid)
        if r["branch_id"] == bid and cid in (
            r["base_context_id"],
            r["candidate_context_id"],
        ):
            attested.add(r["basis_id"])
    for rid in sel.get("as_built_run_ids", []):
        r = read_one(db, "as_built_runs", "id", p, rid)
        if (r["branch_id"], r["context_id"]) == (bid, cid):
            attested.add(r["basis_id"])
    if len(attested) > 1:
        mismatch()
    return next(iter(attested), None)


def selected_records(db, p, bid, cid, basis, sel):
    records = {}
    if any(
        sel.get(k) for k in ("alternative_id", "comparison_id", "generation_run_id")
    ):
        gid = sel.get("generation_run_id")
        if not gid or not sel.get("comparison_id"):
            mismatch()
        generation_inputs.authorize_read(db, p, gid)
        r = read_one(db, "generation_runs", "id", p, gid)
        cmp = read_one(db, "generation_comparisons", "id", p, sel["comparison_id"])
        alt_ids = [x["alternative_id"] for x in cmp["document"]["scores"]]
        if (
            cmp["run_id"] != gid
            or r["basis_id"] != basis
            or sel.get("alternative_id")
            and sel["alternative_id"] not in alt_ids
        ):
            mismatch()
        alts = [document(db, p, "generation_alternatives", aid) for aid in alt_ids]
        adopted = next(
            (
                a
                for a in alts
                if a["alternative_id"] == sel.get("alternative_id")
                and a["preview"]["candidate_review_context_id"] == cid
            ),
            None,
        )
        if not (
            (bid, cid) == (r["branch_id"], r["context_id"])
            or adopted
            and bid in (r["branch_id"], adopted["alternative_id"])
        ):
            mismatch()
        records["generation"] = {
            "id": gid,
            "pins": r["pins"],
            "comparison": cmp["document"],
            "alternatives": alts,
            "selected_id": sel.get("alternative_id"),
        }
    records["impacts"] = []
    for rid in sel.get("impact_run_ids", []):
        run = read_one(db, "change_impact_runs", "id", p, rid)
        if (
            run["basis_id"] != basis
            or run["branch_id"] != bid
            or cid not in (run["candidate_context_id"], run["base_context_id"])
        ):
            mismatch()
        for other in (run["base_context_id"], run["candidate_context_id"]):
            context_access(db, p, other)
        impact_pins.authorize_business_manifest(
            db, p, run["pins"]["source_manifest_version_id"]
        )
        records["impacts"].append(impact_jobs.result_view(db, p, rid))
    records["as_built"] = []
    for rid in sel.get("as_built_run_ids", []):
        r = read_one(db, "as_built_runs", "id", p, rid)
        if (r["branch_id"], r["context_id"], r["basis_id"]) != (bid, cid, basis):
            mismatch()
        asbuilt_registry.source_policy(db, p, r["mapping_id"])
        records["as_built"].append(asbuilt_jobs.result(db, p, rid))
    records["field_changes"] = []
    for rid in sel.get("field_revision_ids", []):
        r = read_one(db, "field_change_revisions", "id", p, rid)
        f = read_one(db, "field_change_records", "id", p, r["field_id"])
        application = db.execute(
            "SELECT document FROM field_change_applications WHERE project_id=%s AND revision_id=%s",
            (p, rid),
        ).fetchone()
        applied = application["document"] if application else None
        if (
            f["branch_id"] != bid
            or r["basis_id"] != basis
            or (
                r["context_id"] != cid
                and (not applied or applied["receipt"]["review_context_id"] != cid)
            )
        ):
            mismatch()
        records["field_changes"].append(
            {
                "revision": r["document"],
                "field_id": r["field_id"],
                "application": applied,
                "actions": [
                    x["document"]
                    for x in db.execute(
                        "SELECT document FROM field_change_actions WHERE project_id=%s AND revision_id=%s ORDER BY version",
                        (p, rid),
                    )
                ],
                "decisions": [
                    x["document"]
                    for x in db.execute(
                        "SELECT document FROM field_change_decisions WHERE project_id=%s AND revision_id=%s ORDER BY version",
                        (p, rid),
                    )
                ],
            }
        )
    records["approvals"] = []
    for aid in sel.get("approval_ids", []):
        r = read_one(db, "planning_approvals", "id", p, aid)
        if (r["branch_id"], r["context_id"], r["basis_id"]) != (bid, cid, basis):
            mismatch()
        approval_access(db, p, r["document"])
        records["approvals"].append(r["document"])
    records["receipts"] = [
        receipt(db, p, rid, bid) for rid in sel.get("receipt_ids", [])
    ]
    if any(r["review_context_id"] != cid for r in records["receipts"]):
        mismatch()
    records["review_requests"] = []
    for rid in sel.get("review_request_ids", []):
        r = read_one(db, "review_requests", "id", p, rid)
        if (r["branch_id"], r["context_id"]) != (bid, cid):
            mismatch()
        records["review_requests"].append(r["document"])
    return records


def approval_access(db, p, decision):
    context_access(db, p, decision["review_context_id"])
    pins = decision.get("reviewed_record_ids", {})
    for cid in pins.get("contexts", []):
        context_access(db, p, cid)
    source_access(db, p, pins.get("source_versions", []))
    basis = decision.get("impact_basis_version_id")
    if basis:
        impact_pins.authorize_business_manifest(
            db,
            p,
            document(db, p, "impact_basis_versions", basis)[
                "source_manifest_version_id"
            ],
        )


def access(db, p, actor, snap):
    authorize(db, p, actor)
    for decision in snap["records"]["approvals"]:
        approval_access(db, p, decision)
    for cid in snap["contexts_used"]:
        context_access(db, p, cid)
    source_access(db, p, snap["sources_used"])
    if gid := snap["selection"].get("generation_run_id"):
        generation_inputs.authorize_read(db, p, gid)
    if snap["business_basis"]:
        impact_pins.authorize_business_manifest(
            db, p, snap["business_basis"]["source_manifest_version_id"]
        )
    if impact := snap.get("inspection_report", {}).get("impact"):
        impact_pins.authorize_business_manifest(
            db, p, impact["pins"]["source_manifest_version_id"]
        )
    for as_built in snap["records"]["as_built"]:
        asbuilt_registry.source_policy(db, p, as_built["pins"]["mapping_id"])


def capture(db, p, actor, body):
    bid = body.get("branch_id", "branch_main")
    cid = body["review_context_id"]
    branch = read_one(db, "branches", "branch_id", p, bid)
    ctx = owned_context(db, p, bid, cid)
    baseline = body.get("baseline_context_id")
    if baseline:
        owned_context(db, p, bid, baseline)
    docs = spatial_jobs.inputs(db, p, cid, baseline)
    sel = body.get("selection", {})
    basis = basis_for(db, p, bid, cid, branch, sel)
    business = document(db, p, "impact_basis_versions", basis) if basis else None
    records = selected_records(db, p, bid, cid, basis, sel)
    checks = body.get("check_run_ids", [])
    physical = body.get("analysis_run_ids", [])
    quantity = body.get("quantity_run_id")
    spatial = []
    contexts = {cid}
    if baseline:
        contexts.add(baseline)
    for kind, ids in [
        (spatial_jobs.CHECK, checks),
        (spatial_jobs.PHYSICAL, physical),
        (spatial_jobs.QUANTITY, [quantity] if quantity else []),
    ]:
        for rid in ids:
            r = read_one(db, "spatial_runs", "id", p, rid)
            if (r["branch_id"], r["context_id"], r["kind"]) != (bid, cid, kind):
                mismatch()
            if r["baseline_id"]:
                if baseline and r["baseline_id"] != baseline:
                    mismatch()
                contexts.add(r["baseline_id"])
            spatial.append(
                {
                    "kind": kind,
                    "id": rid,
                    "baseline_context_id": r["baseline_id"],
                    "result": spatial_jobs.result_view(db, p, kind, rid),
                }
            )
    if len({r["baseline_context_id"] for r in spatial if r["baseline_context_id"]}) > 1:
        mismatch()
    issues = []
    for r in db.execute(
        "SELECT id FROM spatial_issues WHERE project_id=%s AND branch_id=%s AND context_id=%s ORDER BY sequence",
        (p, bid, cid),
    ):
        issues.append(
            {
                "issue": spatial_issues.view(db, p, r["id"]),
                "comments": [
                    x["document"]
                    for x in db.execute(
                        "SELECT document FROM issue_comments WHERE project_id=%s AND issue_id=%s ORDER BY sequence",
                        (p, r["id"]),
                    )
                ],
            }
        )
    cad = generation_inputs.cad_inputs(db, p, docs)
    assets = {
        e["derived_mesh_asset_id"]
        for e in docs["scene"]["entities"]
        if e.get("derived_mesh_asset_id")
    }
    mesh_pins = [
        dict(r)
        for r in db.execute(
            """SELECT id,sha256,source_id AS source_version_id,frame_id,evidence_id FROM geometry_assets
        WHERE project_id=%s AND id=ANY(%s) AND asset_type='triangles' ORDER BY id""",
            (p, sorted(assets)),
        )
    ]
    if {r["id"] for r in mesh_pins} != assets:
        mismatch()
    snap = {
        "project_id": p,
        "project_name": document_project(db, p)["name"],
        "branch_id": bid,
        "branch_version": branch["branch_version"]
        if branch["active_review_context_id"] == cid
        else None,
        "context": ctx,
        "docs": docs,
        "business_basis": business,
        "selection": sel,
        "records": records,
        "spatial": spatial,
        "issues": issues,
        "cad": cad,
        "display_assets": mesh_pins,
        "view": body.get("view", {}),
        "include_sections": body.get("include_sections", []),
    }
    anchor_ids, sources = references(snap)
    sources.update(x[0] for x in docs["source_hashes"])
    if selected := snap["view"].get("selected_entity_ids"):
        if set(selected) - {e["entity_id"] for e in docs["scene"]["entities"]}:
            mismatch()
    if layers := snap["view"].get("layer_ids"):
        if set(layers) - {e["layer_id"] for e in docs["scene"]["entities"]}:
            mismatch()
    anchors = [
        r["document"]
        for r in db.execute(
            "SELECT document FROM evidence WHERE project_id=%s AND id=ANY(%s) ORDER BY id",
            (p, list(anchor_ids)),
        )
    ]
    sources.update(a["source_version_id"] for a in anchors)
    candidates = [
        a["candidate_id"]
        for a in anchors
        if a["locator_type"] == "dxf_entity" and a.get("candidate_id")
    ]
    snap["cad_elements"] = {
        r["id"]: r["attributes"]
        for r in db.execute(
            """SELECT id,document->'feature'->'attributes' AS attributes
        FROM import_candidates WHERE project_id=%s AND id=ANY(%s) AND document->'feature' ? 'attributes'""",
            (p, candidates),
        )
    }
    for impact in records["impacts"]:
        contexts.update(
            (
                impact["pins"]["base_review_context_id"],
                impact["pins"]["candidate_review_context_id"],
            )
        )
    snap.update(
        evidence=anchors, contexts_used=sorted(contexts), sources_used=sorted(sources)
    )
    access(db, p, actor, snap)
    snap["source_versions"] = [
        {k: v for k, v in r["document"].items() if k != "storage_key"}
        for r in db.execute(
            "SELECT document FROM source_versions WHERE project_id=%s AND id=ANY(%s) ORDER BY id",
            (p, sorted(sources)),
        )
    ]
    return snap


def document_project(db, p):
    return read_one(db, "projects", "project_id", p, p)["document"]
