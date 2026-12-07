"""AT-32/33: a real draft scene, verified dependency edges and immutable PDF/CSV originals."""

import hashlib
from copy import deepcopy
from uuid import uuid4

from services.backend.app import foundation_basis, foundation_graph
from services.backend.app import source_spatial
from services.backend.app.impact_comparison import Sources
from services.backend.app.foundation_refs import document
from services.backend.app.impact_graph import analyze, field_changes
from services.backend.app.store import checked, connect, read_one
from services.backend.tests.test_projects import write


def make_study(client):
    result = write(
        client,
        "POST",
        "/api/v1/data-packs/landscape-support-v1/imports",
        {"name": "수목 변경 영향 · 합성", "initial_scene": "draft"},
    )
    assert result.status_code == 201, result.text
    return result.json()


def preview_edit(client, project, commands, evidence_ids=()):
    p = "/api/v1/projects/" + project
    b = client.get(p + "/branches/branch_main").json()
    body = {
        "change_set_id": str(uuid4()),
        "project_id": project,
        "branch_id": b["branch_id"],
        "base_scene_revision_id": b["head_revision_id"],
        "base_review_context_id": b["active_review_context_id"],
        "origin": "manual",
        "reason": "시연 원문 검수",
        "commands": commands,
        "evidence_ids": list(evidence_ids),
    }
    draft = write(client, "POST", p + "/change-sets", body)
    assert draft.status_code == 201, draft.text
    pv = write(client, "POST", p + "/change-sets/" + body["change_set_id"] + "/preview", None)
    assert pv.status_code == 200, pv.text
    return pv.json()


def report(db, pack, pv, **options):
    p = pack["project_id"]
    base, candidate = (
        read_one(db, "contexts", "review_context_id", p, pv[k])
        for k in ("base_review_context_id", "candidate_review_context_id")
    )
    basis = document(db, p, "impact_basis_versions", pack["impact_basis_version_id"])
    graph = document(db, p, "dependency_graph_versions", basis["graph_version_id"])
    econ = document(db, p, "economic_input_versions", basis["input_version_id"])
    return checked(
        "ImpactGraphReport",
        analyze(
            db, p, base, candidate, pv, basis, graph, econ, record_ids=pack["record_ids"], **options
        ),
    )


