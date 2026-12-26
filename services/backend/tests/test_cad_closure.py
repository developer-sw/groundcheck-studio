"""Synthetic, version-scoped building repairs and immutable multi-selection."""

from copy import deepcopy
from uuid import uuid4

import pytest
from shapely.geometry import Polygon

from services.backend.app import cad_buildings, cad_review
from services.backend.app.adapters.dxf import parse
from services.backend.app.store import Problem
from services.backend.tests.test_cad_buildings import ENTRY, bytes_of, drawing
from services.backend.tests.test_import_flow import (
    apply,
    branch_info,
    new_project,
    result,
    upload,
)
from services.backend.tests.test_projects import state, write
from services.backend.tests.test_reimport import manual, undo

MM = [0.001, 0, 0, 0, 0.001, 0, 0, 0, 1]
SQUARE = [[0, 0], [4000, 0], [4000, 4000], [0, 4000]]


def decision(handle, field="building_close_gap"):
    return {**ENTRY, "target_field": field, "cad_selector": {"handle": handle}}


def line(
    doc, x=0, *, gap=0.05, closed=False, duplicate=False, number="614", floor="8F"
):
    model = doc.modelspace()
    points = [[x + a, b] for a, b in SQUARE]
    if duplicate:
        points[1:1] = [points[1]] * 3
    if not closed:
        points.append([x, gap])
    outline = model.add_lwpolyline(points, close=closed, dxfattribs={"layer": "shell"})
    model.add_text(number).set_placement((x + 1000, 1200))
    model.add_text(floor).set_placement((x + 1500, 2400))
    return outline.dxf.handle


def inspect(doc, key, matrix, action=None):
    entries = [ENTRY] + ([decision(key, action)] if action else [])
    profile = {"entries": entries, "source_version_id": "v1"}
    cad_review.validate_profile(profile)
    items = parse(bytes_of(doc), version=3)["items"]
    rules = cad_review.index_rules(profile)
    mapped = [i["key"] for i in items if cad_review.classify(i, rules)[0] == "building"]
    original = deepcopy(items)
    review = cad_buildings.review(
        items, mapped, {}, str, entries=entries, matrix=matrix
    )
    assert original == items
    return review[key]


@pytest.mark.parametrize(
    ("gap", "matrix", "reason"),
    [
        (0.05, None, "BUILDING_CLOSURE_SCALE"),
        (0.1, MM, None),
        (0.10001, MM, "BUILDING_CLOSURE_GAP"),
        (2750, MM, "BUILDING_CLOSURE_GAP"),
        (0.05, [1, 0, 0, 0, 1, 0, 0, 0, 1], "BUILDING_CLOSURE_GAP"),
        (0.05, [0, -0.002, 11, 0.002, 0, -17, 0, 0, 1], None),
    ],
)
def test_reviewed_gap_is_measured_in_project_metres(gap, matrix, reason):
    doc = drawing()
    key = line(doc, gap=gap)
    offered = inspect(doc, key, matrix)
    assert "BUILDING_OPEN_OUTLINE" in offered.warnings
    held = inspect(doc, key, matrix, "building_hold_gap")
    assert held.closure["state"] == "held" and held.closure["reason"] == reason
    assert "BUILDING_CLOSURE_HELD" in held.warnings
    review = inspect(doc, key, matrix, "building_close_gap")
    assert review.closure["reason"] == reason
    if reason:
        assert reason in review.warnings and review.closure["state"] == "blocked"
        assert offered.closure["ring"] is None
    else:
        assert offered.closure["state"] == "available" and offered.floors == {8}
        assert not review.warnings and review.closure["state"] == "requested"
        assert review.closure["method"] == "merge_to_start"
        assert review.closure["gap_m"] == pytest.approx(0.0001)
        assert review.closure["before"] == [*SQUARE, [0, gap]]
        assert review.closure["ring"] == [*SQUARE, SQUARE[0]]


