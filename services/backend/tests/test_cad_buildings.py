"""Original test drawings. No real CAD assets or external services are needed."""

from io import StringIO

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment

from services.backend.app import cad_buildings, cad_review
from services.backend.app.adapters.dxf import parse
from services.backend.app.store import Problem
from services.backend.tests.test_import_flow import (
    activate,
    apply,
    branch_info,
    draft,
    new_project,
    result,
    upload,
)
from services.backend.tests.test_projects import write

ENTRY = {
    "source_path": "shell",
    "target_field": "building",
    "source_unit": None,
    "target_unit": None,
}


def drawing():
    doc = ezdxf.new("R2013", units=ezdxf.units.MM)
    doc.layers.new("shell")
    return doc


def add_outline(doc, x=0, closed=True):
    return doc.modelspace().add_lwpolyline(
        [(x, 0), (x + 9000, 0), (x + 9000, 7000), (x, 7000)],
        close=closed,
        dxfattribs={"layer": "shell"},
    )


def bytes_of(doc):
    buffer = StringIO()
    doc.write(buffer)
    return buffer.getvalue().encode()


def reviews(doc, entries=(ENTRY,)):
    items = parse(bytes_of(doc), version=3)["items"]
    cad_review.validate_profile({"entries": entries})
    rules = cad_review.index_rules({"entries": entries})
    keys = [i["key"] for i in items if cad_review.classify(i, rules)[0] == "building"]
    return cad_buildings.review(items, keys, {}, str, entries=entries)


def test_text_layers_scope_independent_roles_without_hiding_unreviewed_conflicts():
    doc = drawing()
    key = add_outline(doc).dxf.handle
    model = doc.modelspace()
    for layer in ("names", "storeys", "details"):
        doc.layers.new(layer)
    marker = model.add_mtext(
        r"627동\P12층", dxfattribs={"layer": "names", "insert": (2000, 2000)}
    )
    storey = model.add_text("19F", dxfattribs={"layer": "storeys"}).set_placement(
        (4000, 4000)
    )
    model.add_text("32", dxfattribs={"layer": "storeys"}).set_placement((4000, 3000))
    model.add_text("427", dxfattribs={"layer": "details"}).set_placement((5000, 3000))
    numbers = {**ENTRY, "source_path": "names", "target_field": "building_number"}
    floors = {**ENTRY, "source_path": "storeys", "target_field": "building_floor"}
    assert reviews(doc)[key].warnings == {
        "BUILDING_NUMBER_CONFLICT",
        "BUILDING_FLOOR_CONFLICT",
    }
    assert reviews(doc, [ENTRY, numbers])[key].warnings == {"BUILDING_FLOOR_CONFLICT"}
    assert reviews(doc, [ENTRY, floors])[key].warnings == {"BUILDING_NUMBER_CONFLICT"}
    reviewed = reviews(doc, [ENTRY, numbers, floors])[key]
    assert not reviewed.warnings
    assert reviewed.details() == {
        "numbers": ["627"],
        "floors": [19],
        "number_evidence_ids": [marker.dxf.handle],
        "floor_evidence_ids": [storey.dxf.handle],
    }
    # A stale selection cannot silently fall back to the other numeric annotations.
    stale = {**numbers, "source_path": "not-present"}
    assert reviews(doc, [ENTRY, stale, floors])[key].warnings == {
        "BUILDING_NUMBER_MISSING"
    }


@pytest.mark.parametrize("role", ["building_floor", "building_number"])
def test_building_text_rules_bind_complete_layers_only(role):
    rule = {**ENTRY, "target_field": role, "cad_selector": {"entity_type": "TEXT"}}
    with pytest.raises(Problem, match="whole text layer"):
        cad_review.validate_profile({"entries": [rule]})


