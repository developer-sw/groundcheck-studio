"""Read-only cross-check of a saved landscape-support-v1 P3 demonstration.

PowerShell: Get-Content -Raw scripts/verify-change-impact.py | docker compose exec -T api python - PROJECT RUN [RUN ...]
The script accepts only the original synthetic pack. It prints evidence JSON to stdout.
"""

import argparse
import csv
import hashlib
import io
import json
from decimal import Decimal

from services.backend.app.source_objects import get_blob
from services.backend.app.store import ROOT, connect


def original_tables(db, project, pack):
    manifest = json.loads((ROOT / "fixtures/p1-landscape/manifest.json").read_text(encoding="utf8"))
    hashes = {f["name"]: f["sha256"] for f in manifest["files"]}
    public = {f["name"] for f in manifest["files"] if f["data_class"] == "public_reference"}
    assert {s["name"]: s["sha256"] for s in pack["files"]} == hashes
    originals, csv_rows = {}, {}
    for file in pack["files"]:
        source = db.execute(
            "SELECT document FROM source_versions WHERE project_id=%s AND id=%s",
            (project, file["source_version_id"]),
        ).fetchone()["document"]
        assert source["name"] == file["name"] and source["synthetic"] == (source["name"] not in public)
        data = get_blob(source["storage_key"])
        assert hashlib.sha256(data).hexdigest() == source["sha256"] == hashes[source["name"]]
        originals[file["source_version_id"]] = {"name": source["name"], "sha256": source["sha256"]}
        if source["kind"] == "csv":
            csv_rows[source["name"]] = list(
                csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
            )
    return manifest["expectations"], originals, csv_rows


def saved_run(db, project, run_id):
    return db.execute(
        """
        SELECT r.pins,r.scenario,r.fingerprint,o.document AS report,b.document AS basis,
               e.document AS economic_input,v.document AS preview,j.status
        FROM change_impact_runs r JOIN change_impact_results o ON (o.project_id,o.run_id)=(r.project_id,r.id)
        JOIN impact_basis_versions b ON (b.project_id,b.id)=(r.project_id,r.basis_id)
        JOIN economic_input_versions e ON (e.project_id,e.id)=(b.project_id,b.input_id)
        JOIN previews v ON (v.project_id,v.preview_id)=(r.project_id,r.preview_id)
        JOIN jobs j ON (j.project_id,j.job_id)=(r.project_id,r.id)
        WHERE r.project_id=%s AND r.id=%s""",
        (project, run_id),
    ).fetchone()


def verify_scene(db, project, run, expected):
    facts = []
    for pin in ("base_review_context_id", "candidate_review_context_id"):
        records = db.execute(
            """
            SELECT m.entity_id,m.version_id::text, ST_AsText(v.shape) AS position,v.attributes->'properties' AS properties
            FROM contexts c JOIN scene_entities m USING(project_id,scene_revision_id)
            JOIN entity_versions v USING(project_id,entity_id,version_id)
            WHERE c.project_id=%s AND c.review_context_id=%s ORDER BY m.entity_id
            """,
            (project, run["pins"][pin]),
        ).fetchall()
        facts.append({r["entity_id"]: r for r in records})
    base, candidate = facts
    tree = expected["diameter"]["entity"]
    assert base.keys() == candidate.keys()
    changed = [key for key in base if base[key]["version_id"] != candidate[key]["version_id"]]
    assert changed == [tree]
    measured = []
    for entity in (base[tree], candidate[tree]):
        props = {p["key"]: p for p in entity["properties"]}
        assert props["dbh_m"]["value"] is None and props["root_collar_diameter_m"]["unit"] == "m"
        measured.append(Decimal(str(props["root_collar_diameter_m"]["value"])))
    assert [100 * v for v in measured] == [expected["diameter"][k] for k in ("before", "after")]
    assert base[tree]["position"] == candidate[tree]["position"]
    saved = db.execute(
        "SELECT count(*) AS n FROM events WHERE project_id=%s AND change_set_id=%s AND review_context_id=%s",
        (project, run["pins"]["change_set_id"], run["pins"]["candidate_review_context_id"]),
    ).fetchone()["n"]
    assert saved >= 1
    return {
        "changed_entity_ids": changed,
        "unchanged_entity_count": len(base) - 1,
        "tree_before_after_m": [str(v) for v in measured],
        "dbh_m": None,
        "postgis_positions": {
            k: base[k]["position"] for k in (tree, expected["support"]["entity"])
        },
        "applied_change_events": saved,
    }


