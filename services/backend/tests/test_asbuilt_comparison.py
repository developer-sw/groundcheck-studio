"""AT-41/42: independent DXF/CSV originals, canonical geometry, and incomplete submittals."""

from uuid import uuid4

import pytest

from services.backend.app import (
    asbuilt_comparison, asbuilt_jobs, asbuilt_registry, asbuilt_sources, worker,
)
from services.backend.app.store import ROOT, Problem, checked, connect, scene
from services.backend.tests.test_impact_graph import make_study, preview_edit
from services.backend.tests.test_import_flow import branch_info, result, start, upload
from services.backend.tests.test_projects import write

PATH = "/api/v1/projects/"
P = PATH + "project_demo"
FILES = ROOT / "fixtures/p4-asbuilt"


def drawing(client, p, name, cal=True, expected_status="needs_review"):
    data = (FILES / name).read_bytes()
    sid = upload(client, p, name, "image/vnd.dxf", "dxf", data)["source_version_id"]
    jid = start(client, p, sid)
    doc, candidates = result(client, p, jid)
    if cal:
        cid, _ = branch_info(client, p)
        frame = client.get(p + "/scenes/" + cid["scene_revision_id"]).json()["frame_version_id"]
        cal_id = str(uuid4())
        pins = [
            r["feature"]["evidence_id"] for r in candidates if r["feature"]["key"] in ("34", "35")
        ]
        response = write(
            client,
            "POST",
            p + "/calibrations",
            {
                "calibration_version_id": cal_id,
                "source_version_id": sid,
                "frame_version_id": frame,
                "source_unit": "m",
                "model": "similarity_2d",
                "source_axis": "y_up",
                "status": "confirmed",
                "matrix_row_major": [1, 0, 0, 0, 1, 0, 0, 0, 1],
                "residual_m": 0,
                "evidence_ids": pins,
                "control_points": [
                    {"source": [0, 0], "target": [0, 0]},
                    {"source": [10, 0], "target": [10, 0]},
                ],
            },
        )
        assert response.status_code == 201, response.text
        jid = start(client, p, sid, cal=cal_id)
        doc, candidates = result(client, p, jid)
    assert doc["status"] == expected_status
    return source(sid, jid, "drawing"), {
        r["feature"]["key"]: r["feature"]["evidence_id"] for r in candidates
    }


def table(client, p, name, raw, role):
    sid = upload(client, p, name, "text/csv", "csv", raw)["source_version_id"]
    jid = start(client, p, sid)
    _, rows = result(client, p, jid)
    return source(sid, jid, role), {r["feature"]["key"]: r["feature"]["evidence_id"] for r in rows}


def source(sid, jid, role):
    return {
        "source_version_id": sid,
        "import_result_id": jid,
        "role": role,
        "coverage": "complete",
        "scope": "project",
    }


def entry(src, ids, field, pins, **opts):
    return {
        "source_version_id": src["source_version_id"],
        "field": field,
        "entity_ids": ids,
        "evidence_ids": pins,
        "match": "exact_id",
        "tolerance": "0",
        "tolerance_basis": "합성 승인 치수와 일치",
        "note": "담당자가 판본과 공간 범위를 확인함",
        **opts,
    }


def mapping(project, ctx, sources, entries):
    form = {
        "branch_id": "branch_main",
        "series_id": "handover",
        "supersedes_mapping_id": None,
        "review_context_id": ctx,
        "scope": "project",
        "review_note": "검수 범위 전체",
        "sources": sources,
        "entries": entries,
    }
    with connect() as db:
        return {"mapping_id": str(uuid4()), **asbuilt_sources.prepare(db, project, form)}


def compute(project, ctx, m, prior=None):
    with connect() as db:
        rows = asbuilt_comparison.calculate(db, project, ctx, m, prior)
        return [checked("AsBuiltFinding", r) for r in rows]