def test_only_reviewed_faces_and_unique_text_values_with_all_occurrences():
    doc = drawing()
    model = doc.modelspace()
    outline = add_outline(doc, 15000)
    model.add_circle((20000, 2000), 15000)  # A different layer may cover the site.
    number = model.add_text("846동").set_placement((16000, 2500))
    floor = model.add_text("17f").set_placement(
        (17000, 4000), align=TextEntityAlignment.RIGHT
    )
    repeat = model.add_mtext("17층", dxfattribs={"insert": (19000, 1500)})
    doc.layout().add_text("6F").set_placement((16200, 3500))
    model.add_text("44F").set_placement((0, 1000))
    assert reviews(doc, entries=()) == {}
    assert (
        reviews(doc, entries=({**ENTRY, "cad_selector": {"entity_type": "LINE"}},))
        == {}
    )
    review = reviews(doc)[outline.dxf.handle]
    assert not review.warnings
    assert review.details() == {
        "numbers": ["846"],
        "floors": [17],
        "number_evidence_ids": [number.dxf.handle],
        "floor_evidence_ids": [floor.dxf.handle, repeat.dxf.handle],
    }


@pytest.mark.parametrize(
    ("labels", "closed", "warning"),
    [
        (["842", "19F"], False, "BUILDING_OPEN_OUTLINE"),
        (["221", "19F", "21층"], True, "BUILDING_FLOOR_CONFLICT"),
        (["221", "300동", "19F"], True, "BUILDING_NUMBER_CONFLICT"),
        (["19F"], True, "BUILDING_NUMBER_MISSING"),
        (["111", "3.0 m"], True, "BUILDING_FLOOR_MISSING"),
        (["221", "19F", "12~18F"], True, "BUILDING_AMBIGUOUS_TEXT"),
        (["111", "0층"], True, "BUILDING_AMBIGUOUS_TEXT"),
    ],
)
def test_unresolved_outlines(labels, closed, warning):
    doc = drawing()
    key = add_outline(doc, closed=closed).dxf.handle
    for i, text in enumerate(labels):
        doc.modelspace().add_text(text).set_placement((1000, (i + 1) * 1000))
    assert warning in reviews(doc)[key].warnings


def test_touching_text_and_cross_boundary_fit_baseline_stay_pending():
    doc = drawing()
    key = add_outline(doc).dxf.handle
    model = doc.modelspace()
    model.add_text("692").set_placement((0, 1800))
    model.add_text("22F").set_placement((1200, 3200))
    assert "BUILDING_AMBIGUOUS_TEXT" in reviews(doc)[key].warnings
    model.add_text("16F").set_placement(
        (1400, 1800), (10000, 1800), align=TextEntityAlignment.FIT
    )
    assert reviews(doc)[key].floors == {16, 22}


def test_hole_is_not_part_of_the_building_and_invalid_faces_cannot_be_selected():
    doc = drawing()
    key = add_outline(doc).dxf.handle
    model = doc.modelspace()
    model.add_text("451").set_placement((1000, 2000))
    model.add_text("13F").set_placement((1000, 3500))
    model.add_text("23F").set_placement((4000, 2500))
    items = parse(bytes_of(doc), version=3)["items"]
    outline = next(i for i in items if i["key"] == key)
    outline["geometry"]["rings"].append(
        [[3000, 1000], [3000, 3000], [6000, 3000], [6000, 1000], [3000, 1000]]
    )
    review = cad_buildings.review(items, [key], {}, str)[key]
    assert not review.warnings and review.floors == {13}
    invalid = cad_buildings.review(items, [key], {key: "PostGIS invalid"}, str)
    assert "BUILDING_INVALID_OUTLINE" in invalid[key].warnings


@pytest.mark.parametrize(
    ("offset", "warning"),
    [(10000, "BUILDING_DUPLICATE_NUMBER"), (7200, "BUILDING_AMBIGUOUS_OUTLINE")],
)
def test_multiple_outlines_cannot_duplicate_a_building(offset, warning):
    doc = drawing()
    for x in (0, offset):
        add_outline(doc, x)
        doc.modelspace().add_mtext(
            r"991동\P27F", dxfattribs={"insert": (x + 4000, 1300)}
        )
    assert all(warning in r.warnings for r in reviews(doc).values())


