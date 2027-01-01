"""Facade evidence, wall clipping and historical scene isolation, all synthetic."""

import pytest
from ezdxf.math import Matrix44

from services.backend.app import cad_facades, facade_review
from services.backend.app.adapters.dxf_instances import facade_index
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


def test_api_facade_evidence_survives_zone_edits_and_undo_without_changing_prior_revisions(
    client,
):
    p = new_project(client)
    sid = upload(client, p, "bays.dxf", "image/vnd.dxf", "dxf", bytes_of(study()))[
        "source_version_id"
    ]
    _, candidates = _ingest(client, p, sid, "mapped")
    proposal = candidates["731"]["feature"]["attributes"]["building_review"][
        "zone_proposal"
    ]
    job, chosen = _ingest(client, p, sid, "adopted", [decision(proposal)])
    pin_mapping(client, p, sid, "adopted")
    receipt = apply(client, p, batch(client, p, job, chosen.values()))
    primary = chosen["731"]["entity"]
    other = chosen["732"]["entity"]

    def path(result):
        return p + "/scenes/" + result["scene_revision_id"] + "/facades"

    def review(result):
        res = client.get(path(result))
        assert res.status_code == 200, res.text
        assert res.headers["cache-control"] == "private, no-store"
        assert res.json()["scene_revision_id"] == result["scene_revision_id"]
        return {r["entity_id"]: r for r in res.json()["buildings"]}

    before = branch_info(client, p)
    scene_url = p + "/scenes/" + receipt["scene_revision_id"]
    scene = client.get(scene_url).json()
    assert (
        client.get(
            path(receipt), headers={"Authorization": "Bearer local-viewer"}
        ).status_code
        == 403
    )
    assert client.get(path(receipt).replace(p, new_project(client))).status_code == 404
    first = review(receipt)
    assert client.get(scene_url).json() == scene and branch_info(client, p) == before
    bands = first[primary["entity_id"]]["bands"]
    assert [b["floors"] for b in bands] == [14, 14, 11, 8]
    assert all(len(b["pieces"]) == 1 and len(b["breaks_m"]) == 2 for b in bands)
    assert bands[0]["breaks_m"] == pytest.approx([3.1, 3.4])
    assert bands[1]["breaks_m"] == pytest.approx([2.6, 2.9])
    assert bands[0]["pieces"][0]["normal"] == pytest.approx([0, -1])
    anchor = client.get(p + "/evidence/" + bands[0]["evidence_id"]).json()
    assert anchor["locator"] == bands[0]["insert_handle"]
    held = first[other["entity_id"]]["bands"]
    assert "pilotis" not in first[primary["entity_id"]]
    (note,) = first[other["entity_id"]]["pilotis"]
    assert note["withheld_floors"] == 3
    assert (
        client.get(p + "/evidence/" + note["evidence_id"]).json()["locator"]
        == note["handle"]
    )
    assert len(held) == 4 and not any(b["pieces"] for b in held)
    assert {b["handle"] for b in held} == {b["handle"] for b in bands}
    assert {b["band_id"] for b in held}.isdisjoint(b["band_id"] for b in bands)
    request = _edit(primary)
    cut = primary["height_zones"]["boundaries"][0]
    request["offsets_m"][cut["boundary_id"]] = 1
    shifted = apply(client, p, manual(client, p, [request]))
    updated = review(shifted)
    after = updated[primary["entity_id"]]["bands"]
    assert updated[other["entity_id"]] == first[other["entity_id"]]
    assert [b["band_id"] for b in after] == [b["band_id"] for b in bands]
    assert [q["floors"] for q in after[2]["pieces"]] == [14, 11]
    assert [q["end_m"] for q in after[2]["pieces"]] == pytest.approx([1, 6])
    assert review(receipt) == first
    assert review(undo(client, p, shifted)) == first

    assume = {
        "type": "set_property",
        "entity_id": other["entity_id"],
        "requirement_ids": [],
        "property": {
            "key": "floor_height_m",
            "unit": "m",
            "state": "assumed",
            "value": 3.1,
            "evidence_ids": [],
        },
    }
    raised = apply(client, p, manual(client, p, [assume]))
    mirrored = review(raised)[other["entity_id"]]
    assert mirrored["pilotis"] == [note]
    assert [b["handle"] for b in mirrored["bands"]] == [
        b["handle"] for b in reversed(bands)
    ]
    for b in mirrored["bands"]:
        (piece,) = b["pieces"]
        assert piece["normal"] == pytest.approx([1, 0])
        assert piece["zone_id"] is None and piece["floors"] == 9
        assert piece["floor_height_m"] == pytest.approx(3.1)
    assert review(undo(client, p, raised)) == first


