"""Read-only independent audit of synthetic field and as-built browser workflows.

Run in the API container. Arguments: FIELD_PROJECT FIELD_ID ASBUILT_PROJECT R1_RUN R2_RUN.
Only hashed synthetic fixture bytes and the named test projects are reported.
"""

import argparse
import csv
import hashlib
import io
import json
import re
from decimal import Decimal

import ezdxf

from services.backend.app.source_objects import get_blob
from services.backend.app.store import ROOT, connect


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def doc_hash(doc):
    return sha(
        json.dumps(
            doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    )


def original(db, project, source_id):
    row = db.execute(
        "SELECT document FROM source_versions WHERE project_id=%s AND id=%s",
        (project, source_id),
    ).fetchone()["document"]
    assert row["synthetic"], "Verifier only accepts synthetic case inputs."
    raw = get_blob(row["storage_key"])
    assert sha(raw) == row["sha256"]
    return row, raw


def entity_rows(db, project, context):
    return {
        r["entity_id"]: r
        for r in db.execute(
            """
        SELECT m.entity_id,m.version_id::text,v.attributes, ST_AsText(v.shape) AS geometry,
        ST_XMin(v.shape::box3d) AS x_min,ST_YMin(v.shape::box3d) AS y_min,
        ST_XMax(v.shape::box3d) AS x_max,ST_YMax(v.shape::box3d) AS y_max
        FROM contexts c JOIN scene_entities m USING(project_id,scene_revision_id)
        JOIN entity_versions v USING(project_id,entity_id,version_id)
        WHERE c.project_id=%s AND c.review_context_id=%s""",
            (project, context),
        )
    }


def prop(row, name):
    found = next((v for v in row["attributes"]["properties"] if v["key"] == name), None)
    return found["value"] if found and found["state"] == "known" else None


def source_evidence(db, project, finding, cache):
    out = []
    for pin in finding:
        sid = pin["source_version_id"]
        if sid not in cache:
            cache[sid] = original(db, project, sid)
        source, _ = cache[sid]
        citation = db.execute(
            "SELECT document FROM evidence WHERE project_id=%s AND id=%s AND source_version_id=%s",
            (project, pin["evidence_id"], sid),
        ).fetchone()["document"]
        assert source["sha256"] == pin["source_sha256"]
        out.append(
            {
                "source_version_id": sid,
                "sha256": source["sha256"],
                "locator": citation["locator"],
            }
        )
    return out


def field_case(db, project, field_id):
    prms = (project, field_id)
    revisions = [
        r["document"]
        for r in db.execute(
            "SELECT document FROM field_change_revisions WHERE project_id=%s AND field_id=%s ORDER BY version",
            prms,
        )
    ]
    decisions = [
        r["document"]
        for r in db.execute(
            "SELECT document FROM field_change_decisions WHERE project_id=%s AND field_id=%s ORDER BY version",
            prms,
        )
    ]
    actions = [
        r["document"]
        for r in db.execute(
            "SELECT document FROM field_change_actions WHERE project_id=%s AND field_id=%s ORDER BY version",
            prms,
        )
    ]
    assert len(revisions) >= 2 and len({r["revision_id"] for r in revisions}) == len(
        revisions
    )
    assert revisions[0]["request_kind"] == "verbal"
    (approved,) = [r for r in decisions if r["status"] == "approved"]
    reported = next(
        a
        for a in actions
        if a["kind"] == "work_ahead" and a["status"] == "reported_done"
    )
    assert reported["version"] < approved["version"]
    applied = db.execute(
        """SELECT a.document,c.response,e.change_set_id,e.review_context_id
        FROM field_change_applications a JOIN command_receipts c USING(project_id,actor,operation,key)
        JOIN events e ON e.project_id=a.project_id AND e.sequence=a.event_sequence WHERE a.project_id=%s AND a.field_id=%s""",
        prms,
    ).fetchone()
    receipt = applied["response"]
    assert (
        applied["document"]["receipt"] == receipt
        and approved["decision_id"] == applied["document"]["decision_id"]
    )
    assert (receipt["change_set_id"], receipt["review_context_id"]) == (
        applied["change_set_id"],
        applied["review_context_id"],
    )
    assert approved["version"] < applied["document"]["version"]
    impact = db.execute(
        """SELECT r.pins,s.document FROM change_impact_runs r JOIN change_impact_results s
        ON s.project_id=r.project_id AND s.run_id=r.id WHERE r.project_id=%s AND r.id=%s""",
        (project, approved["impact_run_id"]),
    ).fetchone()
    assert approved["impact_result_sha256"] == doc_hash(impact["document"])
    assert all(
        impact["pins"][k] == approved[k]
        for k in (
            "preview_id",
            "candidate_sha256",
            "payload_sha256",
            "change_set_id",
            "candidate_review_context_id",
        )
    )
    before = entity_rows(db, project, impact["pins"]["base_review_context_id"])
    after = entity_rows(db, project, receipt["review_context_id"])
    assert before.keys() == after.keys()
    changed = [k for k in before if before[k]["version_id"] != after[k]["version_id"]]
    assert changed == ["T-A"] and prop(after["T-A"], "dbh_m") is None
    sizes = [
        Decimal(str(prop(rows["T-A"], "root_collar_diameter_m")))
        for rows in (before, after)
    ]
    assert sizes == [Decimal(".20"), Decimal(".08")]
    (mismatch,) = [
        f for f in impact["document"]["graph"]["findings"] if f["status"] == "mismatch"
    ]
    cache = {}
    evidence = source_evidence(db, project, mismatch["evidence"], cache)
    order = next(
        raw
        for src, raw in cache.values()
        if src["kind"] == "csv"
        and any(
            r.get("procurement_item_id") == "PO-A"
            for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        )
    )
    order_row = next(
        r
        for r in csv.DictReader(io.StringIO(order.decode("utf-8-sig")))
        if r["procurement_item_id"] == "PO-A"
    )
    (criterion,) = db.execute(
        """SELECT v->>'value' AS value FROM contexts c JOIN requirement_sets s ON s.project_id=c.project_id
        AND s.id=c.requirement_set_version_id CROSS JOIN LATERAL jsonb_array_elements(s.document->'requirements') r
        CROSS JOIN LATERAL jsonb_array_elements(r->'values') v WHERE c.project_id=%s AND c.review_context_id=%s
        AND r->>'status'='accepted' AND r->>'strength'='hard' AND r->'scope_entity_ids' ? 'S-A'
        AND v->>'key'='height_m' AND v->>'unit'='m' AND v->>'state'='known'""",
        (project, receipt["review_context_id"]),
    ).fetchall()
    design, observed = (
        Decimal(criterion["value"]),
        Decimal(order_row["ordered_height_m"]),
    )
    assert [design, observed, observed - design] == [
        Decimal(mismatch[k]) for k in ("expected", "observed", "difference")
    ]
    assert (design, observed) == (Decimal("1.2"), Decimal("1.8"))
    assert approved["review_notes"]
    linked = db.execute(
        """SELECT r.id,r.pins,s.document FROM as_built_approved_changes a JOIN as_built_runs r
           ON r.project_id=a.project_id AND r.id=a.run_id JOIN as_built_results s
           ON s.project_id=a.project_id AND s.run_id=a.run_id
           WHERE a.project_id=%s AND a.field_id=%s AND a.decision_id=%s AND a.receipt_id=%s
           AND EXISTS (
             SELECT 1 FROM jsonb_array_elements(s.document->'findings') finding
             WHERE finding->>'field'='height_m' AND finding->'entity_ids' ? 'S-A'
           ) ORDER BY r.sequence DESC LIMIT 1""",
        (*prms, approved["decision_id"], receipt["receipt_id"]),
    ).fetchone()
    assert linked
    # The approved field receipt may be followed by another reviewed scene save.
    assert db.execute(
        """WITH RECURSIVE ancestors(id) AS (
          SELECT scene_revision_id FROM contexts WHERE project_id=%s AND review_context_id=%s
          UNION SELECT s.parent_revision_id FROM scenes s JOIN ancestors a ON s.scene_revision_id=a.id
          WHERE s.project_id=%s AND s.parent_revision_id IS NOT NULL
        ) SELECT 1 FROM ancestors WHERE id=%s""",
        (
            project,
            linked["pins"]["review_context_id"],
            project,
            receipt["scene_revision_id"],
        ),
    ).fetchone()
    (support,) = [
        f
        for f in linked["document"]["findings"]
        if f["field"] == "height_m" and f["entity_ids"] == ["S-A"]
    ]
    assert support["status"] == "mismatch"
    design_evidence = source_evidence(db, project, support["design_evidence"], cache)
    built_evidence = source_evidence(db, project, support["asbuilt_evidence"], cache)
    assert design_evidence and built_evidence
    schedule = next(
        raw
        for source, raw in cache.values()
        if source["name"] == "as-built-quantities.csv"
    )
    (built_row,) = [
        r
        for r in csv.DictReader(io.StringIO(schedule.decode("utf-8-sig")))
        if r["entity_id"] == "S-A"
    ]
    built_height = Decimal(built_row["recorded_height_m"])
    assert (
        Decimal(support["expected"]),
        Decimal(support["observed"]),
        Decimal(support["delta"]),
    ) == (design, built_height, built_height - design)
    return {
        "project_id": project,
        "field_id": field_id,
        "revision_ids": [r["revision_id"] for r in revisions],
        "reported_version": reported["version"],
        "review_status_history": [d["status"] for d in decisions],
        "approval_version": approved["version"],
        "decision_id": approved["decision_id"],
        "application_version": applied["document"]["version"],
        "receipt": receipt["receipt_id"],
        "context_id": receipt["review_context_id"],
        "impact_run_id": approved["impact_run_id"],
        "impact_result_sha256": approved["impact_result_sha256"],
        "finding_review_count": len(approved["review_notes"]),
        "tree_m": [str(v) for v in sizes],
        "unchanged_other_entities": len(before) - 1,
        "order_sha256": sha(order),
        "approved_m": str(design),
        "ordered_m": str(observed),
        "delta_m": str(observed - design),
        "evidence": evidence,
        "separate_asbuilt_review": {
            "run_id": linked["id"],
            "field_receipt": receipt["receipt_id"],
            "actual_document_m": str(built_height),
            "delta_m": str(built_height - design),
            "design_evidence": design_evidence,
            "asbuilt_evidence": built_evidence,
        },
    }


def dxf_facts(raw):
    drawing = ezdxf.read(io.StringIO(raw.decode("utf-8-sig"), newline=None))
    assert drawing.header["$INSUNITS"] == 6
    records = {e.dxf.handle: e for e in drawing.modelspace()}
    width = re.fullmatch(r"route_main width_m\s*=\s*([\d.]+) m", records["30"].dxf.text)
    assert width and records["33"].dxf.text == "utility_001 depth_m = unknown"
    pts = list(records["31"].vertices())
    assert list(records["34"].dxf.location)[:2] == [0, 0] and list(
        records["35"].dxf.location
    )[:2] == [10, 0]
    return Decimal(width[1]), [
        float(min(x for x, y in pts)),
        float(min(y for x, y in pts)),
        float(max(x for x, y in pts)),
        float(max(y for x, y in pts)),
    ]


def document_case(db, project, run_id, edition, field=None):
    args = (project, run_id)
    run = db.execute(
        """SELECT r.*,s.document AS outcome,a.document AS approval,m.document AS mapping
        FROM as_built_runs r JOIN as_built_results s ON s.project_id=r.project_id AND s.run_id=r.id
        JOIN planning_approvals a ON a.project_id=r.project_id AND a.id=r.approval_id
        JOIN as_built_mappings m ON m.project_id=r.project_id AND m.id=r.mapping_id
        WHERE r.project_id=%s AND r.id=%s""",
        args,
    ).fetchone()
    assert run["approval"]["review_context_id"] == run["context_id"]
    mapping = run["mapping"]
    assert mapping["review_context_id"] == run["context_id"]
    if field:
        assert [
            (c["field_id"], c["decision_id"], c["receipt_id"])
            for c in run["pins"]["applied_changes"]
        ] == [(field["field_id"], field["decision_id"], field["receipt"])]
    else:
        assert not run["pins"]["applied_changes"], (
            "The older two-project fixture keeps independent decisions."
        )
    folder = ROOT / "fixtures/p4-asbuilt"
    cached = {}
    for source in mapping["sources"]:
        sid = source["source_version_id"]
        src, raw = original(db, project, sid)
        assert sha(raw) == source["source_sha256"] == run["pins"]["source_hashes"][sid]
        cached[sid] = (src, raw)

    def by_fixture(name):
        frozen = (folder / name).read_bytes()
        (data,) = [raw for _, raw in cached.values() if sha(raw) == sha(frozen)]
        return data

    dxf = by_fixture(f"asbuilt-r{edition}.dxf")
    csv_bytes = by_fixture(("north-" if field else "") + f"quantities-r{edition}.csv")
    drawings = db.execute(
        "SELECT id, document FROM source_versions WHERE project_id=%s AND document->>'sha256'=%s",
        (project, sha((folder / "approved.dxf").read_bytes())),
    ).fetchall()
    assert drawings
    _, design_raw = original(db, project, drawings[0]["id"])
    design_width, design_box = dxf_facts(design_raw)
    observed_width, observed_box = dxf_facts(dxf)
    scene = entity_rows(db, project, run["context_id"])
    expected_width = Decimal(str(prop(scene["route_main"], "width_m")))
    facility = scene["facility_p4"]
    db_box = [facility[c] for c in ("x_min", "y_min", "x_max", "y_max")]
    assert db_box == design_box and expected_width == design_width
    offsets = [a - b for a, b in zip(design_box, observed_box)]
    assert offsets[:2] == offsets[2:] and offsets[1] == 0
    moved = abs(offsets[0])
    (row,) = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert (row["scope"], row["kind"], row["unit"]) == (
        "north-sector" if field else "project",
        "tree",
        "EA",
    )
    if field:
        register = (folder / "planning-placement-register.csv").read_bytes()
        (src,) = db.execute(
            "SELECT id FROM source_versions WHERE project_id=%s AND document->>'sha256'=%s",
            (project, sha(register)),
        ).fetchall()
        assert original(db, project, src["id"])[1] == register
        scoped = {
            r["entity_id"]
            for r in csv.DictReader(io.StringIO(register.decode("utf8")))
            if r["scope"] == row["scope"] and r["kind"] == "tree"
        }
        assert scoped == set(row["entity_ids"].split("|"))
        assert all(scene[i]["attributes"]["kind"] == "tree" for i in scoped)
        tree_count = len(scoped)
    else:
        tree_count = sum(e["attributes"]["kind"] == "tree" for e in scene.values())
    doc_count = int(row["quantity"])
    fs = run["outcome"]["findings"]

    def unique(pred):
        (value,) = [f for f in fs if pred(f)]
        return value

    width = unique(
        lambda f: (
            "route_main" in f["entity_ids"]
            and f["field"] == "width_m"
            and f["observed"] is not None
        )
    )
    quantity = unique(lambda f: f["kind"] == "quantity" and f["observed"] is not None)
    position = unique(
        lambda f: (
            "facility_p4" in f["entity_ids"]
            and f["kind"] in ("position", "change_omitted")
            and f["observed"] is not None
        )
    )
    for finding, expected, observed in (
        (width, expected_width, observed_width),
        (quantity, tree_count, doc_count),
    ):
        assert tuple(
            Decimal(finding[k]) for k in ("expected", "observed", "delta")
        ) == (
            expected,
            observed,
            observed - expected,
        )
    assert float(position["delta"]) == moved
    assert (width["status"], quantity["status"], position["status"]) == (
        3 * (("mismatch" if edition == 1 else "pass"),)
    )
    assert (expected_width, observed_width, tree_count, doc_count, moved) == (
        Decimal("1.8"),
        Decimal("1.5") if edition == 1 else Decimal("1.8"),
        8,
        7 if edition == 1 else 8,
        2 if edition == 1 else 0,
    )
    assert any(
        "utility_001" in f["entity_ids"] and f["status"] == "unknown" for f in fs
    )
    assert any(
        f["status"] in ("unknown", "needs_review") and f["kind"] == "mapping"
        for f in fs
    )
    notes = [
        r["document"]
        for r in db.execute(
            "SELECT document FROM as_built_finding_notes WHERE project_id=%s AND run_id=%s ORDER BY revision",
            args,
        )
    ]
    assert all(n["finding_id"] in {f["finding_id"] for f in fs} for n in notes)
    if edition == 1:
        assert any(
            n["finding_id"] == width["finding_id"] and n["state"] == "resolved"
            for n in notes
        )
    evidence = {}
    for f in (width, quantity, position):
        evidence[f["field"]] = {
            "design": source_evidence(db, project, f["design_evidence"], cached),
            "asbuilt": source_evidence(db, project, f["asbuilt_evidence"], cached),
        }
    return {
        "run_id": run_id,
        "project_id": project,
        "mapping_id": run["mapping_id"],
        "supersedes_mapping_id": mapping["supersedes_mapping_id"],
        "context_id": run["context_id"],
        "approval_id": run["approval_id"],
        "frozen_outcome_sha256": doc_hash(run["outcome"]),
        "review_notes": [
            {
                "finding_id": n["finding_id"],
                "revision": n["revision"],
                "state": n["state"],
            }
            for n in notes
        ],
        "original_sha256": {
            "design_dxf": sha(design_raw),
            "asbuilt_dxf": sha(dxf),
            "asbuilt_csv": sha(csv_bytes),
        },
        "width_m": {
            "design": float(design_width),
            "document": float(observed_width),
            "difference": float(observed_width - design_width),
        },
        "tree_EA": {
            "design": tree_count,
            "document": doc_count,
            "difference": doc_count - tree_count,
        },
        "facility": {
            "approved_bbox_m": db_box,
            "document_bbox_m": observed_box,
            "offset_m": moved,
            "status": position["status"],
        },
        "coverage": run["outcome"]["coverage"],
        "evidence": evidence,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("field_project", "field_id", "drawing_project", "first", "corrected"):
        parser.add_argument(name)
    a = parser.parse_args()
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        field = field_case(db, a.field_project, a.field_id)
        reviews = [
            document_case(
                db,
                a.drawing_project,
                r,
                n,
                field if a.field_project == a.drawing_project else None,
            )
            for n, r in enumerate((a.first, a.corrected), 1)
        ]
        partial = db.execute(
            """SELECT r.id,m.supersedes_id,m.document AS mapping,s.document AS outcome
            FROM as_built_runs r JOIN as_built_mappings m ON r.project_id=m.project_id AND r.mapping_id=m.id
            JOIN as_built_results s ON s.project_id=r.project_id AND s.run_id=r.id
            WHERE r.project_id=%s AND r.mapping_id=%s ORDER BY r.sequence DESC LIMIT 1""",
            (a.drawing_project, reviews[1]["supersedes_mapping_id"]),
        ).fetchone()
        assert partial["supersedes_id"] == reviews[0]["mapping_id"]
        assert any(s["coverage"] != "complete" for s in partial["mapping"]["sources"])
        partial_sources = {}
        for pin in partial["mapping"]["sources"]:
            source, raw = original(db, a.drawing_project, pin["source_version_id"])
            assert sha(raw) == pin["source_sha256"]
            partial_sources[source["name"]] = pin["source_sha256"]
        for name in (
            "asbuilt-partial.dxf",
            "north-quantities-r1.csv"
            if a.field_project == a.drawing_project
            else "quantities-r1.csv",
        ):
            assert partial_sources[name] == sha(
                (ROOT / "fixtures/p4-asbuilt" / name).read_bytes()
            )
        quantity = next(
            r for r in partial["outcome"]["findings"] if r["field"] == "quantity"
        )
        assert quantity["status"] == "unknown" and quantity["delta"] is None
        partial_record = {
            "run_id": partial["id"],
            "mapping_id": partial["mapping"]["mapping_id"],
            "parent_mapping_id": partial["supersedes_id"],
            "quantity_status": quantity["status"],
            "quantity_delta": quantity["delta"],
            "original_sha256": partial_sources,
        }
        assert reviews[0]["context_id"] == reviews[1]["context_id"]
        print(
            json.dumps(
                {
                    "scope": "synthetic field and document review",
                    "postgis": db.execute(
                        "SELECT PostGIS_Lib_Version() AS v"
                    ).fetchone()["v"],
                    "field": field,
                    "incomplete_submission": partial_record,
                    "asbuilt": reviews,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
