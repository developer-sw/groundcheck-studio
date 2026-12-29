"""Analytic drawing fragments exercise topology and support without site data."""

import math

import ezdxf
import numpy as np
import pytest

from services.backend.app import building_line_geometry as geom
from services.backend.app import building_lines, cad_facades
from services.backend.app.adapters import INSTANCE_READERS, building_strokes
from services.backend.app.cad_height_lines import EvidenceLimit

MATRIX = np.eye(3).reshape(-1).tolist()
LOCAL = np.eye(4).reshape(-1).tolist()


def decode(tmp_path, draw, t=LOCAL):
    doc = ezdxf.new("R2013", units=ezdxf.units.M)
    block = doc.blocks.new("detail")
    draw(block)
    filename = tmp_path / "fragment.dxf"
    doc.saveas(filename)
    key = block.block_record_handle
    result = building_strokes.read(filename, max(INSTANCE_READERS), (key,))
    return [
        geom.placed_path(path, ["placement"], t, MATRIX)
        for path in result[key]["paths"]
    ]


@pytest.mark.parametrize("direction", [-1, 1])
def test_curves_keep_direction_and_disconnected_edges(tmp_path, direction):
    def draw(block):
        block.add_lwpolyline([(2, 3, direction), (4, 3, 0)], format="xyb")
        block.add_lwpolyline([(2, 3), (3, 4), (5, 4), (2, 3 + 1e-10)])
        block.add_lwpolyline([(2, 3), (3, 4), (5, 4)], close=True)
        hatch = block.add_hatch().paths.add_edge_path()
        hatch.add_line((0, 0), (2, 0))
        hatch.add_line((2, 0.1), (0, 0))
        hatch.add_arc((0, 1), 1, 180, 270, ccw=False)

    arc, near, closed, hatch = decode(tmp_path, draw)
    (edge,) = arc["edges"]
    assert edge["curved"] and arc["ends"] == [[2, 3], [4, 3]]
    assert len(edge["points"]) > 8
    assert all((p[1] - 3) * direction <= 0 for p in edge["points"])
    assert max(abs(math.dist(p, [3, 3]) - 1) for p in edge["points"]) < 1e-8
    assert near["closed"] is False and 0 < near["gap_m"] < 1e-9
    assert closed["closed"] is True
    assert len(near["edges"]) == len(closed["edges"]) == 3
    assert near["edges"][-1]["points"][-1] != near["ends"][0]
    assert closed["edges"][-1]["points"] == list(reversed(closed["ends"]))
    assert hatch["closed"] is None and len(hatch["edges"]) == 3
    assert any("연결되지" in w for w in hatch["warnings"])
    assert hatch["edges"][-1]["points"][0] == pytest.approx([0, 0])
    assert hatch["edges"][-1]["points"][-1] == pytest.approx([-1, 1])


def test_hatch_reversal_partial_support_and_unshared_returns(tmp_path):
    def draw(block):
        block.add_lwpolyline([(0, 0), (8, 0), (8, 1), (0, 1)], close=True)
        block.add_lwpolyline([(0, 6), (0, 5), (8, 5), (8, 6), (0, 6 + 1e-11)])
        block.add_lwpolyline([(9, 6), (13, 6), (13, 5), (12, 5)])
        block.add_lwpolyline([(14, 6), (15, 5), (14, 5), (15, 6), (15, 6)])
        hatch = block.add_hatch()
        hatch.paths.add_polyline_path([(0, 1), (8, 1), (8, 5), (0, 5)])
        hatch.paths.add_polyline_path([(9, 1), (13, 1), (13, 5), (12, 5.000001)])

    paths = decode(tmp_path, draw)
    front, back, short, cross, hatch, other = paths
    bands = {
        front["handle"]: {
            "pieces": [{"normal": [0, -1]}],
            "floors": 2,
            "band_id": "display",
        }
    }
    entity = {
        "geometry": {"rings": [[(0, 0), (16, 0), (16, 6), (0, 6), (0, 0)]]},
        "height_zones": {
            "base_m": 1,
            "zones": [
                {
                    "zone_id": str(h),
                    "rings": [[(x, 0), (y, 0), (y, 6), (x, 6)]],
                    "floors": h,
                    "floor_height_m": 3,
                }
                for x, y, h in [(0, 4, 3), (4, 16, 2)]
            ],
        },
    }
    with pytest.raises(EvidenceLimit):
        geom.analyze(entity, paths, bands, pair_budget=1)
    geom.analyze(entity, paths, bands)
    assert back["role"] == "opposite" and front["role"] == "front"
    assert back["adjacent"] == {"path_id": hatch["id"], "length_m": 8}
    shared = back["edges"][1]["match"]
    assert shared["reversed"] and shared["relation"] == "coincident"
    assert shared["edge"] == 2 and shared["path_id"] == hatch["id"]
    assert back["edges"][3]["match"]["relation"] == "different"
    links = [s for s in back["supports"] if s["edge"] == 3]
    assert [s["top_m"] for s in links] == [7, 10]
    assert [s["length_m"] for s in links] == pytest.approx([4, 4])
    assert all(s["normal"] == [0, 1] for s in links)
    assert short["role"] == "interior" and short["supports"]
    assert short["edges"][2]["match"]["relation"] == "near"
    assert short["edges"][2]["match"]["path_id"] == other["id"]
    assert any("교차" in w for w in cross["warnings"])
    assert any("짧" in w for w in cross["warnings"])