@pytest.mark.parametrize(
    ("points", "reason"),
    [
        ([[0, 0], [5, 5], [0, 5], [5, 0], [0.001, 0]], "INVALID"),
        ([[0, 0], [8, 4], [0, 0.01]], "DEGENERATE"),
        ([[0, 0], [5, 0], [5, 0], [5, 7], [0, 0.01]], "DUPLICATE"),
        ([[0, 0], [2, 0], [2, 5], [0, 0.04]], "GAP"),
        ([[0, 0], [2, 0], [4, 0], [0, 0.01]], "INVALID"),
        ([[1e17, 0], [1e17 + 1024, 0], [1e17, 1024], [1e17, 0.01]], "PRECISION"),
    ],
)
def test_invalid_and_unresolvable_merges_are_never_approved(points, reason):
    item = {"attributes": {"entity_type": "LWPOLYLINE"}}
    info = cad_buildings.endpoint_review(
        item, points, MM, invalid=False, requested=True
    )
    assert info["reason"] == "BUILDING_CLOSURE_" + reason
    assert info["ring"] is None and info["state"] == "blocked"


def test_render_cap_rejects_vertices_that_collapse_at_local_float_precision():
    poly = Polygon([(0, 0), (10, 0), (10, 10), (10 - 1e-9, 10), (0, 10)])
    assert poly.is_valid and not cad_buildings.valid_caps(poly)


def test_raw_duplicates_preserved_on_closed_faces_and_repair_never_relabels_conflicts():
    doc = drawing()
    closed = line(doc, closed=True, duplicate=True)
    candidate = inspect(doc, closed, MM)
    assert not candidate.warnings and candidate.details()["duplicate_count"] == 3
    assert inspect(doc, closed, MM, "building_close_gap").warnings == {
        "BUILDING_CLOSURE_NOT_OPEN"
    }
    key = line(doc, x=5500, number="617")
    doc.modelspace().add_text("19F").set_placement((6500, 2000))
    pending = inspect(doc, key, MM, "building_close_gap")
    assert pending.closure["reason"] == "BUILDING_FLOOR_CONFLICT"
    assert pending.closure["state"] == "blocked" and len(pending.floor_ids) == 2


def test_repair_decisions_bind_one_handle_and_source_version():
    rule = decision("AB")
    for profile in [
        {"entries": [ENTRY, rule]},
        {"source_version_id": "sample", "entries": [rule]},
        {
            "source_version_id": "sample",
            "entries": [ENTRY, rule, decision("AB", "building_hold_gap")],
        },
        {
            "source_version_id": "sample",
            "entries": [ENTRY, {**rule, "cad_selector": {"entity_type": "LINE"}}],
        },
        {
            "source_version_id": "sample",
            "entries": [ENTRY, {**rule, "target_unit": "m"}],
        },
    ]:
        with pytest.raises(Problem, match="endpoint repair"):
            cad_review.validate_profile(profile)


def pin_mapping(client, p, sid, mid):
    context, etag = state(client, p)
    manifest = client.get(
        p + "/source-manifests/" + context["source_manifest_version_id"]
    ).json()
    manifest.update(
        source_manifest_version_id=str(uuid4()),
        source_version_ids=list(dict.fromkeys([*manifest["source_version_ids"], sid])),
        mapping_profile_versions=[mid],
    )
    assert write(client, "POST", p + "/source-manifests", manifest).status_code == 201
    context["source_manifest_version_id"] = manifest["source_manifest_version_id"]
    saved = write(
        client, "PUT", p + "/branches/branch_main/context", context, etag=etag
    )
    assert saved.status_code == 200, saved.text


def ingest(client, p, sid, mid, entries):
    profile = {
        "mapping_profile_id": mid,
        "version": mid,
        "source_version_id": sid,
        "source_kind": "dxf",
        "entries": entries,
    }
    saved = write(client, "POST", p + "/mapping-profiles", profile)
    assert saved.status_code == 201, saved.text
    job = write(
        client,
        "POST",
        p + "/imports",
        {
            "source_version_id": sid,
            "cad_mode": "instances",
            "mapping_profile_id": mid,
            "calibration_version_id": None,
        },
    )
    assert job.status_code == 202, job.text
    jid = job.json()["job_id"]
    _, candidates = result(client, p, jid)
    return jid, {
        c["feature"]["key"]: c
        for c in candidates
        if "building_review" in c["feature"]["attributes"]
    }


def batch(client, p, jid, candidates):
    return write(
        client,
        "POST",
        p + "/imports/" + jid + "/change-sets",
        {
            "import_result_id": jid,
            "base_review_context_id": branch_info(client, p)[0]["review_context_id"],
            "selected_candidate_ids": [c["candidate_id"] for c in candidates],
        },
    )


