"""Check the saved, permission-scoped view, independently of the desktop UI."""

import pytest

from services.backend.tests.test_building_lines import publish
from services.backend.tests.test_cad_height_lines import _edit
from services.backend.tests.test_import_flow import apply
from services.backend.tests.test_reimport import manual, undo


def test_detail_is_optional_versioned_and_scoped_to_each_support(client):
    project, receipt, entity, other = publish(client)

    def read(at):
        url = project + "/scenes/" + at["scene_revision_id"] + "/building-lines"
        first = client.get(url).json()
        full = url + "?wall_review=true"
        assert (
            client.get(
                full, headers={"Authorization": "Bearer local-viewer"}
            ).status_code
            == 403
        )
        response = client.get(full)
        assert response.status_code == 200, response.text[:300]
        rows = response.json()["buildings"]
        assert all("wall_review" in row for row in rows if row.get("source"))
        assert [
            {k: v for k, v in row.items() if k != "wall_review"} for row in rows
        ] == first["buildings"]
        assert client.get(full).json() == response.json()
        assert client.get(url).json() == first
        return {z["entity_id"]: z["wall_review"] for z in rows}

    saved = read(receipt)
    original = saved[entity["entity_id"]]
    assert not saved[other["entity_id"]]["stacks"]
    assert original["outline"]["closed"] and original["seams"]
    stacks = original["stacks"]
    assert len(stacks) == 4
    assert all(x["supports"] for x in stacks)
    floors = {item["id"] for stack in stacks for item in stack["levels"]}
    assert len(floors) == sum(len(x["levels"]) for x in stacks)

    edit = _edit(entity)
    edit["offsets_m"][entity["height_zones"]["boundaries"][0]["boundary_id"]] = 1
    after = apply(client, project, manual(client, project, [edit]))
    changed = read(after)
    assert changed[other["entity_id"]] == saved[other["entity_id"]]
    updated = changed[entity["entity_id"]]
    assert updated["seams"] != original["seams"]
    assert len(updated["stacks"]) > len(stacks)
    assert not floors.intersection(
        item["id"] for stack in updated["stacks"] for item in stack["levels"]
    )
    assert read(receipt) == saved
    again = read(undo(client, project, after))[entity["entity_id"]]
    assert again["seams"] == original["seams"]
    assert again["outline"] == original["outline"]


def test_short_gaps_near_lines_and_reversed_segments_keep_their_own_intervals():
    from services.backend.app.wall_review import partition

    def stroke(i, a, b, d, curved=False):
        return {
            "id": i,
            "edges": [{"index": 0, "curved": curved, "points": [[a, d], [b, d]]}],
        }

    lines = [
        stroke("reverse", 4, 0.003, 0),
        stroke("short", 3, 0.003, 0),
        stroke("close", 5, 7, 0.015),
        stroke("outside", 5, 6, 0.023),
        stroke("chord", 4, 8, 0, True),
    ]
    links, spans = partition([[0, 0], [8, 0]], lines)
    assert [z["state"] for z in spans] == ["gap", "direct", "gap", "near", "gap"]
    assert [z["end_m"] - z["start_m"] for z in spans] == pytest.approx(
        [0.003, 3.997, 1, 2, 1]
    )
    assert {v["path_id"] for v in links} == {"reverse", "short", "close"}
    assert (
        partition([[0, 0], [8, 0]], [stroke("direct", 0, 8, 0.0001)])[1][0]["state"]
        == "direct"
    )
    assert (
        partition([[0, 0], [8, 0]], [stroke("indirect", 0, 8, 0.00011)])[1][0]["state"]
        == "near"
    )


def test_signed_ocs_keeps_original_indices_and_last_open_edge():
    import ezdxf

    from services.backend.app.adapters.building_strokes import _outline

    model = ezdxf.new().modelspace()
    raw = [(2, 9, 0), (2, 9, 0), (2, 2, -0.6), (6, 2, 0.2)]
    poly = model.add_lwpolyline(raw, format="xyb", dxfattribs={"extrusion": (0, 0, -1)})
    result = _outline(poly)
    assert not result["closed"]
    assert result["points"] == [[-2, 9], [-2, 9], [-2, 2], [-6, 2]]
    assert result["curved_edges"] == [2]
    poly.close()
    assert _outline(poly)["curved_edges"] == [2, 3]
    legacy = model.add_polyline2d([(a, b) for a, b, _ in raw])
    assert _outline(legacy)["points"] == [[a, b] for a, b, _ in raw]
    legacy.dxf.flags |= 2  # curve-fit vertices are not raw straight links
    assert _outline(legacy) is None