def test_comparison_limit_never_interprets_a_partial_result_as_valid(monkeypatch):
    doc = drawing()
    add_outline(doc)
    model = doc.modelspace()
    model.add_text("316").set_placement((1000, 1000))
    model.add_text("7F").set_placement((2000, 1000))
    model.add_text("17F").set_placement((3000, 1000))
    monkeypatch.setattr(cad_buildings, "MAX_PAIRS", 3)
    assert next(iter(reviews(doc).values())).warnings == {"BUILDING_REVIEW_LIMIT"}


def test_api_persists_floor_evidence_excludes_pending_and_never_infers_height(client):
    doc = drawing()
    add_outline(doc)
    add_outline(doc, 12000)
    model = doc.modelspace()
    doc.layers.new("labels")
    doc.layers.new("levels")
    model.add_text("72").set_placement((5000, 3000))
    model.add_text("8F").set_placement((1000, 3000))
    for x, number, repeat in [(0, "473", "15층"), (12000, "474", "16F")]:
        model.add_text(number, dxfattribs={"layer": "labels"}).set_placement(
            (x + 1000, 1000)
        )
        model.add_text("15F", dxfattribs={"layer": "levels"}).set_placement(
            (x + 2000, 1000)
        )
        model.add_text(repeat, dxfattribs={"layer": "levels"}).set_placement(
            (x + 3000, 1000)
        )
    p = new_project(client)
    source = upload(client, p, "housing.dxf", "image/vnd.dxf", "dxf", bytes_of(doc))
    sid = source["source_version_id"]
    mapping = {
        "mapping_profile_id": "buildings",
        "version": "1",
        "source_kind": "dxf",
        "source_version_id": sid,
        "entries": [
            ENTRY,
            {**ENTRY, "source_path": "labels", "target_field": "building_number"},
            {**ENTRY, "source_path": "levels", "target_field": "building_floor"},
        ],
    }
    assert write(client, "POST", p + "/mapping-profiles", mapping).status_code == 201
    req = {
        "source_version_id": sid,
        "mapping_profile_id": "buildings",
        "calibration_version_id": None,
        "cad_mode": "instances",
    }
    jid = write(client, "POST", p + "/imports", req).json()["job_id"]
    report, candidates = result(client, p, jid)
    assert report["candidate_entity_count"] == 1 and report["source_unit"] == "mm"
    (candidate,) = [c for c in candidates if c["entity"]]
    (pending,) = [c for c in candidates if "BUILDING_FLOOR_CONFLICT" in c["warnings"]]
    review = pending["feature"]["attributes"]["building_review"]
    assert pending["entity"] is None and review["floors"] == [15, 16]
    ctx = activate(client, p, sid, mid="buildings")
    assert draft(client, p, jid, pending, ctx).status_code == 422
    apply(client, p, draft(client, p, jid, candidate, ctx))
    revision = branch_info(client, p)[0]["scene_revision_id"]
    (entity,) = client.get(p + "/scenes/" + revision).json()["entities"]
    assert entity["label"] == "473동" and entity["kind"] == "building"
    assert entity["geometry"]["rings"][0][2] == [9, 7]
    assert entity["vertical"]["status"] == "unknown"
    evidence = [
        client.get(p + "/evidence/" + eid).json() for eid in entity["evidence_ids"]
    ]
    assert all(anchor["source_version_id"] == sid for anchor in evidence)
    assert [anchor["quote"] for anchor in evidence] == [None, "473", "15F", "15층"]
    assert entity["properties"] == [
        {
            "key": "floor_count",
            "unit": "count",
            "value": 15,
            "state": "known",
            "evidence_ids": entity["evidence_ids"][2:],
        }
    ]
