"""Business snapshots over the original six-version scene and real PostGIS transactions."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

import pytest

from services.backend.app import worker
from services.backend.app.store import checked, connect
from services.backend.tests.test_import_flow import new_project
from services.backend.tests.test_scene_flow import BRANCH, BUNDLE, P, post, prepare

REVIEW = {"Authorization": "Bearer local-reviewer"}
VIEW = {"Authorization": "Bearer local-viewer"}
CTX = BUNDLE["review_context"]
EVIDENCE = BUNDLE["evidence"][0]
SOURCE = next(
    s for s in BUNDLE["sources"] if s["source_version_id"] == EVIDENCE["source_version_id"]
)
PIN = {
    "source_version_id": SOURCE["source_version_id"],
    "source_sha256": SOURCE["sha256"],
    "evidence_id": EVIDENCE["evidence_id"],
}
SCOPE = "합성 식재 검토 구간"


@pytest.fixture
def studio(client):
    with connect() as db:
        db.execute(
            "INSERT INTO memberships(project_id,user_id,role) VALUES ('project_demo','local-reviewer','reviewer')"
        )
    return client


def require(response, code):
    assert response.status_code == code, response.text
    return response.json()


def entity(identifier):
    return {"kind": "scene_entity", "id": identifier, "version_id": CTX["scene_revision_id"]}


def graph_body():
    first = {
        "edge_id": "tree_to_facility",
        "from_ref": entity("tree_001"),
        "to_ref": entity("facility_001"),
        "trigger_fields": ["root_collar_diameter_cm"],
        "relation_type": "requires_review",
        "scope": SCOPE,
        "requirement_ids": [],
        "rule_ids": [],
        "evidence": [PIN],
    }
    second = {
        **first,
        "edge_id": "facility_to_tree",
        "to_ref": first["from_ref"],
        "from_ref": first["to_ref"],
    }
    return {
        "graph_version_id": "g0",
        "review_context_id": CTX["review_context_id"],
        "source_manifest_version_id": CTX["source_manifest_version_id"],
        "edges": [first, second],
    }


def publish(client):
    path = P + "/dependency-graphs"
    draft = require(post(client, path, graph_body()), 201)
    assert require(post(client, path + "/g0/publish", {"graph_version_id": "bad"}, **REVIEW), 409)
    review = {
        "graph_version_id": "g1",
        "decisions": [{"edge_id": "tree_to_facility", "review_status": "verified"}],
    }
    require(post(client, path + "/g0/reviews", review), 403)
    reviewed = require(post(client, path + "/g0/reviews", review, **REVIEW), 201)
    assert (
        reviewed["edges"][0]["reviewer"] == "local-reviewer" and reviewed["edges"][0]["reviewed_at"]
    )
    assert reviewed["edges"][1]["reviewer"] is None
    published = require(
        post(client, path + "/g1/publish", {"graph_version_id": "g2"}, **REVIEW), 201
    )
    assert [e["edge_id"] for e in published["edges"]] == ["tree_to_facility"]
    assert client.get(path + "/g0").json() == draft
    assert client.get(path + "/g1").json() == reviewed
    assert len({d["sha256"] for d in (draft, reviewed, published)}) == 3
    return published


def provenance(client):
    request = {
        "provenance_id": "p0",
        "source": PIN,
        "data_class": "synthetic",
        "edition": "test-v1",
        "issued_on": "2026-12-07",
        "valid_from": None,
        "valid_until": None,
        "license": "합성 시험",
        "scope": SCOPE,
        "external_transfer": "denied",
        "origin_url": None,
        "uncertainty": ["현장 측정값 없음"],
        "missing_inputs": [],
    }
    path = P + "/provenance"
    draft = require(post(client, path, request), 201)
    reviewed = require(
        post(
            client,
            path + "/p0/reviews",
            {"provenance_id": "p1", "review_status": "verified"},
            **REVIEW,
        ),
        201,
    )
    assert (
        reviewed["reviewer"] == "local-reviewer"
        and reviewed["reviewed_at"]
        and draft["review_status"] == "candidate"
    )
    assert require(client.get(path + "/p0"), 200) == draft


def economical():
    line = {
        "line_id": "order",
        "category": "wrong_order",
        "inclusion_key": "order",
        "included_scope": "시험 원장 행 전체",
        "scope": SCOPE,
        "quantity": "1",
        "unit": "lot",
        "unit_price": "1000000.000001",
        "price_unit": "lot",
        "currency": "KRW",
        "as_of": "2026-12-07",
        "state": "assumed",
        "provenance_id": "p1",
        "recovers_line_id": None,
    }
    return {
        "input_version_id": "i1",
        "source_manifest_version_id": CTX["source_manifest_version_id"],
        "scope": SCOPE,
        "cost_policy": "동일 범위, 회수 한 번",
        "assumptions": ["합성"],
        "cost_lines": [
            line,
            {
                **line,
                "line_id": "refund",
                "inclusion_key": "refund",
                "category": "recovery",
                "unit_price": "200000",
                "recovers_line_id": "order",
            },
            {
                **line,
                "line_id": "unpriced",
                "inclusion_key": "unpriced",
                "category": "normal_change",
                "unit_price": None,
                "state": "unknown",
            },
        ],
        "procurement": [],
        "schedule": {"state": "unknown", "tasks": [], "missing_inputs": ["실제 공정표"]},
    }


def test_legacy_edit_survives_activation_and_history_restoration(studio):
    client = studio
    path = BRANCH + "/impact-basis"
    original = client.get(BRANCH)
    check_job = require(
        post(
            client,
            P + "/checks",
            {"branch_id": "branch_main", "review_context_id": CTX["review_context_id"]},
        ),
        202,
    )
    assert worker.run_one()
    check_path = P + "/checks/" + check_job["job_id"]
    original_check = require(client.get(check_path), 200)
    assert original_check["freshness"] == "current"
    assert require(client.get(path), 200)["active_impact_basis_version_id"] is None
    assert "active_impact_basis_version_id" not in checked("Branch", original.json())
    graph = publish(client)
    provenance(client)
    econ = require(post(client, P + "/economic-inputs", economical()), 201)
    assert econ["cost_lines"][0]["unit_price"] == "1000000.000001"
    assert econ["cost_lines"][2]["unit_price"] is None and econ["schedule"]["state"] == "unknown"
    basis_request = {
        "impact_basis_version_id": "b1",
        "graph_version_id": "g2",
        "input_version_id": "i1",
        "source_manifest_version_id": CTX["source_manifest_version_id"],
        "scope": SCOPE,
        "assumptions": [],
    }
    basis = require(post(client, P + "/impact-bases", basis_request), 201)
    assert basis["graph_sha256"] == graph["sha256"] and basis["input_sha256"] == econ["sha256"]
    assert require(client.get(P + "/impact-bases/b1"), 200) == basis
    target = {"impact_basis_version_id": "b1"}
    headers = {**REVIEW, "Idempotency-Key": str(uuid4()), "If-Match": original.headers["etag"]}
    require(client.put(path, json=target, headers={**headers, **VIEW}), 403)
    require(
        client.put(
            path, json=target, headers={k: v for k, v in headers.items() if k != "If-Match"}
        ),
        428,
    )
    concurrent_keys = [headers, {**headers, "Idempotency-Key": str(uuid4())}]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda h: client.put(path, json=target, headers=h), concurrent_keys)
        )
    assert sorted(r.status_code for r in results) == [200, 412]
    got, headers = next(
        (r, h) for r, h in zip(results, concurrent_keys, strict=True) if r.status_code == 200
    )
    receipt = require(got, 200)
    assert require(client.put(path, json=target, headers=headers), 200) == receipt
    require(client.put(path, json={"impact_basis_version_id": None}, headers=headers), 409)
    assert require(client.get(path + "/history"), 200)["items"] == [receipt]
    require(
        client.put(path, json=target, headers={**headers, "Idempotency-Key": str(uuid4())}), 412
    )
    assert client.get(BRANCH).json() == {**original.json(), "branch_version": 2}
    assert client.get(P + "/contexts/" + CTX["review_context_id"]).json() == CTX
    assert require(client.get(check_path), 200) == original_check
    endpoint, body, preview = prepare(client)
    changed = require(post(client, endpoint, body, **{"If-Match": got.headers["etag"]}), 200)
    assert changed["scene_revision_id"] == preview["candidate_scene_revision_id"]
    assert require(client.get(check_path), 200)["freshness"] == "stale"
    assert require(client.get(path), 200)["active_impact_basis_version_id"] == "b1"
    for target_id in (None, "b1"):
        hdr = {
            **REVIEW,
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(BRANCH).headers["etag"],
        }
        require(client.put(path, json={"impact_basis_version_id": target_id}, headers=hdr), 200)
    history = require(client.get(path + "/history?limit=1"), 200)
    assert history["items"][0]["previous_basis_version_id"] is None
    next_page = require(
        client.get(path + "/history", params={"cursor": history["next_cursor"]}), 200
    )
    assert next_page["items"][-1] == receipt
    assert client.get(P + "/impact-bases/b1").json() == basis
    other = new_project(client)
    require(client.get(other + "/impact-bases/b1"), 404)
    require(post(client, other + "/dependency-graphs", graph_body()), 404)


def test_graph_rejects_invalid_pins_duplicates_and_containment_cycles(studio):
    path = P + "/dependency-graphs"
    for kind in (
        "pin",
        "same_edge",
        "stale",
        "missing",
        "containment_cycle",
        "wrong_type",
        "forged_approval",
    ):
        body = deepcopy(graph_body())
        edge = body["edges"][0]
        if kind == "pin":
            edge["evidence"][0]["source_sha256"] = "0" * 64
        if kind == "same_edge":
            body["edges"].append({**edge, "edge_id": "different_id"})
        if kind == "stale":
            edge["from_ref"]["version_id"] = "different_scene"
        if kind == "missing":
            edge["from_ref"]["id"] = "absent"
        if kind == "containment_cycle":
            for item in body["edges"]:
                item["relation_type"] = "located_in"
        if kind == "wrong_type":
            edge["relation_type"] = "procurement_link"
        if kind == "forged_approval":
            edge["review_status"] = "verified"
        response = post(studio, path, body)
        assert response.status_code == 422, (kind, response.text)
    assert require(studio.get(path), 200)["items"] == []
    draft = require(post(studio, path, graph_body()), 201)
    assert len(draft["edges"]) == 2 and all(
        e["review_status"] == "candidate" for e in draft["edges"]
    )


def test_cost_source_and_schedule_validation_is_atomic(studio):
    provenance(studio)
    path = P + "/economic-inputs"
    for kind in (
        "unit",
        "currency",
        "negative",
        "duplicate",
        "missing",
        "unverified",
        "double_refund",
        "excess",
        "cyclic",
        "unknown",
        "float",
    ):
        doc = economical()
        line = doc["cost_lines"][0]
        if kind == "unit":
            line["price_unit"] = "EA"
        if kind == "currency":
            line["currency"] = "USD"
        if kind == "negative":
            line["quantity"] = "-0.5"
        if kind == "duplicate":
            doc["cost_lines"][1]["inclusion_key"] = line["inclusion_key"]
        if kind == "missing":
            line["unit_price"] = None
        if kind == "unverified":
            line["provenance_id"] = "p0"
        if kind == "double_refund":
            doc["cost_lines"].append(
                {**doc["cost_lines"][1], "line_id": "refund2", "inclusion_key": "refund2"}
            )
        if kind == "excess":
            doc["cost_lines"][1]["unit_price"] = "1000000.000002"
        if kind == "cyclic":
            doc["schedule"] = {
                "state": "known",
                "missing_inputs": [],
                "tasks": [
                    {
                        "task_id": "a",
                        "duration_days": "2",
                        "predecessor_ids": ["b"],
                        "provenance_id": "p1",
                    },
                    {
                        "task_id": "b",
                        "duration_days": "4",
                        "predecessor_ids": ["a"],
                        "provenance_id": "p1",
                    },
                ],
            }
        if kind == "unknown":
            doc["schedule"]["missing_inputs"] = []
        if kind == "float":
            line["unit_price"] = 1.25
        response = post(studio, path, doc)
        assert response.status_code == 422, (kind, response.text)
    assert require(studio.get(path), 200)["items"] == []


def test_landscape_record_pins_measurements_to_a_tree_and_keeps_original_geometry(studio):
    provenance(studio)
    record = {
        "record_id": "tree_survey",
        "review_context_id": CTX["review_context_id"],
        "target": entity("tree_001"),
        "provenance_ids": ["p1"],
        "attributes": {
            "kind": "tree",
            "species": "느티나무",
            "height_m": 3.2,
            "root_collar_diameter_cm": 8,
            "dbh_cm": None,
            "canopy_radius_m": 1.1,
            "rootball_depth_m": 0.45,
        },
    }
    path = P + "/landscape-records"
    scene_path = P + "/scenes/" + CTX["scene_revision_id"]
    before = studio.get(scene_path).json()
    for patch in (
        {"target": entity("facility_001")},
        {"target": {**entity("tree_001"), "version_id": "missing"}},
        {"provenance_ids": ["p0"]},
        {"attributes": {**record["attributes"], "height_m": -1}},
        {
            "attributes": {
                **record["attributes"],
                "geometry": {"type": "point", "coordinates": [0, 0]},
            }
        },
    ):
        require(post(studio, path, {**record, **patch}), 422)
    saved = require(post(studio, path, record), 201)
    require(post(studio, path, record), 409)
    assert saved["attributes"] == record["attributes"] and saved["target"] == entity("tree_001")
    assert require(studio.get(path + "/tree_survey"), 200) == saved
    assert studio.get(scene_path).json() == before


def test_cost_and_order_inputs_match_their_own_original_row_and_scope(client):
    pack = require(
        post(client, "/api/v1/data-packs/landscape-support-v1/imports", {"name": "원장 근거 대조"}),
        201,
    )
    project = P.rsplit("/", 1)[0] + "/" + pack["project_id"]
    endpoint = project + "/economic-inputs"
    saved = require(client.get(endpoint + "/" + pack["input_version_id"]), 200)
    body = {k: v for k, v in saved.items() if k not in ("project_id", "sha256")}
    body["input_version_id"] = "recheck-original"
    for change, code in (
        ("cost_row", "COST_EVIDENCE_MISMATCH"),
        ("cost_from_order", "COST_EVIDENCE_MISMATCH"),
        ("cost_unit_price", "COST_EVIDENCE_MISMATCH"),
        ("included_scope", "COST_EVIDENCE_MISMATCH"),
        ("scope", "COST_SCOPE_MISMATCH"),
        ("order_row", "PROCUREMENT_EVIDENCE_MISMATCH"),
        ("stage", "PROCUREMENT_EVIDENCE_MISMATCH"),
    ):
        doc = deepcopy(body)
        cost = doc["cost_lines"][0]
        order = doc["procurement"][0]
        if change == "cost_row":
            cost["provenance_id"] = doc["cost_lines"][1]["provenance_id"]
        if change == "cost_from_order":
            cost["provenance_id"] = order["provenance_id"]
        if change == "cost_unit_price":
            cost["unit_price"] = "0.000001"
        if change == "included_scope":
            cost["included_scope"] = "원본과 다른 운반비 포함"
        if change == "scope":
            doc["scope"] = "다른 사업 구간"
        if change == "order_row":
            order["provenance_id"] = doc["procurement"][1]["provenance_id"]
        if change == "stage":
            order["stage"] = "installed"
        assert require(post(client, endpoint, doc), 422)["code"] == code
    assert require(client.get(endpoint + "/" + saved["input_version_id"]), 200) == saved
    require(client.get(endpoint + "/recheck-original"), 404)