def _box(x, y, width, depth):
    return [[x, y], [x + width, y], [x + width, y + depth], [x, y + depth], [x, y]]


def _building(outline=None):
    return {
        "entity_id": "synthetic",
        "geometry": {"rings": [outline or _box(0, 0, 20, 6)]},
        "evidence_ids": [],
        "properties": [
            {
                "key": "floor_count",
                "unit": "count",
                "state": "known",
                "value": 9,
                "evidence_ids": [],
            },
            {
                "key": "floor_height_m",
                "unit": "m",
                "state": "assumed",
                "value": 3,
                "evidence_ids": [],
            },
        ],
        "vertical": {"status": "unknown", "z_min_m": None, "z_max_m": None},
    }


def _profile(points, handle="F", placement="R"):
    ref = {
        "key": placement,
        "handle": placement,
        "insert_path": [placement],
        "definition_id": "D",
    }
    return ref, "B", handle, points


def _bands(entity, *paths, mark=(4, 3)):
    return cad_facades.building(
        entity,
        paths,
        [{"point": mark, "handle": "T", "floors": 9}],
        lambda key: "anchor-" + key,
    )["bands"]


@pytest.mark.parametrize("gap", [-0.006, 0, 0.006])
def test_corner_does_not_stretch_source_run_or_blend_perpendicular_return(gap):
    entity = _building(
        [[0, 0], [9.75, 0], [9.75, 0.8], [20, 0.8], [20, 6], [0, 6], [0, 0]]
    )
    (band,) = _bands(
        entity, _profile(_box(0, gap, 10, 1)), _profile(_box(9.75, 0, 0.25, 0.8), "K")
    )
    (piece,) = band["pieces"]
    assert band["source_width_m"] == 10
    assert piece["end_m"] == 9.75
    assert piece["gap_m"] == pytest.approx(gap)
    assert piece["wall"] == [[0, 0], [9.75, 0]]
    assert any("직교" in w and "K" in w for w in band["warnings"])


def test_distinct_wall_edges_and_unmatched_projections_are_not_joined():
    outline = [[0, 0], [7, 0], [7, 0.01], [20, 0.01], [20, 6], [0, 6], [0, 0]]
    entity = _building(outline)
    entity["height_zones"] = {
        "zones": [
            {"zone_id": "Z", "rings": [outline], "floors": 9, "floor_height_m": 3.2}
        ],
        "base_m": 12,
        "proposal": {"projections": [{"rings": [_box(2, 0, 2, 1)]}]},
    }
    (band,) = _bands(entity, _profile(_box(0, 0, 10, 1)))
    assert [(p["start_m"], p["end_m"]) for p in band["pieces"]] == [
        (0, 2),
        (4, 7),
        (7, 10),
    ]
    assert all(p["zone_id"] == "Z" and p["base_m"] == 12 for p in band["pieces"])
    assert any("돌출부" in w for w in band["warnings"])
    assert band["pieces"][-1]["wall"] == [[7, 0.01], [10, 0.01]]


