"""Rotated sections, evidence gaps and unverified projections. Synthetic source only."""

import math
from copy import deepcopy

import pytest
from shapely import Polygon

from services.backend.app import zone_decisions
from services.backend.app.store import Problem
from services.backend.tests.gc04_fixture import drawing
from services.backend.tests.test_cad_buildings import bytes_of
from services.backend.tests.test_cad_closure import batch, pin_mapping
from services.backend.tests.test_cad_height_lines import (
    _edit,
    _ingest,
    decision,
    inspect,
)
from services.backend.tests.test_import_flow import (
    apply,
    branch_info,
    new_project,
    result,
    upload,
)
from services.backend.tests.test_reimport import manual, undo


def test_both_endpoints_short_are_shown_as_inference_on_the_positive_y_axis():
    review, single = inspect(drawing(annexes=False, levels=(12, 12, 12, 9))).values()
    assert single.floors == {15} and not single.zone_proposal
    proposal = review.zone_proposal
    assert proposal and proposal["axis"] == "Y"
    assert proposal["offset_direction"] == pytest.approx([0, 1])
    assert [r["floors"] for r in proposal["labels"]] == [12, 12, 12, 9]
    assert not proposal["projections"]
    (cut,) = proposal["cuts"]
    assert cut["delta_m"] == pytest.approx([0.012, 4.4])
    assert cut["raw_m"] == pytest.approx(3.588)
    assert cut["extension_m"] == pytest.approx(4.412)
    assert len(proposal["seams"]) == 2
    assert [s["offset_m"] for s in cut["parallels"]] == pytest.approx([0.053])
    assert [s["layer"] for s in cut["hatches"]] == ["PAVING"]
    assert [s["offset_m"] for s in cut["model_lines"]] == pytest.approx([0.03])
    assert cut["model_lines"][0]["evidence_id"]
    model = zone_decisions.adopt(proposal, decision(proposal))
    assert len(model["zones"]) == 2 and not model.get("projection_parts")


def test_two_distinct_horizontal_bays_require_explicit_height_review():
    review, other = inspect(drawing()).values()
    assert other.floors == {15}
    proposal = review.zone_proposal
    assert proposal and not review.height_zones
    first, last = proposal["cuts"]
    assert first["primary_gap_m"] == pytest.approx(0.0012)
    assert first["gap_m"] == pytest.approx(0)
    assert len(first["primary_gaps"]) == 2 and not first["gaps"]
    assert sum(s["secondary"] for s in first["segments"]) == 2
    assert first["raw_m"] == pytest.approx(8)
    assert last["extension_m"] == pytest.approx(9.412)
    assert sorted(v["depth_m"] for v in proposal["projections"]) == pytest.approx(
        [2, 5]
    )
    assert sum(v["area_m2"] for v in proposal["projections"]) == pytest.approx(41)
    assert proposal["missing_m2"] == pytest.approx(41)
    assert {v["layer"] for v in proposal["projection_lines"]} == {"GRID", "PAVING"}
    with pytest.raises(Problem):
        zone_decisions.adopt(proposal, decision(proposal))
    accepted = {**decision(proposal), "confirm_projection": True}
    initial = zone_decisions.adopt(proposal, accepted)
    assert initial["confirm_projection"]
    assert [r["floors"] for r in initial["zones"]] == [13, 10, 7]
    assert len(initial["projection_parts"]) == 3
    changed = {
        **accepted,
        "offsets_m": {**accepted["offsets_m"], last["boundary_id"]: 0.4},
    }
    moved = zone_decisions.adopt(proposal, changed)
    assert [b["points"][0][1] for b in moved["boundaries"]] == pytest.approx([12, 22.4])
    assert [z["area_m2"] for z in moved["zones"]] == pytest.approx([102, 105.2, 73.8])
    assert math.fsum(
        Polygon(p["rings"][0]).area for p in moved["projection_parts"]
    ) == pytest.approx(41)
    assert initial["projection_parts"] != moved["projection_parts"]


def test_true_gap_is_not_erased_by_primary_or_parallel_segments():
    review, _ = inspect(drawing(real_gap=0.0004)).values()
    assert review.zone_proposal
    cut = review.zone_proposal["cuts"][0]
    assert cut["gap_m"] == pytest.approx(0.0004)
    assert cut["raw_m"] == pytest.approx(7.9996)
    assert len(cut["gaps"]) == 1


