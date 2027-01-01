"""Offline, synthetic multi-building exports with a common project frame."""

import json
import math
import struct
from itertools import combinations

import numpy as np
import pytest
from shapely import Polygon, union_all
from shapely.affinity import rotate, translate

from services.backend.app.export_geometry import glb
from services.backend.tests.glb_reader import vertices

EPS_M = 1e-4


def campus():
    footprint = Polygon([(0, 0), (9, 0), (9, 4), (3, 4), (3, 7), (0, 7)])
    placements = [
        ("maple", 3.75, 9, 30, 7, 2.5),
        ("ash", -41, 63, -42, 11, -3.25),
        ("oak", 80, 48, 115, 7, 0),
        ("pine", 26, -90, 81, 9, 4),
    ]
    for name, x, y, angle, floors, base in placements:
        outline = translate(rotate(footprint, angle), 900000 + x, 2200000 + y)
        ring = list(outline.exterior.coords)
        ring.insert(2, ring[1])  # harmless repeated CAD vertex
        evidence = [f"{name}-outline", f"{name}-storeys"]
        yield {
            "entity_id": name,
            "kind": "building",
            "label": "Synthetic tower",  # labels must not be used as keys
            "layer_id": "campus",
            "geometry": {"type": "polygon", "rings": [ring]},
            "vertical": {"status": "unknown", "z_min_m": None, "z_max_m": None},
            "evidence_ids": evidence,
            "properties": [
                {
                    "key": key,
                    "value": value,
                    "unit": unit,
                    "state": state,
                    "evidence_ids": refs,
                }
                for key, value, unit, state, refs in [
                    ("floor_count", floors, "count", "known", evidence[1:]),
                    ("floor_height_m", 3.25, "m", "assumed", []),
                    ("base_elevation_m", base, "m", "assumed", []),
                ]
            ],
        }


def exported(items):
    revision = f"campus-{len(items)}"
    blob = glb(
        {
            "view": {},
            "docs": {"scene": {"entities": items}},
            "context": {
                "scene_revision_id": revision,
                "review_context_id": "campus-review",
            },
        }
    )
    length = struct.unpack_from("<I", blob, 12)[0]
    doc = json.loads(blob[20 : 20 + length])
    scene = doc["scenes"][doc["scene"]]
    assert scene["extras"]["scene_revision_id"] == revision
    ids = [doc["nodes"][i]["extras"]["entity_id"] for i in scene["nodes"]]
    assert sorted(ids) == sorted(e["entity_id"] for e in items)
    return blob


def roof(blob, item):
    xyz, metadata = vertices(blob, item["entity_id"])
    values = {p["key"]: p["value"] for p in item["properties"]}
    base = values["base_elevation_m"]
    top = base + values["floor_count"] * 3.25
    assert metadata["evidence_ids"] == item["evidence_ids"]
    assert metadata["building_height"]["height_state"] == "assumed"
    assert np.unique(xyz[:, 2]).tolist() == pytest.approx([base, top], abs=EPS_M)
    triangles = xyz.reshape(-1, 3, 3)
    roof_faces = triangles[(triangles[:, :, 2] == top).all(axis=1)]
    return union_all([Polygon(t[:, :2]) for t in roof_faces])


def vector(a, b):
    dx = b.centroid.x - a.centroid.x
    dy = b.centroid.y - a.centroid.y
    return dx, dy, math.hypot(dx, dy), math.degrees(math.atan2(dy, dx))


@pytest.mark.parametrize("count", [3, 4])
def test_common_origin_restores_project_positions_and_all_pair_vectors(count):
    items = list(campus())[:count]
    blob = exported(items)
    expected = [Polygon(e["geometry"]["rings"][0]) for e in items]
    actual = [roof(blob, e) for e in items]
    for original, restored in zip(expected, actual, strict=True):
        assert original.boundary.hausdorff_distance(restored.boundary) < EPS_M
        assert restored.area == pytest.approx(
            original.area, abs=EPS_M * original.length
        )
        assert restored.length == pytest.approx(original.length, abs=EPS_M)
    for i, j in combinations(range(count), 2):
        dx, dy, distance, angle = vector(expected[i], expected[j])
        x, y, length, bearing = vector(actual[i], actual[j])
        assert [x, y, length] == pytest.approx([dx, dy, distance], abs=EPS_M)
        assert abs((angle - bearing + 180) % 360 - 180) < 1e-4


def test_new_extent_and_changed_order_do_not_move_existing_buildings():
    items = list(campus())
    before, after = exported(items[:3]), exported(items[::-1])
    for item in items[:3]:
        old, _ = vertices(before, item["entity_id"])
        current, _ = vertices(after, item["entity_id"])
        np.testing.assert_allclose(old, current, atol=EPS_M, rtol=0)
