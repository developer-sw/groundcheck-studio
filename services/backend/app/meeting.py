"""Index materialized results and human records against the selected branch version."""

from . import review_snapshot
from .store import Problem, checked, read_one


def meeting(db, p, bid, cid, actor):
    b = read_one(db, "branches", "branch_id", p, bid)
    ctx = review_snapshot.owned_context(db, p, bid, cid)
    available = {}
    runs = db.execute(
        """SELECT r.kind,r.id,r.baseline_id FROM spatial_runs r JOIN spatial_results s ON (r.project_id,r.id)=(s.project_id,s.run_id)
        WHERE r.project_id=%s AND r.branch_id=%s AND r.context_id=%s ORDER BY r.sequence DESC""",
        (p, bid, cid),
    ).fetchall()
    for key, kind in [
        ("check_run_ids", "spatial_check"),
        ("analysis_run_ids", "physical_analysis"),
        ("quantity_run_ids", "quantity"),
    ]:
        available[key] = [r["id"] for r in runs if r["kind"] == kind]
    available["approval_ids"] = [
        r["id"]
        for r in db.execute(
            "SELECT id FROM planning_approvals WHERE project_id=%s AND branch_id=%s AND context_id=%s ORDER BY sequence DESC",
            (p, bid, cid),
        )
    ]
    sel = {}
    basis = review_snapshot.basis_for(
        db, p, bid, cid, b, {"approval_ids": available["approval_ids"][:1]}
    )

    def ids(sql, *params):
        return [r["id"] for r in db.execute(sql, (p, bid, cid, *params))]

    available["impact_run_ids"] = ids(
        """SELECT r.id FROM change_impact_runs r JOIN change_impact_results s ON (r.project_id,r.id)=(s.project_id,s.run_id)
             WHERE r.project_id=%s AND r.branch_id=%s AND %s IN (r.base_context_id,r.candidate_context_id) AND r.basis_id IS NOT DISTINCT FROM %s ORDER BY r.sequence DESC""",
        basis,
    )
    available["as_built_run_ids"] = ids(
        """SELECT r.id FROM as_built_runs r JOIN as_built_results s ON (r.project_id,r.id)=(s.project_id,s.run_id)
        WHERE r.project_id=%s AND r.branch_id=%s AND r.context_id=%s AND r.basis_id IS NOT DISTINCT FROM %s ORDER BY r.sequence DESC""",
        basis,
    )
    available["field_revision_ids"] = ids(
        """SELECT r.id FROM field_change_revisions r JOIN field_change_records f ON (r.project_id,r.field_id)=(f.project_id,f.id)
        LEFT JOIN field_change_applications a ON a.project_id=r.project_id AND a.revision_id=r.id
        WHERE r.project_id=%s AND f.branch_id=%s AND %s IN (r.context_id,a.document->'receipt'->>'review_context_id') AND r.basis_id IS NOT DISTINCT FROM %s ORDER BY r.version DESC""",
        basis,
    )
    available["receipt_ids"] = (
        ids("""SELECT DISTINCT r.response->>'receipt_id' AS id FROM command_receipts r JOIN change_sets c ON c.project_id=r.project_id AND c.change_set_id=r.response->>'change_set_id'
        WHERE r.project_id=%s AND c.branch_id=%s AND r.response->>'review_context_id'=%s AND r.response ? 'receipt_id'""")
    )
    available["receipt_ids"] = sorted(
        set(available["receipt_ids"])
        | set(
            ids("""SELECT a.document->'receipt'->>'receipt_id' AS id
        FROM field_change_applications a JOIN field_change_revisions r ON (a.project_id,a.revision_id)=(r.project_id,r.id)
        JOIN field_change_records f ON (r.project_id,r.field_id)=(f.project_id,f.id)
        WHERE a.project_id=%s AND f.branch_id=%s AND a.document->'receipt'->>'review_context_id'=%s""")
        )
    )
    available["review_request_ids"] = ids(
        "SELECT id FROM review_requests WHERE project_id=%s AND branch_id=%s AND context_id=%s ORDER BY id"
    )
    for key in (
        "impact_run_ids",
        "as_built_run_ids",
        "field_revision_ids",
        "approval_ids",
        "receipt_ids",
        "review_request_ids",
    ):
        good = []
        for rid in available[key]:
            try:
                records = review_snapshot.selected_records(
                    db, p, bid, cid, basis, {key: [rid]}
                )
                ev, src = review_snapshot.references(records)
                src.update(
                    r["source_version_id"]
                    for r in db.execute(
                        "SELECT source_version_id FROM evidence WHERE project_id=%s AND id=ANY(%s)",
                        (p, list(ev)),
                    )
                )
                review_snapshot.source_access(db, p, src)
            except Problem as ex:
                if ex.status in (403, 422):
                    continue
                raise
            good.append(rid)
        available[key] = good
        if good:
            sel[key] = (
                good[:1]
                if key in ("impact_run_ids", "as_built_run_ids", "approval_ids")
                else good
            )
    comparisons = []
    for r in db.execute(
        """SELECT c.run_id AS generation_run_id,c.id AS comparison_id, c.document,r.context_id
             FROM generation_comparisons c JOIN generation_runs r ON r.project_id=c.project_id AND r.id=c.run_id
             WHERE r.project_id=%s AND (r.branch_id=%s OR EXISTS (
                SELECT 1 FROM generation_alternatives a WHERE a.project_id=r.project_id AND a.run_id=r.id AND a.id=%s))
             AND r.basis_id IS NOT DISTINCT FROM %s ORDER BY c.sequence DESC""",
        (p, bid, bid, basis),
    ):
        from .generation_inputs import authorize_read

        try:
            authorize_read(db, p, r["generation_run_id"])
        except Problem as ex:
            if ex.status == 403:
                continue
            raise
        opts = [a["alternative_id"] for a in r["document"]["scores"]]
        if r["context_id"] != cid:
            opts = [
                aid
                for aid in opts
                if read_one(db, "generation_alternatives", "id", p, aid)["document"][
                    "preview"
                ]["candidate_review_context_id"]
                == cid
            ]
            if not opts:
                continue
        comparisons.append(
            {
                "generation_run_id": r["generation_run_id"],
                "comparison_id": r["comparison_id"],
                "alternative_ids": opts,
            }
        )
    available["comparisons"] = comparisons
    if comparisons:
        g = comparisons[0]
        sel.update(
            generation_run_id=g["generation_run_id"], comparison_id=g["comparison_id"]
        )
        for aid in g["alternative_ids"]:
            alt = read_one(db, "generation_alternatives", "id", p, aid)["document"]
            if alt["preview"]["candidate_review_context_id"] == cid:
                sel["alternative_id"] = aid
                break
    body = {"branch_id": bid, "review_context_id": cid, "selection": sel}
    # A meeting selects one baseline for all calculations; the operator may choose other stored runs for an export.
    preferred = next((r["baseline_id"] for r in runs if r["baseline_id"]), None)
    if (
        preferred
        and db.execute(
            "SELECT 1 FROM branch_review_contexts WHERE project_id=%s AND branch_id=%s AND context_id=%s",
            (p, bid, preferred),
        ).fetchone()
    ):
        body["baseline_context_id"] = preferred
    for k, kind in (
        ("check_run_ids", "spatial_check"),
        ("analysis_run_ids", "physical_analysis"),
    ):
        body[k] = [
            r["id"]
            for r in runs
            if r["kind"] == kind and r["baseline_id"] in (None, preferred)
        ][:8]
    body["quantity_run_id"] = next(
        (
            r["id"]
            for r in runs
            if r["kind"] == "quantity" and r["baseline_id"] in (None, preferred)
        ),
        None,
    )
    snap = review_snapshot.capture(db, p, actor, body)
    history = []
    for c in db.execute(
        "SELECT h.context_id,c.scene_revision_id FROM branch_review_contexts h JOIN contexts c ON (c.project_id,c.review_context_id)=(h.project_id,h.context_id) WHERE h.project_id=%s AND h.branch_id=%s ORDER BY h.context_id",
        (p, bid),
    ):
        try:
            review_snapshot.context_access(db, p, c["context_id"])
        except Problem as ex:
            if ex.status == 403:
                continue
            raise
        history.append(c)
    from .export_reports import NAMES, report_rows, show

    rows = report_rows(
        {**snap, "include_sections": list(NAMES), "report_type": "design"}
    )
    snap.update(
        available=available,
        request=body,
        history=history,
        report_rows=[[show(v) for v in row] for row in rows],
    )
    return checked(
        "Briefing",
        dict(
            project_id=p,
            branch_id=bid,
            review_context_id=cid,
            scene_revision_id=ctx["scene_revision_id"],
            branch_version=b["branch_version"],
            is_current=b["active_review_context_id"] == cid,
            snapshot=snap,
        ),
    )
