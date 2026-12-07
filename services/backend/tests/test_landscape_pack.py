"""Use the actual file adapters and PostGIS to check the P1 authored inputs."""

import csv
import hashlib
import json
from io import StringIO
from uuid import uuid4

import pytest

from services.backend.app.adapters.tabular import parse
from services.backend.app.landscape_pack import FOLDER, PACK
from services.backend.app.store import connect
from services.backend.tests.test_import_flow import new_project, result, start, upload
from services.backend.tests.test_projects import write


def test_pack_pins_files_decisions_and_independent_answers(client):
    url = "/api/v1/data-packs/" + PACK + "/imports"
    body = {"name": "합성 수목·지주 검토"}
    key = str(uuid4())
    response = write(client, "POST", url, body, key=key)
    assert response.status_code == 201, response.text
    pack = response.json()
    assert write(client, "POST", url, body, key=key).json() == pack
    assert write(client, "POST", url, {"name": "다른 프로젝트"}, key=key).status_code == 409
    p = "/api/v1/projects/" + pack["project_id"]
    assert client.get(p + "/data-packs/" + PACK).json() == pack
    assert (
        client.get(
            p + "/data-packs/" + PACK, headers={"Authorization": "Bearer local-viewer"}
        ).status_code
        == 403
    )
    manifest = json.loads((FOLDER / "manifest.json").read_bytes())
    assert (
        pack["manifest_sha256"]
        == hashlib.sha256((FOLDER / "manifest.json").read_bytes()).hexdigest()
    )
    assert len(pack["files"]) == len(manifest["files"])
    for original, expected in zip(pack["files"], manifest["files"], strict=True):
        sid = original["source_version_id"]
        src = client.get(p + "/sources/" + sid).json()
        assert original["name"] == expected["name"] and src["sha256"] == expected["sha256"]
        assert src["data_policy"] == "external_ai_disabled"
        link = client.get(p + "/sources/" + sid + "/download").json()
        data = client.get(link["download_url"]).content
        assert hashlib.sha256(data).hexdigest() == original["sha256"]
        with connect() as db:
            anchor = db.execute(
                """SELECT document FROM evidence WHERE project_id=%s AND source_version_id=%s
                   AND document->>'locator'=%s""",
                (pack["project_id"], sid, expected["sample"]["locator"]),
            ).fetchone()["document"]
        assert anchor["quote"] == expected["sample"]["quote"]
        report = client.get(p + "/imports/" + anchor["import_result_id"]).json()
        assert report["source_version_id"] == sid and report["unsupported_count"] == 0

    graph = client.get(p + "/dependency-graphs/" + pack["graph_version_id"]).json()
    assert all(edge["review_status"] == "verified" for edge in graph["edges"])
    draft = client.get(p + "/dependency-graphs/graph-reviewed").json()
    assert any(
        edge["review_status"] == "candidate" and edge["edge_id"] == "ambiguous-support"
        for edge in draft["edges"]
    )
    assert "ambiguous-support" not in {e["edge_id"] for e in graph["edges"]}
    assert client.get(p + "/landscape-records/spec-T-A").json()["attributes"]["dbh_cm"] is None
    assert (
        client.get(p + "/landscape-records/spec-T-A").json()["attributes"][
            "root_collar_diameter_cm"
        ]
        == 8
    )
    assert (
        client.get(p + "/landscape-records/spec-T-B").json()["attributes"][
            "root_collar_diameter_cm"
        ]
        == 20
    )
    econ = client.get(p + "/economic-inputs/" + pack["input_version_id"]).json()
    assert next(l for l in econ["cost_lines"] if l["line_id"] == "unknown")["unit_price"] is None
    public = [
        client.get(p + "/provenance/" + i).json()
        for i in pack["provenance_ids"]
        if i.startswith("public-references")
    ]
    assert len(public) == 2 and all(
        v["data_class"] == "public_reference" and v["external_transfer"] == "denied" for v in public
    )
    assert (
        client.get(p + "/branches/branch_main/impact-basis").json()[
            "active_impact_basis_version_id"
        ]
        is None
    )
    assert manifest["expectations"]["cost"]["potential_avoidance"] == "1300000"
    assert manifest["expectations"]["schedule"]["expected_finish_days"] == [5, 5, 6]


def test_csv_upload_reuses_import_worker_and_preserves_logical_record_offsets(client):
    path = new_project(client)
    data = 'procurement_item_id,설명,가격\r\nPO-2,"주문, 개정\r\n확인",\r\n'.encode("utf-8-sig")
    src = upload(client, path, "발주.csv", "text/csv", "csv", data)
    jid = start(client, path, src["source_version_id"])
    report, candidates = result(client, path, jid)
    assert report["calibration_required"] is False
    assert report["candidate_entity_count"] == 0
    features = {v["feature"]["key"]: v["feature"] for v in candidates}
    parsed = list(csv.reader(StringIO(data.decode("utf-8-sig"), newline="")))
    cell = client.get(path + "/evidence/" + features["R2C2"]["evidence_id"]).json()
    assert cell["locator"] == "R2C2" and cell["quote"] == parsed[1][1]
    non_spatial = write(
        client,
        "POST",
        path + "/imports",
        {
            "source_version_id": src["source_version_id"],
            "calibration_version_id": "spatial",
            "mapping_profile_id": None,
        },
    )
    assert non_spatial.status_code == 422 and non_spatial.json()["code"] == "NON_SPATIAL_SOURCE"
    assert client.get(path + "/evidence/" + features["R2C3"]["evidence_id"]).json()["quote"] is None
    row = client.get(path + "/evidence/" + features["R2"]["evidence_id"]).json()
    assert row["quote"].encode() in data and row["locator_type"] == "csv_row"


@pytest.mark.parametrize("data", [b"x,x\n1,2\n", b"x,y\n1,2,3\n", b"x,y\n", b"x,y\n\xff,2\n"])
def test_bad_csv_never_produces_a_partial_table(data):
    with pytest.raises(ValueError):
        parse(data)