def verify_finding(db, project, run, expected, originals, tables):
    ref = run["scenario"]["procurement_ref"]
    (finding,) = (
        f
        for f in run["report"]["graph"]["findings"]
        if f["status"] == "mismatch" and f["target"] == ref
    )
    original = next(
        r
        for r in tables["purchase-order.csv"]
        if r["procurement_item_id"] == expected["support"]["order"]
    )
    assert original["entity_id"] == expected["support"]["entity"]
    (approved,) = db.execute(
        """
        SELECT (v->>'value')::numeric AS value FROM contexts c JOIN requirement_sets s ON
        (s.project_id,s.id)=(c.project_id,c.requirement_set_version_id)
        CROSS JOIN LATERAL jsonb_array_elements(s.document->'requirements') AS r
        CROSS JOIN LATERAL jsonb_array_elements(r->'values') AS v
        WHERE c.project_id=%s AND c.review_context_id=%s AND r->>'status'='accepted' AND r->>'strength'='hard'
        AND r->'scope_entity_ids' ? %s AND v->>'key'='height_m' AND v->>'unit'='m' AND v->>'state'='known'
        """,
        (project, run["pins"]["base_review_context_id"], original["entity_id"]),
    ).fetchall()
    design, order = approved["value"], Decimal(original["ordered_height_m"])
    assert (design, order, order - design) == tuple(
        Decimal(finding[k]) for k in ("expected", "observed", "difference")
    )
    evidence = []
    for pin in finding["evidence"]:
        doc = db.execute(
            "SELECT document FROM evidence WHERE project_id=%s AND id=%s AND source_version_id=%s",
            (project, pin["evidence_id"], pin["source_version_id"]),
        ).fetchone()["document"]
        source = originals[pin["source_version_id"]]
        assert source["sha256"] == pin["source_sha256"]
        evidence.append(
            {
                "file": source["name"],
                "locator": doc["locator"],
                "source_version_id": pin["source_version_id"],
            }
        )
    assert any([ref["file"], ref["locator"]] == expected["support"]["source"] for ref in evidence)
    return {
        "procurement_item_id": original["procurement_item_id"],
        "approved_m": str(design),
        "original_order_m": str(order),
        "difference_m": str(order - design),
        "original_quantity": original["quantity"],
        "evidence": evidence,
        "path_types": [[s["relation_type"] for s in p["steps"]] for p in finding["paths"]],
    }


def verify_cost(db, project, run, source, expected, originals):
    original = {r["line_id"]: r for r in source}
    positions = {r["line_id"]: f"R{n}" for n, r in enumerate(source,2)}
    lines = {r["line_id"]: r for r in run["economic_input"]["cost_lines"]}
    evidence = {}

    def amount(key):
        raw, stored = original[key], lines[key]
        for field in (
            "quantity",
            "unit_price",
            "currency",
            "as_of",
            "category",
            "recovers_line_id",
        ):
            assert (raw[field] or None) == stored[field]
        pin = db.execute("""SELECT e.document->>'locator' AS locator,p.source_id FROM data_provenance_versions p
            JOIN evidence e ON (p.project_id,p.evidence_id,p.source_id)=(e.project_id,e.id,e.source_version_id)
            WHERE p.project_id=%s AND p.id=%s AND p.review_status='verified'""",(project,stored["provenance_id"])).fetchone()
        assert pin["locator"] == positions[key] and originals[pin["source_id"]]["name"] == "cost-assumptions.csv"
        value = Decimal(raw["quantity"]) * Decimal(raw["unit_price"])
        evidence[key] = {"row":pin["locator"],"category":raw["category"],"signed_source_amount":str(-value if raw["category"]=="recovery" else value)}
        return value

    plan = run["scenario"]
    normal = sum(amount(k) for k in plan["after_line_ids"]) - sum(
        amount(k) for k in plan["before_line_ids"]
    )
    early = late = Decimal(0)
    for key in plan["extra_line_ids"]:
        category = original[key]["category"]
        if category == "early_review":
            early += amount(key)
        elif category != "review_hours":
            late += -amount(key) if category == "recovery" else amount(key)
    actual = run["report"]["economics"]
    assert (normal, early, late, late - early) == tuple(
        map(
            Decimal,
            (
                actual["normal_change"],
                actual["early"]["total"],
                actual["late"]["total"],
                actual["potential_avoidance"],
            ),
        )
    )
    assert Decimal(expected["cost"]["late_extra"]) == late
    assert Decimal(expected["cost"]["potential_avoidance"]) == late - early
    return {
        "plan_change": str(normal),
        "early": str(early),
        "late": str(late),
        "potential": str(late - early),
        "currency": expected["cost"]["currency"],
        "source_rows":evidence,
    }


