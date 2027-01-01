from io import StringIO

import ezdxf
import pytest

from services.backend.app import import_jobs, worker
from services.backend.tests.test_import_flow import (
    activate,
    apply,
    branch_info,
    new_project,
    upload,
)
from services.backend.tests.test_projects import write


@pytest.mark.parametrize("historical", [True, False])
def test_reviewed_symbol_schedule_and_legacy_import_do_not_change_each_other(
    client, monkeypatch, historical
):
    expanded, placed = (2, 3) if historical else (4, 5)
    if historical:
        monkeypatch.setitem(import_jobs.CURRENT_VERSIONS, "dxf", expanded)
        monkeypatch.setattr(import_jobs, "DXF_INSTANCES", placed)
    project = new_project(client)
    doc = ezdxf.new("R2013")
    doc.units = 6
    doc.layers.new("design")
    block = doc.blocks.new("round symbol", base_point=(5, 3))
    block.add_circle((5, 3), 2)
    for i in range(3):
        doc.modelspace().add_blockref(
            block.name, (20 + i * 8, 9), dxfattribs={"layer": "design", "rotation": 90}
        )
    paper = doc.layout()
    symbol = paper.add_blockref(block.name, (8, 3), dxfattribs={"layer": "design"})
    actual = paper.add_text("3")
    weighted = paper.add_text("5")
    spec = paper.add_text("Diameter subject to survey")
    buffer = StringIO()
    doc.write(buffer)
    src = upload(
        client,
        project,
        "symbol-study.dxf",
        "image/vnd.dxf",
        "dxf",
        buffer.getvalue().encode(),
    )
    sid = src["source_version_id"]
    mapping = {
        "mapping_profile_id": "review",
        "version": "1",
        "source_kind": "dxf",
        "source_version_id": sid,
        "entries": [
            {
                "source_path": "design",
                "target_field": "tree",
                "source_unit": None,
                "target_unit": None,
                "cad_selector": {"entity_type": "INSERT", "block_name": block.name},
            }
        ],
        "cad_schedule_rows": [
            {
                "symbol_key": symbol.dxf.handle,
                "actual_key": actual.dxf.handle,
                "recognized_key": weighted.dxf.handle,
                "specification_key": spec.dxf.handle,
            }
        ],
    }
    assert (
        write(client, "POST", project + "/mapping-profiles", mapping).status_code == 201
    )
    req = {
        "source_version_id": sid,
        "calibration_version_id": None,
        "mapping_profile_id": None,
    }
    for version, extra in [
        (expanded, {}),
        (placed, {"cad_mode": "instances"}),
        (placed, {"cad_mode": "instances", "mapping_profile_id": "review"}),
    ]:
        job = write(client, "POST", project + "/imports", req | extra).json()
        assert job["adapter_version"] == version and worker.run_one()
        report = client.get(project + "/imports/" + job["job_id"]).json()
        assert report["adapter_version"] == version
    assert report["candidate_entity_count"] == 3 and report["text_count"] == 3
    (row,) = report["cad_schedule_rows"]
    assert (row["actual_count"], row["recognized_count"]) == (3, 5)
    assert (
        client.get(project + "/evidence/" + row["recognized_evidence_id"]).json()[
            "quote"
        ]
        == "5"
    )
    candidates = client.get(
        project + "/imports/" + job["job_id"] + "/candidates?limit=200"
    ).json()["items"]
    eligible = [c for c in candidates if c["entity"]]
    assert all(
        c["entity"]["kind"] == "tree" and not c["entity"]["properties"]
        for c in eligible
    )
    assert len({c["entity"]["cad_instance"]["definition_id"] for c in eligible}) == 1
    assert all(c["entity"]["vertical"]["z_max_m"] is None for c in eligible)
    ctx = activate(client, project, sid, mid="review")
    draft = write(
        client,
        "POST",
        project + "/imports/" + job["job_id"] + "/change-sets",
        {
            "base_review_context_id": ctx,
            "import_result_id": job["job_id"],
            "selected_candidate_ids": [c["candidate_id"] for c in eligible],
        },
    )
    apply(client, project, draft)
    doc = client.get(
        project + "/scenes/" + branch_info(client, project)[0]["scene_revision_id"]
    ).json()
    assert len(doc["entities"]) == 3
    assert {e["entity_id"] for e in doc["entities"]} == {
        c["entity"]["entity_id"] for c in eligible
    }
    bad = write(
        client, "POST", project + "/imports", req | {"mapping_profile_id": "review"}
    )
    assert bad.status_code == 422 and bad.json()["code"] == "INVALID_CAD_MODE"