def test_real_spec_to_quantity_and_order(client):
    pack = make_study(client)
    p = "/api/v1/projects/" + pack["project_id"]
    branch = p + "/branches/branch_main"
    before = client.get(branch).json()
    assert (
        client.get(branch + "/impact-basis").json()["active_impact_basis_version_id"]
        == pack["impact_basis_version_id"]
    )
    ctx = client.get(p + "/contexts/" + before["active_review_context_id"]).json()
    reqset = client.get(p + "/requirement-sets/" + ctx["requirement_set_version_id"]).json()
    original = client.get(p + "/scenes/" + before["head_revision_id"]).json()
    tree = next(e for e in original["entities"] if e["entity_id"] == "T-A")
    collar = next(v for v in tree["properties"] if v["key"] == "root_collar_diameter_m")
    assert (
        collar["value"] == 0.2
        and "20cm" in client.get(p + "/evidence/" + collar["evidence_ids"][0]).json()["quote"]
    )
    req = next(r for r in reqset["requirements"] if r["scope_entity_ids"] == ["T-A"])
    evidence = req["evidence_ids"]
    pv = preview_edit(
        client,
        pack["project_id"],
        [
            {
                "type": "set_property",
                "entity_id": "T-A",
                "requirement_ids": [req["requirement_id"]],
                "property": {
                    **collar,
                    "value": req["values"][0]["value"],
                    "evidence_ids": evidence,
                },
            }
        ],
        evidence,
    )
    with connect() as db:
        out = report(db, pack, pv)
        partial = report(db, pack, pv, limit=1)
    assert not partial["coverage"]["complete"] and partial["coverage"]["unreviewed"]
    assert out["coverage"]["complete"]
    [change] = out["changes"]
    assert (change["entity_id"], change["field"], change["before"], change["after"]) == (
        "T-A",
        "root_collar_diameter_m",
        "0.2",
        "0.08",
    )
    orders = [f for f in out["findings"] if f["target"]["kind"] == "procurement_item"]
    [order] = orders
    assert (
        order["status"],
        order["target_label"],
        order["expected"],
        order["observed"],
        order["difference"],
        order["quantity"],
        order["quantity_unit"],
    ) == ("mismatch", "PO-A", "1.2", "1.8", "0.6", "1", "EA")
    assert set(order["entity_ids"]) == {"T-A", "S-A"}
    assert any(
        [s["relation_type"] for s in path["steps"]] == ["requires_review", "procurement_link"]
        for path in order["paths"]
    )
    pins = [
        (client.get(p + "/evidence/" + pin["evidence_id"]).json(), pin) for pin in order["evidence"]
    ]
    assert any("1.2m" in a["quote"] and a["locator_type"] == "page_bbox" for a, _ in pins)
    cell = next((a, pin) for a, pin in pins if a["locator"] == "R2C4")
    assert cell[0]["quote"] == "1.8"
    link = client.get(p + "/sources/" + cell[1]["source_version_id"] + "/download").json()
    assert (
        hashlib.sha256(client.get(link["download_url"]).content).hexdigest()
        == cell[1]["source_sha256"]
    )
    assert any(f["target_label"] == "Q-A" and f["quantity"] == "1" for f in out["findings"])
    assert not any({"T-B", "S-B", "T-X"} & set(f["entity_ids"]) for f in out["findings"])
    assert client.get(branch).json() == before
    candidate = client.get(p + "/scenes/" + pv["candidate_scene_revision_id"]).json()
    for e, other in zip(original["entities"], candidate["entities"], strict=True):
        if e["entity_id"] != "T-A":
            assert e == other
        else:
            assert next(v for v in other["properties"] if v["key"] == "dbh_m")["value"] is None


def test_procurement_compares_design_evidence_from_separate_scene_manifest(client):
    pack = make_study(client)
    p = pack["project_id"]
    with connect() as db:
        graph = document(db, p, "dependency_graph_versions", pack["graph_version_id"])
        basis = document(db, p, "impact_basis_versions", pack["impact_basis_version_id"])
        inputs = document(db, p, "economic_input_versions", basis["input_version_id"])
        ctx = read_one(db, "contexts", "review_context_id", p, graph["review_context_id"])
        order = next(r for r in graph["edges"] if r["edge_id"] == "support-order")
        manifest = document(db, p, "source_manifests", ctx["source_manifest_version_id"])
        order_sources = [r["item_ref"]["version_id"] for r in inputs["procurement"]]
        business = source_spatial.manifest(
            db,
            p,
            {
                **manifest,
                "source_manifest_version_id": "order-originals",
                "source_version_ids": sorted(set(order_sources)),
                "calibration_version_ids": [],
                "mapping_profile_versions": [],
            },
        )
        sources = Sources(
            db,
            p,
            {**graph, "source_manifest_version_id": business["source_manifest_version_id"]},
            ctx,
            inputs,
            pack["record_ids"],
        )
        comparison = sources.order("S-A", order["to_ref"], "height_m", ["criterion-support"])
        assert comparison["status"] == "mismatch" and comparison["difference"] == "0.6"
        assert any(pin["source_version_id"] not in order_sources for pin in comparison["evidence"])


def test_unverified_relation_and_deleted_target_remain_review_items(client):
    pack = make_study(client)
    p = pack["project_id"]
    pv = preview_edit(
        client,
        p,
        [
            {
                "type": "delete_entity",
                "entity_id": "T-X",
                "reason": "합성 삭제 검토",
                "requirement_ids": [],
            }
        ],
    )
    with connect() as db:
        out = report(db, pack, pv)
    assert [(c["entity_id"], c["field"]) for c in out["changes"]] == [("T-X", "existence")]
    assert not out["coverage"]["complete"]
    assert any(f["status"] == "unverified" and f["target"]["id"] == "S-X" for f in out["findings"])
    assert not any(f["status"] == "mismatch" for f in out["findings"])