def test_historical_axis_and_offsets_are_not_reinterpreted():
    review, _ = inspect(drawing(annexes=False)).values()
    old = deepcopy(review.zone_proposal)
    old.pop("axis")
    old.pop("offset_direction")
    old["labels"].reverse()
    old["cuts"].reverse()
    original = zone_decisions.adopt(old, decision(old))
    request = _edit({"height_zones": original, "entity_id": "fixture"})
    request["offsets_m"][old["cuts"][0]["boundary_id"]] = 0.5
    revised = zone_decisions.revise(original, request)
    # A pre-GC04 horizontal line used its right-hand normal (-Y).
    assert revised["boundaries"][0]["points"][0][1] == pytest.approx(21.5)


def test_change_of_direct_context_invalidates_decision_but_does_not_move_the_axis():
    doc = drawing()
    old = next(iter(inspect(doc).values())).zone_proposal
    doc.modelspace().add_line((3, 22.08), (6, 22.08))
    approved = {**decision(old), "confirm_projection": True}
    review = next(iter(inspect(doc, [approved]).values()))
    assert "BUILDING_ZONE_STALE" in review.warnings and not review.height_zones
    assert review.zone_proposal["basis_hash"] != old["basis_hash"]
    assert [c["points"] for c in old["cuts"]] == [
        c["points"] for c in review.zone_proposal["cuts"]
    ]


def test_api_reopen_held_confirm_bays_offset_undo_and_frozen_revisions(client):
    p = new_project(client)
    sid = upload(client, p, "rotated.dxf", "image/vnd.dxf", "dxf", bytes_of(drawing()))[
        "source_version_id"
    ]

    def entities(receipt):
        return {
            e["label"]: e
            for e in client.get(p + "/scenes/" + receipt["scene_revision_id"]).json()[
                "entities"
            ]
        }

    original, candidates = _ingest(client, p, sid, "survey")
    pin_mapping(client, p, sid, "survey")
    base = apply(client, p, batch(client, p, original, [candidates["652"]]))
    proposal = candidates["651"]["feature"]["attributes"]["building_review"][
        "zone_proposal"
    ]
    job, held = _ingest(client, p, sid, "hold", [decision(proposal, "held")])
    pin_mapping(client, p, sid, "hold")
    assert held["651"]["entity"] is None
    assert "BUILDING_ZONE_HELD" in held["651"]["warnings"]
    assert batch(client, p, job, [held["651"]]).status_code == 422
    _, unchecked = _ingest(client, p, sid, "missing", [decision(proposal)])
    assert "BUILDING_PROJECTION_CONFIRMATION_REQUIRED" in unchecked["651"]["warnings"]
    assert unchecked["651"]["entity"] is None and unchecked["652"]["entity"]
    approved = {**decision(proposal), "confirm_projection": True}
    ready, next_batch = _ingest(client, p, sid, "adopt", [approved])
    pin_mapping(client, p, sid, "adopt")
    assert entities(branch_info(client, p)[0]) == entities(base)
    accepted = apply(client, p, batch(client, p, ready, next_batch.values()))
    initial = entities(accepted)
    assert initial["652동"] == entities(base)["652동"]
    building = initial["651동"]
    model = building["height_zones"]
    assert model["confirm_projection"] and len(model["projection_parts"]) == 3
    assert {r["evidence_id"] for r in model["proposal"]["projection_lines"]} <= set(
        building["evidence_ids"]
    )
    first, second = model["boundaries"]
    invalid = _edit(building)
    invalid["offsets_m"][first["boundary_id"]] = 11
    assert manual(client, p, [invalid]).json()["code"] == "INVALID_HEIGHT_ZONES"
    assert entities(branch_info(client, p)[0]) == initial
    edit = _edit(building)
    edit["offsets_m"][second["boundary_id"]] = 0.4
    moved = apply(client, p, manual(client, p, [edit]))
    shifted = entities(moved)["651동"]["height_zones"]
    assert shifted["projection_parts"] != model["projection_parts"]
    assert entities(moved)["652동"] == initial["652동"]
    assert entities(undo(client, p, moved)) == initial
    assert entities(apply(client, p, manual(client, p, [edit]))) == entities(moved)
    assert held["651"] in result(client, p, job)[1]
    assert "651동" not in entities(base)
    assert entities(accepted) == initial