def test_corner_returns_to_raw_control_pair_without_healing_or_extending():
    from services.backend.app.wall_review import _corners

    outline = {
        "points": [[0, 0], [0, 0], [0, 2], [3, 2]],
        "curved_edges": [],
        "closed": False,
    }
    side = {
        "role": "interior",
        "id": "side",
        "edges": [{"points": [[-0.001, 2], [0, 0]]}],
        "supports": [
            {
                "edge": 0,
                "wall": [[0, 2], [0, 0]],
                "normal": [-1, 0],
                "offsets_m": [-0.001, 0],
            }
        ],
    }
    front = {
        "role": "front",
        "id": "front",
        "edges": [{"points": [[3, 2], [-0.19, 2]]}],
        "supports": [
            {"edge": 0, "wall": [[3, 2], [0, 2]], "normal": [0, 1], "offsets_m": [0, 0]}
        ],
    }
    (corner,) = _corners(outline, [side, front])
    assert corner["indices"] == [2, 1]
    assert corner["delta_m"] == [[-0.001, 0], [0, 0]]
    (tip,) = corner["fronts"]
    assert tip["delta_m"] == [-0.19, 0] and tip["at"] == 0
    assert front["supports"][0]["wall"][1] == [0, 2]
    # An arc's supporting chord is not evidence of this return.
    assert not list(_corners({**outline, "curved_edges": [1]}, [side, front]))
    # More than one original candidate means we cannot claim a unique pair.
    assert not list(
        _corners(
            {**outline, "points": [*outline["points"], [0, 2], [0, 0]]}, [side, front]
        )
    )


def test_stack_marks_withheld_and_unplaceable_storeys_without_borrowing_a_label():
    from services.backend.app.wall_review import _stack

    row = {"entity_id": "one", "version_id": "v1"}
    path = {"id": "path", "supports": []}
    band = {
        "band_id": "strip",
        "axis": "X",
        "points": [[0, 0], [4, 0]],
        "floor_handle": "q",
    }
    piece = {
        "piece_id": "p",
        "wall": [[0, 0], [3, 0]],
        "start_m": 0,
        "end_m": 3,
        "zone_id": "z",
        "normal": [0, -1],
        "base_m": 2.0,
        "floor_height_m": 3.2,
        "floors": 3,
    }
    label = {"handle": "q", "point": [4.1, 0], "floors": 4}
    actual = _stack(row, path, band, piece, 1, {"q": [label]})
    assert actual["label_floors"] == 4 and actual["label_fraction"] > 1
    assert [v["display"] for v in actual["levels"]] == [
        "withheld",
        "assumed",
        "assumed",
    ]
    assert [v["bottom_m"] for v in actual["levels"]] == pytest.approx([2, 5.2, 8.4])
    assert actual["levels"][-1]["top_m"] == pytest.approx(11.6)
    assert actual["hand"] == 1
    mirror = {**piece, "wall": list(reversed(piece["wall"])), "end_m": 0.15}
    other = _stack(
        {**row, "entity_id": "two"}, path, band, mirror, 1, {"q": [label, label]}
    )
    assert not ("label_handle" in other or "label_fraction" in other)
    assert other["hand"] == -1
    assert [v["display"] for v in other["levels"]] == ["withheld", "held", "held"]
    assert not {v["id"] for v in actual["levels"]}.intersection(
        v["id"] for v in other["levels"]
    )


def test_wall_budgets_accumulate_across_placements_before_generation():
    from services.backend.app.cad_height_lines import EvidenceLimit
    from services.backend.app.wall_review import Budget

    checks = Budget(pairs=40, storeys=2)
    row = {
        "paths": [{"role": "front", "band_id": "x", "supports": [{}], "edges": [{}]}]
    }
    bands = {"x": {"pieces": [{"floors": 2}]}}
    checks.reserve(row["paths"], {}, {}, bands)
    assert checks.storeys == 0
    with pytest.raises(EvidenceLimit):
        checks.reserve(row["paths"], {}, {}, bands)
    load = Budget(pairs=10)
    with pytest.raises(EvidenceLimit):
        load.reserve(row["paths"], {"boundaries": [{}]}, {"points": [[]] * 10}, bands)