def test_reverse_or_ambiguous_placements_and_unrelated_faces_are_held():
    entity = _building()
    main = _profile(_box(0, 0, 10, 1))
    back = _profile(_box(0, 5, 8, 1), "BACK")
    active, other = _bands(entity, main, back, mark=(-0.1, 2))
    assert active["pieces"] and not other["pieces"]
    assert any("정렬점" in w for w in active["warnings"])
    assert not other["floor_handle"] and not other["floors"]
    for ambiguous in (
        _profile(_box(0, 5, 10, 1), "BACK"),
        _profile(_box(0, 0, 10, 1), placement="DUP"),
    ):
        held = _bands(entity, main, ambiguous)
        assert len(held) == 2 and not any(b["pieces"] for b in held)
    assert not _bands(
        entity, _profile(_box(0, 0.021, 10, 1)), _profile(_box(0, 0, 1, 5))
    )


def test_only_unambiguous_closed_straight_source_profiles_are_indexed(tmp_path):
    doc = study()
    block = doc.blocks.new("Negative controls")
    points = _box(0, 0, 6, 1)
    lw = block.add_lwpolyline(points[:-1], close=True)
    poly = block.add_polyline2d(points[:-1], close=True)
    block.add_lwpolyline(points)
    block.add_lwpolyline(points, close=True, dxfattribs={"const_width": 0.1})
    block.add_lwpolyline(
        [(0, 0, 0.1), (6, 0, 0), (6, 1, 0), (0, 1, 0)], format="xyb", close=True
    )
    block.add_hatch().paths.add_polyline_path(points)
    doc.saveas(tmp_path / "eligibility.dxf")
    record = facade_index(tmp_path / "eligibility.dxf")["blocks"][
        block.block_record_handle
    ]
    assert record == {
        "block_handle": block.block.dxf.handle,
        "closed": [lw.dxf.handle, poly.dxf.handle],
    }


def test_actual_transform_selects_reflected_facade_and_rejects_degenerate_scales():
    # Mirrored across X then rotated a quarter turn, exterior now faces +X.
    from math import pi

    matrix = (
        Matrix44.scale(-0.9, 1.2, 1)
        @ Matrix44.z_rotate(pi / 2)
        @ Matrix44.translate(45, 60, 0)
    )
    placements = [
        {
            "handle": f"R{i}",
            "cad_role": "instance",
            "transform": list(transform),
            "definition_id": "D",
        }
        for i, transform in enumerate(
            (
                matrix,
                Matrix44.scale(0, 1, 1),
                Matrix44.scale(0.0001, 1, 1),
                Matrix44.x_rotate(0.1),
            )
        )
    ]
    asset = {
        "model_definition_id": "model",
        "definitions": [
            {"definition_id": "model", "placements": placements},
            {
                "definition_id": "D",
                "placements": [],
                "paths": [
                    {"handle": "F", "points": [[*p, 0] for p in _box(0, 0, 10, 1)]}
                ],
            },
        ],
    }
    flags = {"D": {"block_handle": "B", "closed": ["F"]}}
    (profile,) = cad_facades.placements(asset, flags, [1, 0, 0, 0, 1, 0, 0, 0, 1])
    outline = [list(matrix.transform((*p, 0)))[:2] for p in _box(0, 0, 20, 6)]
    (band,) = _bands(_building(outline), profile, mark=(44, 55))
    assert band["axis"] == "Y" and band["insert_handle"] == "R0"
    (piece,) = band["pieces"]
    assert piece["normal"] == pytest.approx([1, 0])
    assert piece["wall"][0] == pytest.approx([45, 51])
    assert piece["wall"][1] == pytest.approx([45, 60])


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("피 로 티", 1),
        ("２ 개 층 필로티", 2),
        ("P I L O T I S 3 floors", 3),
        ("PILOTIS 2F", 2),
        ("5층 복도", None),
    ],
)
def test_pilotis_hint_is_only_a_conservative_illustration_bound(quote, expected):
    assert facade_review.withheld_floors(quote) == expected