def verify_schedule(run, source):
    # Independent exhaustive path sums on this small, fixed synthetic network.
    tasks = {r["task_id"]: r for r in source}

    def finish(k, delay, ancestors=()):
        assert k not in ancestors
        row = tasks[k]
        parents = row["predecessors"].split("+") if row["predecessors"] else []
        return (
            Decimal(row["duration_days"])
            + Decimal(delay.get(k, "0"))
            + max((finish(p, delay, (*ancestors, k)) for p in parents), default=0)
        )

    changes = run["scenario"]["task_delay_days"]
    base = max(finish(k, {}) for k in tasks)
    candidate = max(finish(k, changes) for k in tasks)
    report = run["report"]["schedule"]
    assert (base, candidate) == (
        Decimal(report["baseline"]["finish_days"]),
        Decimal(report["candidate"]["finish_days"]),
    )
    for timeline, delays in ((report["baseline"], {}), (report["candidate"], changes)):
        assert {r["task_id"] for r in timeline["tasks"]} == tasks.keys()
        for task in timeline["tasks"]:
            assert finish(task["task_id"],delays) == Decimal(task["finish_day"])
    return {
        "task_delay_days": changes,
        "base_days": str(base),
        "candidate_days": str(candidate),
        "finish_delta_days": str(candidate - base),
    }


def verify(project, run_ids):
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        pack = db.execute(
            "SELECT document FROM p1_data_packs WHERE project_id=%s AND id='landscape-support-v1'",
            (project,),
        ).fetchone()
        if pack is None:
            raise ValueError("Select a landscape-support-v1 synthetic project.")
        expected, originals, source = original_tables(db, project, pack["document"])
        first = saved_run(db, project, run_ids[0])
        preview = first["pins"]["preview_id"]
        rows = []
        for jid in run_ids:
            run = saved_run(db, project, jid)
            assert run["status"] == "succeeded" and run["pins"]["preview_id"] == preview
            assert run["pins"]["impact_basis_version_id"] == first["pins"]["impact_basis_version_id"]
            for key in ("candidate_sha256", "payload_sha256"):
                assert run["pins"][key] == run["preview"][key]
            assert run["pins"]["graph_version_id"] == run["basis"]["graph_version_id"]
            assert run["pins"]["input_version_id"] == run["economic_input"]["input_version_id"]
            spatial = db.execute(
                """SELECT role,spatial_id FROM change_impact_spatial_refs
                                WHERE project_id=%s AND run_id=%s ORDER BY role""",
                (project, jid),
            ).fetchall()
            assert {"base_quantity", "candidate_quantity"} <= {r["role"] for r in spatial}
            rows.append(
                {
                    "run_id": jid,
                    "input_sha256": run["fingerprint"]["input_sha256"],
                    "pinned_spatial": spatial,
                    "cost_from_csv": verify_cost(db,project,run,source["cost-assumptions.csv"],expected,originals),
                    "schedule_from_csv": verify_schedule(run, source["schedule.csv"]),
                }
            )
        return {
            "project_id": project,
            "preview_id": preview,
            "candidate_context_id": first["pins"]["candidate_review_context_id"],
            "base_context_id": first["pins"]["base_review_context_id"],
            "impact_basis_version_id": first["pins"]["impact_basis_version_id"],
            "graph_version_id": first["basis"]["graph_version_id"],
            "input_version_id": first["basis"]["input_version_id"],
            "verified_original_count": len(originals),
            "mode": "synthetic_local_rules",
            "postgis": db.execute("SELECT PostGIS_Lib_Version() v").fetchone()["v"],
            "scene": verify_scene(db, project, first, expected),
            "finding": verify_finding(db, project, first, expected, originals, source),
            "runs": rows,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("runs", nargs="+")
    args = parser.parse_args()
    print(json.dumps(verify(args.project, args.runs), ensure_ascii=False, indent=2))