def test_multiple_review_paths_and_deleted_support(client):
    pack = make_study(client)
    p = pack["project_id"]
    set_collar = {
        "type": "set_property",
        "entity_id": "T-A",
        "requirement_ids": ["criterion-collar"],
        "property": {
            "key": "root_collar_diameter_m",
            "unit": "m",
            "value": 0.08,
            "state": "known",
            "evidence_ids": [],
        },
    }
    pv = preview_edit(client, p, [set_collar])
    removal = preview_edit(
        client,
        p,
        [
            {
                "type": "translate_entity",
                "entity_id": "T-A",
                "delta_m": [1, 0, 0],
                "requirement_ids": [],
            },
            {
                "type": "delete_entity",
                "entity_id": "BED-1",
                "reason": "삭제 범위 검토",
                "requirement_ids": [],
            },
        ],
    )
    with connect() as db:
        missing = report(db, pack, removal)
        original = document(db, p, "dependency_graph_versions", pack["graph_version_id"])
        edges = [
            {k: v for k, v in e.items() if k not in {"review_status", "reviewed_at", "reviewer"}}
            for e in original["edges"]
        ]
        paired = next(e for e in edges if e["edge_id"] == "tree-support")
        edges.append(dict(paired, edge_id="additional-review-path", relation_type="paired_spec"))
        order = next(e for e in edges if e["edge_id"] == "support-order")
        cell = db.execute(
            """SELECT id FROM evidence WHERE project_id=%s AND source_version_id=%s
                        AND document->>'locator'='R2C4'""",
            (p, order["to_ref"]["version_id"]),
        ).fetchone()["id"]
        edges.append(dict(order, edge_id="order-cell", to_ref={**order["to_ref"], "id": cell}))
        foundation_graph.create(
            db,
            p,
            "local-editor",
            {
                "graph_version_id": "alternative",
                "edges": edges,
                "review_context_id": pack["review_context_id"],
                "source_manifest_version_id": pack["source_manifest_version_id"],
            },
        )
        foundation_graph.review(
            db,
            p,
            "local-editor",
            "alternative",
            {
                "graph_version_id": "checked-edges",
                "decisions": [
                    {"edge_id": e["edge_id"], "review_status": "verified"} for e in edges
                ],
            },
        )
        foundation_graph.publish(
            db, p, "local-editor", "checked-edges", {"graph_version_id": "published-alternative"}
        )
        old_basis = document(db, p, "impact_basis_versions", pack["impact_basis_version_id"])
        alternative_basis = {
            k: old_basis[k]
            for k in ("assumptions", "scope", "input_version_id", "source_manifest_version_id")
        }
        foundation_basis.create(
            db,
            p,
            "local-editor",
            dict(
                alternative_basis,
                impact_basis_version_id="basis-alt",
                graph_version_id="published-alternative",
            ),
        )
        alternate = report(db, {**pack, "impact_basis_version_id": "basis-alt"}, pv)
    assert any(
        f["status"] == "missing" and f["target"]["id"] == "BED-1" for f in missing["findings"]
    )
    assert not any(f["status"] == "mismatch" for f in missing["findings"])
    [mismatch] = [f for f in alternate["findings"] if f["status"] == "mismatch"]
    assert (mismatch["target_label"], mismatch["quantity"]) == ("PO-A", "1")
    assert [f for f in alternate["findings"] if f["target"]["kind"] == "procurement_item"] == [
        mismatch
    ]
    support = next(f for f in alternate["findings"] if f["target"]["id"] == "S-A")
    assert len(support["paths"]) >= 2


def test_diff_preserves_unknowns_and_distinguishes_evidence_from_measurement():
    entity = {
        "entity_id": "opaque",
        "label": "같은 이름",
        "evidence_ids": [],
        "properties": [
            {"key": "dbh_m", "value": None, "state": "unknown", "unit": "m", "evidence_ids": []}
        ],
    }
    after = deepcopy(entity)
    after["properties"][0]["evidence_ids"] = ["new-source"]
    [change] = field_changes({"opaque": entity}, {"opaque": after})
    assert change["field"] == "dbh_m.evidence_ids"
