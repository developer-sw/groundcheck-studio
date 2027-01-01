"""Synthetic height edits and rotated outlines with repeated CAD vertices."""

from copy import deepcopy

import numpy as np
import pytest
from shapely import Polygon, union_all

from services.backend.app.export_geometry import glb
from services.backend.app.height_zones import build_mesh, partition
from services.backend.app.store import Problem
from services.backend.tests.glb_reader import vertices
from services.backend.tests.test_building_glb import block, snapshot
from services.backend.tests.test_stepped_mesh import assert_solid, stepped


def test_different_storey_assumptions_can_produce_a_continuous_roof():
    e = stepped(floors=(3, 4, 4))
    for zone in e["height_zones"]["zones"]:
        # Both decimal products are 9.6 m. Binary floating point products differ.
        zone["floor_height_m"] = 3.2 if zone["floors"] == 3 else 2.4
    points, meta = vertices(glb(snapshot(e)))
    assert not any(f["kind"] == "step" for f in meta["face_ranges"])
    assert len(meta["height_zones"]["zones"]) == 3
    assert np.ptp(points[:, 2]) == pytest.approx(9.6, abs=1e-5)
    assert_solid(points, 136 * 9.6)


def test_sub_tolerance_gap_cannot_replace_shared_cut_with_two_external_walls():
    rings = [[[0, 0], [1, 0], [1, 1], [-1, 1], [-1, 0], [0, 0]]]
    cut = [[0, 0], [0, 1]]
    parts = partition(rings, [cut])
    right = next(part for part in parts if Polygon(part[0]).centroid.x > 0)
    # A disconnected partition can satisfy all numeric area/distance bounds.
    for p in right[0]:
        if p[0] == 0:
            p[0] = 1e-9
    e = block(rings=rings)
    e["height_zones"] = {
        "base_m": 0,
        "boundaries": [{"boundary_id": "middle", "points": cut}],
        "zones": [
            {"zone_id": str(i), "rings": part, "floors": 2 + i, "floor_height_m": 3.2}
            for i, part in enumerate(parts)
        ],
    }
    with pytest.raises(Problem) as exc:
        build_mesh(e)
    assert exc.value.code == "INVALID_HEIGHT_ZONES"


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("end_gap", [0.0, 2**-33], ids=["repeated", "almost-repeated"])
def test_two_projections_and_repeated_terminal_vertex_survive_horizontal_cut_edit(
    reverse,
    end_gap,
):
    # A compact synthetic plan with unequal projections and a narrow return.
    ring = [
        [0, 0],
        [5, 0],
        [5, 1],
        [7, 1],
        [7, 3],
        [5, 3],
        [5, 5],
        [8, 5],
        [8, 7],
        [5.001, 7],
        [5, 7.3],
        [5, 9],
        [0, 9],
        [0, end_gap],
        [0, 0],
    ]
    e = block(rings=[ring])
    original = deepcopy(ring)
    results = []
    for lower in (2, 2.5):
        cuts = [[[0, lower], [7, lower]], [[0, 6], [8, 6]]]
        if reverse:
            cuts = [cut[::-1] for cut in cuts]
        parts = sorted(partition([ring], cuts), key=lambda p: Polygon(p[0]).centroid.y)
        polygons = [Polygon(p[0]) for p in parts]
        assert union_all(polygons).equals(Polygon(ring))
        e["height_zones"] = {
            "state": "assumed",
            "base_m": 1.125,
            "floor_height_m": 3.25,
            "boundaries": [
                {"boundary_id": str(i), "points": line} for i, line in enumerate(cuts)
            ],
            "zones": [
                {
                    "zone_id": str(i),
                    "rings": part,
                    "floors": 8 - i,
                    "floor_height_m": 3.25,
                }
                for i, part in enumerate(parts)
            ],
        }
        mesh = build_mesh(e)
        e["height_zones"]["mesh"] = mesh
        points, meta = vertices(glb(snapshot(e)))
        expected = np.vstack([face["vertices"] for face in mesh["faces"]])
        assert np.max(np.linalg.norm(points - expected, axis=1)) <= 1e-4
        # Preserve a real short closing edge, even if a tolerance-based vertex
        # weld would mistake its endpoints for the same CAD point.
        side = np.unique(points[points[:, 0] == 0, 1])
        assert side[0] == 0
        assert side[1] == (end_gap or lower)
        volume = sum(poly.area * (8 - i) * 3.25 for i, poly in enumerate(polygons))
        assert_solid(points, volume)
        assert len([f for f in meta["face_ranges"] if f["kind"] == "step"]) == 2
        assert e["geometry"]["rings"][0] == original
        results.append([p.area for p in polygons])
    assert np.subtract(results[1], results[0]) == pytest.approx([3.5, -3.5, 0])
