"""Original linework has different eligibility and identity from facade examples."""

import pytest

from services.backend.tests.gc05_fixture import study
from services.backend.tests.test_cad_buildings import bytes_of
from services.backend.tests.test_cad_closure import batch, pin_mapping
from services.backend.tests.test_cad_height_lines import _edit, _ingest, decision
from services.backend.tests.test_import_flow import (
    apply,
    branch_info,
    new_project,
    upload,
)
from services.backend.tests.test_reimport import manual, undo


def publish(client, *, synthetic=True):
    p = new_project(client)
    sid = upload(
        client,
        p,
        "traces.dxf",
        "image/vnd.dxf",
        "dxf",
        bytes_of(study()),
        synthetic=synthetic,
    )["source_version_id"]
    _, candidates = _ingest(client, p, sid, "mapped")
    proof = candidates["731"]["feature"]["attributes"]["building_review"][
        "zone_proposal"
    ]
    job, chosen = _ingest(client, p, sid, "adopted", [decision(proof)])
    pin_mapping(client, p, sid, "adopted")
    receipt = apply(client, p, batch(client, p, job, chosen.values()))
    return p, receipt, chosen["731"]["entity"], chosen["732"]["entity"]


def test_original_strokes_survive_instance_and_scene_changes(client):
    project, receipt, building, mirrored = publish(client)
    before = branch_info(client, project)

    def url(r):
        return project + "/scenes/" + r["scene_revision_id"] + "/building-lines"

    def read(r):
        response = client.get(url(r))
        assert response.status_code == 200, response.text[:200]
        assert response.headers["cache-control"] == "private, no-store"
        value = response.json()
        assert value["scene_revision_id"] == r["scene_revision_id"]
        return {b["entity_id"]: b for b in value["buildings"]}

    first = read(receipt)
    assert branch_info(client, project) == before
    assert first == read(receipt)
    assert (
        client.get(
            url(receipt), headers={"Authorization": "Bearer local-viewer"}
        ).status_code
        == 403
    )
    assert (
        client.get(url(receipt).replace(project, new_project(client))).status_code
        == 404
    )
    a = first[building["entity_id"]]
    b = first[mirrored["entity_id"]]
    assert a["source"]["insert_path"] != b["source"]["insert_path"]
    assert {x["handle"] for x in a["paths"]} == {x["handle"] for x in b["paths"]}
    assert {x["id"] for x in a["paths"]}.isdisjoint(x["id"] for x in b["paths"])
    assert sum(x["role"] == "front" for x in a["paths"]) == 4
    inner = [x for x in a["paths"] if x["layer"] == "UNKNOWN-OPEN"]
    assert len(inner) == 8
    assert all(not x["closed"] and len(x["edges"]) == 1 for x in inner)
    assert not any(x["supports"] for x in b["paths"])  # no approved storey height

    cut = building["height_zones"]["boundaries"][0]
    command = _edit(building)
    command["offsets_m"][cut["boundary_id"]] = 1
    changed = apply(client, project, manual(client, project, [command]))
    current = read(changed)
    assert current[mirrored["entity_id"]] == b
    updated = current[building["entity_id"]]
    assert updated["version_id"] != a["version_id"]
    assert {x["id"]: x["edges"] for x in a["paths"]} == {
        x["id"]: x["edges"] for x in updated["paths"]
    }
    assert any(
        sorted(s["length_m"] for s in x["supports"]) == pytest.approx([1, 5])
        for x in updated["paths"]
        if x["role"] == "front"
    )
    assert first == read(receipt)
    restored = read(undo(client, project, changed))
    assert restored[building["entity_id"]]["paths"] == a["paths"]