def apply(client, commands):
    preview = preview_edit(client, "project_demo", commands)
    body = {
        k: preview[k]
        for k in ("preview_id", "candidate_sha256", "payload_sha256", "base_review_context_id")
    }
    etag = client.get(P + "/branches/branch_main").headers["etag"]
    r = write(
        client,
        "POST",
        P + "/branches/branch_main/change-sets/" + preview["change_set_id"] + "/apply",
        {**body, "acknowledged_finding_ids": []},
        etag=etag,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_two_real_submittals_against_approved_route(client):
    ctx, _ = branch_info(client, P)
    with connect() as db:
        entities = {
            e["entity_id"]: e
            for e in scene(db, "project_demo", ctx["scene_revision_id"])["entities"]
        }
    trees = [k for k, r in entities.items() if r["kind"] == "tree"]
    facility = {
        **entities["facility_001"],
        "entity_id": "facility_p4",
        "label": "독립 휴게시설",
        "locked": False,
        "geometry": {
            "type": "polygon",
            "rings": [[[10, 10], [12, 10], [12, 11], [10, 11], [10, 10]]],
        },
    }
    original = apply(client, [{"type": "add_entity", "entity": facility, "requirement_ids": []}])
    width = next(p for p in entities["route_main"]["properties"] if p["key"] == "width_m")
    approved = apply(
        client,
        [
            {
                "type": "set_property",
                "entity_id": "route_main",
                "property": {**width, "value": 1.8},
                "requirement_ids": [],
            },
            {
                "type": "translate_entity",
                "entity_id": "facility_p4",
                "delta_m": [2, 0, 0],
                "requirement_ids": [],
            },
        ],
    )
    ctx = approved["review_context_id"]
    # The two ordinary Applies also scheduled snapshot verification jobs.
    while worker.run_one():
        pass
    reports = []
    for rev in ("r1", "r2"):
        plan, labels = drawing(client, P, f"asbuilt-{rev}.dxf")
        count, cells = table(
            client,
            P,
            f"quantities-{rev}.csv",
            (FILES / f"quantities-{rev}.csv").read_bytes(),
            "quantity",
        )
        entries = [
            entry(plan, ["route_main"], "width_m", [labels["30"]]),
            entry(plan, ["facility_p4"], "position", [labels["31"]]),
            entry(plan, ["tree_001"], "position", [labels["32"]]),
            entry(plan, ["utility_001"], "depth_m", [labels["33"]]),
            entry(count, trees, "quantity", [cells["R2C3"]], column="quantity"),
        ]
        m = mapping("project_demo", ctx, [plan, count], entries)
        rows = compute("project_demo", ctx, m, original["scene_revision_id"])
        reports.append(rows)
        assert (
            rows[0]["design_evidence"]
            and rows[0]["asbuilt_evidence"][0]["source_sha256"] == m["sources"][0]["source_sha256"]
        )
        assert rows[2]["status"] == "pass" and rows[3]["status"] == "unknown"
    earlier, later = reports
    assert [
        (earlier[i]["expected"], earlier[i]["observed"], earlier[i]["delta"]) for i in (0, 4)
    ] == [("1.8", "1.5", "-0.3"), ("8", "7", "-1")]
    assert earlier[0]["kind"] == "superseded_design"
    assert earlier[1]["kind"] == "change_omitted" and earlier[1]["delta"] == "2"
    assert [r["status"] for r in later] == ["pass", "pass", "pass", "unknown", "pass"]
    assert reports[0][4]["status"] == "mismatch"


def test_approved_move_still_explains_old_dxf_position_after_unrelated_edit(client):
    before, _ = branch_info(client, P)
    moved, final = [
        apply(
            client, [{"type": "translate_entity", "entity_id": entity,
                      "delta_m": [2, 0, 0], "requirement_ids": []}],
        )
        for entity in ("tree_001", "tree_002")
    ]
    while worker.run_one():
        pass
    src, labels = drawing(client, P, "asbuilt-r1.dxf")
    form = {
        "branch_id": "branch_main",
        "series_id": "tree-location",
        "supersedes_mapping_id": None,
        "review_context_id": final["review_context_id"],
        "scope": "project",
        "review_note": "수목 이식 이전과 최종 설계의 위치 대조",
        "sources": [src],
        "entries": [entry(src, ["tree_001"], "position", [labels["32"]])],
    }
    etag = client.get(P + "/branches/branch_main").headers["etag"]
    project = "project_demo"
    with connect() as db:
        mapped = asbuilt_registry.publish_mapping(db, project, "local-editor", form, etag)
        pins = {
            "review_context_id": final["review_context_id"],
            "mapping_id": mapped["mapping_id"],
            "mapping_sha256": mapped["sha256"],
            "prior_scene_revision_id": moved["scene_revision_id"],
            "applied_changes": [],
        }

        def finding():
            return asbuilt_jobs.calculate(db, project, {"pins": pins})["findings"][0]

        assert finding()["kind"] == "position"  # No approved field-change lineage was selected.
        pins["applied_changes"] = [
            {
                "change_set_id": moved["change_set_id"],
                "base_review_context_id": before["review_context_id"],
                "design_status": "current",
                "target_entity_ids": ["tree_001"],
                "evidence_ids": [],
            }
        ]
        reviewed = finding()
        assert (reviewed["status"], reviewed["kind"], reviewed["delta"]) == (
            "mismatch", "change_omitted", "2",
        )


def test_incomplete_ambiguous_unregistered_empty_and_unsupported_inputs(client):
    ctx, _ = branch_info(client, P)
    cid = ctx["review_context_id"]
    plan, anchors = drawing(client, P, "asbuilt-r1.dxf", cal=False)
    count, pins = table(
        client, P, "partial.csv", b"scope,kind,quantity,unit\nproject,tree,7,EA\n", "quantity"
    )
    count["coverage"] = "partial"
    m = mapping(
        "project_demo",
        cid,
        [plan, count],
        [
            entry(plan, ["tree_001"], "position", [anchors["32"]]),
            entry(plan, ["tree_001"], "depth_m", [anchors["33"]], match="reviewed"),
            entry(plan, ["tree_001"], "species", [anchors["32"]], match="reviewed"),
            entry(plan, ["tree_002"], "species", [anchors["32"]], match="reviewed"),
            entry(
                plan,
                ["tree_001", "tree_002"],
                "height_m",
                [anchors["32"]],
                match="candidate",
                suggested_by="replay",
                question="어느 수목인가요?",
            ),
            entry(count, ["tree_001"], "quantity", [pins["R2C3"]], column="quantity"),
        ],
    )
    rows = compute("project_demo", cid, m)
    assert [r["status"] for r in rows] == [
        "unknown",
        "needs_review",
        "needs_review",
        "needs_review",
        "needs_review",
        "unknown",
        "unknown",
    ]
    assert "보정" in rows[0]["reason"] and rows[4]["reason"] == "어느 수목인가요?"
    empty = compute(
        "project_demo", cid, mapping("project_demo", cid, [dict(plan, import_result_id=None)], [])
    )
    assert len(empty) == 1 and empty[0]["field"] == "coverage" and empty[0]["status"] == "unknown"
    with pytest.raises(Problem, match="selected import"):
        mapping(
            "project_demo", cid, [plan], [entry(plan, ["tree_001"], "position", [pins["R2C3"]])]
        )


def test_multiple_unrelated_scopes_units_and_duplicate_inventory(client):
    ctx, _ = branch_info(client, P)
    cid = ctx["review_context_id"]
    csv, pins = table(
        client,
        P,
        "inventory.csv",
        b"scope,kind,entity_id,recorded_width_cm\nproject,path,route_main,150\nproject,path,route_main,150\nproject,tree,tree_001,\n",
        "specification",
    )
    m = mapping(
        "project_demo",
        cid,
        [csv],
        [
            entry(csv, ["route_main"], "width_m", [pins["R2C4"]], column="recorded_width_cm"),
            entry(csv, ["tree_002"], "presence", [], match="reviewed"),
            entry(csv, ["tree_001"], "presence", [], match="reviewed"),
        ],
    )
    dup, missing, matched = compute("project_demo", cid, m)
    assert (dup["kind"], dup["status"]) == ("duplicate_item", "mismatch")
    assert (missing["kind"], missing["status"], missing["delta"]) == (
        "missing_item",
        "mismatch",
        "-1",
    )
    assert matched["status"] == "pass"
    assert len(dup["asbuilt_evidence"]) >= 2


def test_partial_parse_and_unsupported_count_unit_cannot_certify_absence(client):
    context, _ = branch_info(client, P)
    cid = context["review_context_id"]
    plan, anchors = drawing(client, P, "asbuilt-partial.dxf", cal=False, expected_status="partial")
    count, pins = table(
        client, P, "wrong-unit.csv", b"scope,kind,quantity,unit\nproject,tree,7,m\n", "quantity"
    )
    with connect() as db:
        trees = [
            e["entity_id"]
            for e in scene(db, "project_demo", context["scene_revision_id"])["entities"]
            if e["kind"] == "tree"
        ]
    m = mapping(
        "project_demo",
        cid,
        [plan, count],
        [
            entry(plan, ["route_main"], "width_m", [anchors["30"]]),
            entry(count, trees, "quantity", [pins["R2C3"]], column="quantity"),
        ],
    )
    assert (
        m["sources"][0]["parse_status"] == "partial" and m["sources"][0]["coverage"] == "complete"
    )
    results = compute("project_demo", cid, m)
    assert [r["status"] for r in results] == ["unknown", "unknown", "unknown"]
    assert results[-1]["field"] == "coverage"


def test_material_species_and_original_p1_support_height(client):
    pack = make_study(client)
    project = pack["project_id"]
    p = PATH + project
    cid = pack["review_context_id"]
    asbuilt = next(s for s in pack["files"] if s["name"] == "as-built-quantities.csv")
    with connect() as db:
        cell = db.execute(
            """SELECT id, document->>'import_result_id' jid FROM evidence WHERE project_id=%s
                         AND source_version_id=%s AND document->>'locator'='R2C4'""",
            (project, asbuilt["source_version_id"]),
        ).fetchone()
    original = source(asbuilt["source_version_id"], cell["jid"], "specification")
    table_doc, refs = table(
        client,
        p,
        "species.csv",
        "entity_id,species\nT-A,소나무\nT-B,느티나무\n".encode(),
        "specification",
    )
    m = mapping(
        project,
        cid,
        [original, table_doc],
        [
            entry(original, ["S-A"], "height_m", [cell["id"]], column="recorded_height_m"),
            entry(
                table_doc,
                ["T-A"],
                "species",
                [refs["R2C2"]],
                column="species",
                landscape_record_id="spec-T-A",
            ),
            entry(
                table_doc,
                ["T-B"],
                "species",
                [refs["R3C2"]],
                column="species",
                landscape_record_id="spec-T-B",
            ),
        ],
    )
    support, species, other = compute(project, cid, m)
    assert (support["expected"], support["observed"], support["delta"], support["status"]) == (
        "1.2",
        "1.8",
        "0.6",
        "mismatch",
    )
    assert (species["expected"], species["observed"], species["status"]) == (
        "느티나무",
        "소나무",
        "mismatch",
    )
    assert other["status"] == "pass"