def test_nested_array_path_is_required_even_with_shared_handles():
    def ref(handle, definition, x, row=0):
        t = LOCAL.copy()
        t[0], t[5], t[12] = -1, 1.5, x
        return {
            "handle": handle,
            "definition_id": definition,
            "array_index": [row, 2],
            "cad_role": "instance",
            "transform": t,
        }

    roots = [ref("P", "child", 12, 0), ref("P", "child", 36, 1)]
    assets = {
        "model_definition_id": "world",
        "definitions": [
            {"definition_id": "world", "placements": roots},
            {"definition_id": "child", "placements": [ref("C", "leaf", 2)]},
            {"definition_id": "leaf", "placements": []},
        ],
    }
    placements = list(cad_facades.model_inserts(assets))
    match = placements[-1]
    assert match["insert_path"] == ["P@1,2", "C@0,2"]
    assert match["transform"][12] == 34
    band = {
        "floors": 3,
        "insert_handle": "P",
        "definition_id": "leaf",
        "handle": "x",
        "band_id": cad_facades.band_id("a", match, "x"),
    }
    assert building_lines._choose({"entity_id": "a"}, [band], placements) == match
    assert building_lines._choose({"entity_id": "b"}, [band], placements) is None
    assert (
        building_lines._choose({"entity_id": "a"}, [band], placements + [match]) is None
    )


def test_preserve_original_delta_at_a_large_translation(tmp_path):
    delta = 2e-10
    transform = LOCAL.copy()
    transform[0], transform[12], transform[13] = -1.5, 4e7, 1e7
    (line,) = decode(
        tmp_path,
        lambda block: block.add_lwpolyline([(0, 0), (1, 0), (1, 1), (delta, 0)]),
        transform,
    )
    assert line["ends"][0] == line["ends"][1]  # rounded after the placement
    assert line["gap_m"] == pytest.approx(1.5 * delta, abs=1e-17)
    assert line["definition_ends"][-1] == [delta, 0, 0]
    assert not line["closed"] and len(line["edges"]) == 3


def test_equal_hatch_distances_retain_every_source_in_either_order(tmp_path):
    def draw(block):
        block.add_line((0, 0), (6, 0))
        for y in (0.0, 0.0, 0.00000004, 0.002):
            hatch = block.add_hatch().paths.add_edge_path()
            hatch.add_line((6, y), (0, y))
            hatch.add_line((0, y), (6, -3))
            hatch.add_line((6, -3), (6, y))

    stroke, *hatches = decode(tmp_path, draw)
    edge = stroke["edges"][0]
    results = []
    for ordered in (hatches, hatches[::-1]):
        geom._hatch_matches([stroke, *ordered])
        results.append([edge["match"], *edge.get("alternatives", [])])
    assert results[0] == results[1]
    assert [t["deviation_m"] for t in results[0]] == pytest.approx([0, 0, 4e-8])
    assert {t["path_id"] for t in results[0]} == {p["id"] for p in hatches[:3]}
    assert all(t["reversed"] and t["edge"] == 0 for t in results[0])