def test_export_is_explicit_indexed_and_version_pinned(client):
    import numpy as np

    from services.backend.tests.test_collaboration_exports import drain
    from services.backend.tests.test_export_detail_lifecycle import (
        download,
        request_for,
        run,
    )

    project, _, building, mirror = publish(client)
    apply(
        client,
        project,
        manual(
            client,
            project,
            [
                {
                    "type": "set_property",
                    "entity_id": mirror["entity_id"],
                    "requirement_ids": [],
                    "property": {
                        "key": "floor_height_m",
                        "unit": "m",
                        "state": "assumed",
                        "value": 2.8,
                        "evidence_ids": [],
                    },
                }
            ],
        ),
    )
    body = request_for(client, project)
    request = body["detail_glb"]
    source = client.get(
        project + "/scenes/" + request["scene_revision_id"] + "/building-lines"
    ).json()
    walls = client.get(
        project
        + "/scenes/"
        + request["scene_revision_id"]
        + "/building-lines?wall_review=true"
    ).json()
    ordinary = run(client, project, body)["job_id"]
    request["building_lines"] = False
    assert run(client, project, body)["job_id"] == ordinary
    request["building_lines"] = True
    rid = run(client, project, body)["job_id"]
    assert rid != ordinary
    assert run(client, project, body)["job_id"] == rid
    edit = _edit(building)
    edit["offsets_m"][building["height_zones"]["boundaries"][0]["boundary_id"]] = 1
    apply(client, project, manual(client, project, [edit]))
    drain()
    basic, _ = download(client, project, ordinary)
    assert "building_lines" not in basic.info["detail_manifest"]
    assert not any(n["extras"]["kind"] == "cad_plan_lines" for n in basic.doc["nodes"])
    result, _ = download(client, project, rid)
    assert (
        result.info["detail_manifest"]["building_lines"]["edition"] == source["edition"]
    )
    assert result.info["scene_revision_id"] == request["scene_revision_id"]
    by_id = {b["entity_id"]: b for b in source["buildings"]}
    nodes = [n for n in result.doc["nodes"] if n["extras"]["kind"] == "cad_plan_lines"]
    assert len(nodes) == len(by_id) == 2
    for n in nodes:
        extras = n["extras"]
        proof = by_id.pop(extras["entity_id"])
        assert extras["source"] == proof["source"]
        assert extras["version_id"] == proof["version_id"]
        (prim,) = result.doc["meshes"][n["mesh"]]["primitives"]
        assert prim["mode"] == 1
        indices = result.read(prim["indices"]).reshape(-1, 2)
        vertices = result.read(prim["attributes"]["POSITION"]) + n["translation"]
        points = vertices[:, [0, 2]] * [1, -1] + result.info["origin_xy_m"]
        assert np.allclose(vertices[:, 1], proof["base_m"])
        assert len({tuple(sorted(ij)) for ij in indices}) == len(indices)
        for archived, api in zip(extras["paths"], proof["paths"], strict=True):
            assert archived["id"] == api["id"]
            assert archived["supports"] == api["supports"]
            for edge, row in zip(archived["edges"], api["edges"], strict=True):
                for i, s in enumerate(edge["segments"]):
                    actual = points[indices[abs(s) - 1]]
                    np.testing.assert_allclose(
                        actual if s > 0 else actual[::-1],
                        row["points"][i : i + 2],
                        atol=1e-4,
                        rtol=0,
                    )
    assert not by_id
    assert "wall_edition" not in basic.info["detail_manifest"]
    assert "plan_encoding" not in basic.info["detail_manifest"]
    assert result.info["detail_manifest"]["plan_encoding"] == "cad-plan-f32-v1"
    assert result.info["detail_manifest"]["wall_edition"] == "wall-review-v1"
    sheets = {row["entity_id"]: row["wall_review"] for row in walls["buildings"]}
    for node in nodes:
        extras = node["extras"]
        assert extras["wall_review"] == sheets[extras["entity_id"]]
    expected = {
        level["id"]: (key, stack, level)
        for key, sheet in sheets.items()
        for stack in sheet["stacks"]
        for level in stack["levels"]
        if level["display"] == "assumed"
    }
    assert expected
    for node in result.doc["nodes"]:
        meta = node["extras"]
        if meta["kind"] == "facade_floor":
            key, stack, level = expected.pop(meta["storey_id"])
            assert meta["entity_id"] == key
            assert meta["piece_id"] == stack["piece_id"]
            assert meta["hand"] == stack["hand"]
            assert meta["source_path_id"] == stack["path_id"]
            for field in ("floor", "bottom_m", "top_m"):
                assert meta[field] == level[field]
    assert not expected


def test_scale_audit_and_policy_are_rechecked_on_cache_hits(client, monkeypatch):
    from services.backend.app import building_lines
    from services.backend.tests.test_cad_scale_review import audit
    from services.backend.tests.test_projects import write

    p, receipt, _, _ = publish(client, synthetic=False)
    view = p + "/scenes/" + receipt["scene_revision_id"] + "/building-lines"
    first = client.get(view).json()
    rows = first["buildings"]
    assert len(rows) == 2 and all(len(b["floor_labels"]) == 4 for b in rows)
    original = building_lines.analyze

    def unexpected(*a, **kwargs):
        raise AssertionError("immutable snapshot should be reused")

    monkeypatch.setattr(building_lines, "analyze", unexpected)
    assert first == client.get(view).json()
    monkeypatch.setattr(building_lines, "analyze", original)
    ref = rows[0]["source"]
    audit(
        client,
        p,
        {"source_version_id": ref["source_version_id"], "sha256": ref["source_sha256"]},
    )
    held = client.get(view).json()
    assert all(
        not b["paths"] and "CAD_SCALE_REVIEW" in b["warnings"][0]
        for b in held["buildings"]
    )
    assert client.get(view).json() == held
    assert write(client, "PATCH", p, {"data_policy": "synthetic_only"}).is_success
    assert client.get(view).status_code == 403