def test_api_batch_accept_hold_repair_duplicate_undo_reapply_and_ordinary_delete(
    client,
):
    doc = drawing()
    keys = [
        line(doc, x=i * 5500, closed=True, duplicate=i == 1, number=str(401 + i))
        for i in range(3)
    ]
    opened = line(doc, x=18100, number="407")
    p = new_project(client)
    sid = upload(client, p, "courts.dxf", "image/vnd.dxf", "dxf", bytes_of(doc))[
        "source_version_id"
    ]

    def entities(receipt):
        return client.get(p + "/scenes/" + receipt["scene_revision_id"]).json()[
            "entities"
        ]

    first, original = ingest(client, p, sid, "plain", [ENTRY])
    pin_mapping(client, p, sid, "plain")
    assert original[opened]["entity"] is None
    assert len(original[keys[1]]["feature"]["geometry"]["rings"][0]) == 8
    assert batch(client, p, first, original.values()).status_code == 422
    assert not entities(branch_info(client, p)[0])
    placed = apply(client, p, batch(client, p, first, [original[k] for k in keys]))
    initial = entities(placed)
    assert len(initial) == 3
    held_job, held = ingest(
        client, p, sid, "held", [ENTRY, decision(opened, "building_hold_gap")]
    )
    assert held[opened]["entity"] is None
    assert "BUILDING_CLOSURE_HELD" in held[opened]["warnings"]
    job, repaired = ingest(client, p, sid, "merged", [ENTRY, decision(opened)])
    merged = repaired[opened]
    history = merged["feature"]["attributes"]["building_review"]["closure"]
    assert history["mapping_profile_id"] == "merged" and history["handle"] == opened
    assert history["state"] == "requested" and history["source_version_id"] == sid
    assert merged["feature"]["geometry"] == original[opened]["feature"]["geometry"]
    assert merged["feature"]["geometry"]["type"] == "polyline"
    assert merged["entity"]["geometry"]["type"] == "polygon"
    pin_mapping(client, p, sid, "merged")
    draft = batch(client, p, job, repaired.values())
    assert draft.status_code == 201, draft.text
    assert len(draft.json()["commands"]) == 1
    assert draft.json()["commands"][0]["entity"] == merged["entity"]
    assert entities(branch_info(client, p)[0]) == initial
    change = draft.json()["change_set_id"]
    preview = write(
        client, "POST", p + "/change-sets/" + change + "/preview", None
    ).json()
    assert entities(branch_info(client, p)[0]) == initial
    body = {
        k: preview[k]
        for k in (
            "preview_id",
            "payload_sha256",
            "candidate_sha256",
            "base_review_context_id",
        )
    }
    body["acknowledged_finding_ids"] = []
    endpoint = p + "/branches/branch_main/change-sets/" + change + "/apply"
    key, etag = str(uuid4()), branch_info(client, p)[1]
    saved = write(client, "POST", endpoint, body, key=key, etag=etag)
    assert saved.status_code == 200, saved.text
    assert (
        write(client, "POST", endpoint, body, key=key, etag=etag).json() == saved.json()
    )
    full = entities(saved.json())
    assert len(full) == 4 and full[:3] == initial
    assert full[-1]["entity_id"] == merged["entity"]["entity_id"]
    assert (
        batch(client, p, job, repaired.values()).json()["code"]
        == "SOURCE_ELEMENT_EXISTS"
    )
    removed = undo(client, p, saved.json())
    assert entities(removed) == initial
    stale = write(client, "POST", endpoint, body, etag=branch_info(client, p)[1])
    assert stale.status_code == 409
    restored = apply(client, p, batch(client, p, job, repaired.values()))
    assert entities(restored) == full
    assert entities(placed) == initial
    assert (
        "BUILDING_CLOSURE_HELD"
        in next(
            c for c in result(client, p, held_job)[1] if c["feature"]["key"] == opened
        )["warnings"]
    )
    deleted = manual(
        client,
        p,
        [
            {
                "type": "delete_entity",
                "entity_id": full[-1]["entity_id"],
                "reason": "Explicit removal",
                "requirement_ids": [],
            }
        ],
    )
    apply(client, p, deleted)
    assert batch(client, p, job, [merged]).json()["code"] == "ENTITY_ID_CONFLICT"
