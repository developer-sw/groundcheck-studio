from copy import deepcopy
from math import cos, dist, sin
from uuid import uuid4

import pytest

from services.backend.app import footprints
from services.backend.tests.test_projects import CREATE, PROJECTS, write


def studio(client):
    project = write(client, "POST", PROJECTS, CREATE).json()["project_id"]
    path = PROJECTS + "/" + project
    branch = client.get(path + "/branches/branch_main").json()
    context = client.get(path + "/contexts/" + branch["active_review_context_id"]).json()
    catalog = client.get(path + "/catalogs/" + context["catalog_version_id"]).json()
    facility = next(i for i in catalog["items"] if i["kind"] == "facility")
    return path, facility


def rectangle(length, width, angle=0, center=(8, 8)):
    cx, cy = center
    ring = []
    for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        x, y = a * length / 2, b * width / 2
        ring.append([cx + x * cos(angle) - y * sin(angle), cy + x * sin(angle) + y * cos(angle)])
    return {"type": "polygon", "rings": [[*ring, ring[0].copy()]]}


def facility(item, mode):
    entity = {
        "entity_id": "shelter",
        "kind": "facility",
        "type_schema_version": "1.0",
        "layer_id": "layer_facility",
        "label": item["name"],
        "geometry": rectangle(5, 3),
        "vertical": {"z_min_m": None, "z_max_m": None, "status": "unknown", "note": None},
        "properties": deepcopy(item["properties"]),
        "catalog_item_id": item["catalog_item_id"],
        "locked": False,
        "evidence_ids": item["evidence_ids"],
        "canonical_geometry_asset": None,
        "derived_mesh_asset_id": None,
    }
    if mode:
        entity["footprint_mode"] = mode
    return {"type": "add_entity", "entity": entity, "requirement_ids": []}


def dimension(key, value):
    return {
        "type": "set_property",
        "entity_id": "shelter",
        "requirement_ids": [],
        "property": {
            "key": key,
            "value": value,
            "unit": "m",
            "state": "unknown" if value is None else "assumed",
            "evidence_ids": [],
        },
    }


def replace(geometry):
    return {
        "type": "replace_geometry",
        "entity_id": "shelter",
        "geometry": geometry,
        "requirement_ids": [],
    }


def current(client, path):
    branch = client.get(path + "/branches/branch_main").json()
    return client.get(path + "/scenes/" + branch["head_revision_id"]).json()["entities"]


def draft(client, path, *commands, reason="치수 조정"):
    head = client.get(path + "/branches/branch_main").json()
    change = {
        "change_set_id": str(uuid4()),
        "commands": list(commands),
        "project_id": head["project_id"],
        "branch_id": "branch_main",
        "origin": "manual",
        "base_scene_revision_id": head["head_revision_id"],
        "base_review_context_id": head["active_review_context_id"],
        "evidence_ids": [],
        "reason": reason,
    }
    return write(client, "POST", path + "/change-sets", change)


def preview(client, path, change):
    assert change.status_code == 201, change.text
    return write(
        client, "POST", path + "/change-sets/" + change.json()["change_set_id"] + "/preview", None
    )


def apply(client, path, result):
    assert result.status_code == 200, result.text
    proposed = result.json()
    branch = path + "/branches/branch_main"
    etag = client.get(branch).headers["etag"]
    body = {
        key: proposed[key]
        for key in ("preview_id", "candidate_sha256", "payload_sha256", "base_review_context_id")
    }
    return write(
        client,
        "POST",
        branch + "/change-sets/" + proposed["change_set_id"] + "/apply",
        {**body, "acknowledged_finding_ids": []},
        etag=etag,
    )


def commit(client, path, change):
    result = apply(client, path, preview(client, path, change))
    assert result.status_code == 200, result.text
    return result.json()


def test_oriented_facility_dimensions_and_exact_undo(client):
    path, item = studio(client)
    commit(client, path, draft(client, path, facility(item, "catalog_rectangle")))
    rotation = replace(rectangle(5, 3, 0.48))
    commit(client, path, draft(client, path, rotation))
    before = current(client, path)
    invalid = replace(rectangle(5, 4, 0.48))
    assert draft(client, path, invalid).json()["code"] == "FOOTPRINT_DIMENSION_MISMATCH"
    for value in (None, 0, -1):
        assert draft(client, path, dimension("width_m", value)).status_code == 422
    assert current(client, path) == before
    changes = draft(client, path, dimension("length_m", 9), dimension("width_m", 4.5))
    prepared = preview(client, path, changes)
    assert current(client, path) == before
    receipt = apply(client, path, prepared).json()
    (resized,) = current(client, path)
    ring = resized["geometry"]["rings"][0]
    assert dist(ring[0], ring[1]) == pytest.approx(9)
    assert dist(ring[1], ring[2]) == pytest.approx(4.5)
    for point, expected in zip(ring, rectangle(9, 4.5, 0.48)["rings"][0]):
        assert point == pytest.approx(expected)
    assert resized["vertical"] == before[0]["vertical"]
    assert resized["footprint_mode"] == "catalog_rectangle"
    assert {p["key"]: p["value"] for p in resized["properties"]} == {"length_m": 9, "width_m": 4.5}
    undo = write(
        client,
        "POST",
        path + "/branches/branch_main/undo-proposals",
        {
            "base_review_context_id": receipt["review_context_id"],
            "receipt_id": receipt["receipt_id"],
        },
    )
    commit(client, path, undo)
    assert current(client, path) == before


@pytest.mark.parametrize("mode", ["reference", None])
def test_reference_footprint_keeps_its_source_shape(client, mode):
    path, item = studio(client)
    add = facility(item, mode)
    add["entity"]["geometry"]["rings"][0].insert(2, [10.7, 8.1])
    commit(client, path, draft(client, path, add, reason="Source outline"))
    (reference,) = current(client, path)
    commit(client, path, draft(client, path, dimension("length_m", 11), dimension("width_m", None)))
    (edited,) = current(client, path)
    assert edited["geometry"] == reference["geometry"]
    assert next(p for p in edited["properties"] if p["key"] == "width_m")["value"] is None


def test_legacy_placement_rejects_old_preview_without_rewriting_history(client, monkeypatch):
    path, item = studio(client)
    initial = commit(
        client, path, draft(client, path, facility(item, None), reason="카탈로그 항목 배치")
    )
    head = current(client, path)
    change = draft(client, path, dimension("width_m", 7))
    with monkeypatch.context() as legacy:
        legacy.setattr(footprints, "drives_geometry", lambda *args: False)
        outdated = preview(client, path, change)
    rejection = apply(client, path, outdated)
    assert (rejection.status_code, rejection.json()["code"]) == (409, "STALE_PREVIEW")
    assert current(client, path) == head
    commit(client, path, change)
    ring = current(client, path)[0]["geometry"]["rings"][0]
    assert dist(ring[1], ring[2]) == pytest.approx(7)
    immutable = client.get(path + "/scenes/" + initial["scene_revision_id"]).json()["entities"]
    assert immutable == head and "footprint_mode" not in immutable[0]
