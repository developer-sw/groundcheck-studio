"""Synthetic height-zone solids, including their actual glTF triangle stream."""

from collections import Counter
from copy import deepcopy

import numpy as np
import pytest
from shapely import LineString, Point, Polygon, get_coordinates, union_all
from shapely.affinity import rotate, translate

from services.backend.app import physical_sun
from services.backend.app.export_geometry import glb
from services.backend.app.height_zones import build_mesh, partition
from services.backend.app.store import Problem
from services.backend.tests.glb_reader import vertices
from services.backend.tests.test_building_glb import block, snapshot

RING = [[0, 0], [16, 0], [16, 7], [13, 7], [13, 9], [0, 9], [0, 0]]
COURT = [[1, 1], [1, 3], [2, 3], [2, 1], [1, 1]]


def stepped(*, angle=0, left=4, floors=(7, 11, 5), mid_storey=3.25):
    def site(shape):
        return translate(rotate(shape, angle, origin=(0, 0)), 520003.75, 2111000.875)

    shape = site(Polygon(RING, [COURT]))
    rings = [get_coordinates(r).tolist() for r in (shape.exterior, *shape.interiors)]
    lines = [
        get_coordinates(
            site(LineString([(x, -1), (x, 10)])).intersection(shape)
        ).tolist()
        for x in (left, 9)
    ]
    parts = partition(rings, lines)
    parts.sort(key=lambda r: rotate(Polygon(r[0]), -angle, origin=(0, 0)).centroid.x)
    e = block(rings=rings)
    e["height_zones"] = {
        "state": "assumed",
        "base_m": -1.5,
        "floor_height_m": 3.25,
        "boundaries": [
            {
                "boundary_id": f"cut-{i}",
                "points": line,
                "zone_ids": [f"part-{i}", f"part-{i + 1}"],
            }
            for i, line in enumerate(lines)
        ],
        "zones": [
            {
                "zone_id": f"part-{i}",
                "rings": part,
                "floors": floors[i],
                "floor_height_m": mid_storey if i == 1 else 3.25,
                "evidence_ids": [f"label-{i}"],
            }
            for i, part in enumerate(parts)
        ],
    }
    return e


def assert_solid(points, volume):
    triangles = (points - points.min(axis=0)).reshape(-1, 3, 3)
    edges = Counter(
        (tuple(t[i]), tuple(t[(i + 1) % 3])) for t in triangles for i in range(3)
    )
    assert all(n == edges[b, a] == 1 for (a, b), n in edges.items())
    a, b, c = triangles.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    assert (np.linalg.norm(normals, axis=1) > 0).all()
    assert (a * normals).sum() / 6 == pytest.approx(volume, abs=1e-3)


@pytest.mark.parametrize("angle", [0, 31.1, -123.7])
def test_stepped_prism_is_one_closed_mesh_with_no_internal_walls(angle):
    e = stepped(angle=angle)
    mesh = build_mesh(e)
    e["height_zones"]["mesh"] = mesh
    # The left strip has a 2 m² courtyard and the right strip a 6 m² recess.
    volume = (34 * 7 + 45 * 11 + 57 * 5) * 3.25
    assert mesh["volume_m3"] == pytest.approx(volume, abs=1e-5)
    parts = [Polygon(z["rings"][0], z["rings"][1:]) for z in e["height_zones"]["zones"]]
    outer = Polygon(e["geometry"]["rings"][0], e["geometry"]["rings"][1:])
    assert union_all(parts).symmetric_difference(outer).area < 1e-6
    points, meta = vertices(glb(snapshot(e)))
    assert meta["height_m"] is None
    assert meta["height_zones"]["zones"] == e["height_zones"]["zones"]
    assert_solid(points, volume)
    pointer = 0
    steps = {}
    for face, span in zip(mesh["faces"], meta["face_ranges"], strict=True):
        assert span["start"] == pointer
        assert span["count"] == len(face["vertices"])
        assert face["zone_id"] == span["zone_id"] and span["kind"] == face["kind"]
        end = pointer + span["count"]
        np.testing.assert_allclose(
            points[pointer:end], face["vertices"], atol=1e-4, rtol=0
        )
        if span["kind"] == "step":
            face_xyz = points[pointer:end]
            assert span["zone_id"] == "part-1"
            assert max(face_xyz[:, 2]) == pytest.approx(-1.5 + 11 * 3.25)
            steps[span["boundary_id"]] = np.ptp(face_xyz[:, 2])
        elif span["kind"] == "exterior":
            for p in points[pointer:end]:
                assert outer.boundary.distance(Point(p[:2])) <= 1e-4
        pointer = end
    assert pointer == len(points)
    assert steps == {"cut-0": 4 * 3.25, "cut-1": 6 * 3.25}


@pytest.mark.parametrize("floors", [(5, 5, 8), (8, 5, 5), (5, 5, 5)])
def test_continuous_equal_height_retains_evidence_without_interior_faces(floors):
    e = stepped(floors=floors)
    points, meta = vertices(glb(snapshot(e)))
    assert_solid(
        points, sum(n * f * 3.25 for n, f in zip([34, 45, 57], floors, strict=True))
    )
    assert len(meta["height_zones"]["zones"]) == 3
    steps = {f["boundary_id"] for f in meta["face_ranges"] if f["kind"] == "step"}
    assert steps == {f"cut-{i}" for i in (0, 1) if floors[i] != floors[i + 1]}


def test_pinned_mesh_must_match_revised_assumptions_and_cut_positions():
    original = stepped()
    original["height_zones"]["mesh"] = build_mesh(original)
    before = glb(snapshot(original))
    stale = deepcopy(original)
    stale["height_zones"]["zones"][1]["floor_height_m"] = 3.5
    with pytest.raises(Problem) as ex:
        glb(snapshot(stale))
    assert ex.value.code == "SNAPSHOT_MISMATCH"
    moved = glb(snapshot(stepped(left=5)))
    taller = glb(snapshot(stepped(left=5, mid_storey=3.5)))
    assert len({before, moved, taller}) == 3
    assert vertices(moved)[1]["volume_m3"] - vertices(before)[1][
        "volume_m3"
    ] == pytest.approx(-9 * 4 * 3.25)
    assert vertices(taller)[1]["volume_m3"] - vertices(moved)[1][
        "volume_m3"
    ] == pytest.approx(36 * 11 * 0.25)
    assert glb(snapshot(original)) == before


def test_held_proposal_is_not_exportable():
    e = stepped()
    e["height_zones"]["state"] = "held"
    with pytest.raises(Problem) as ex:
        glb(snapshot(e))
    assert ex.value.code == "UNAPPROVED_HEIGHT_ZONES"


def test_boundary_identity_must_match_adjacent_parts_even_if_heights_agree():
    e = stepped(floors=(5, 5, 5))
    e["height_zones"]["boundaries"][0]["zone_ids"] = ["part-0", "part-2"]
    with pytest.raises(Problem) as ex:
        build_mesh(e)
    assert ex.value.code == "INVALID_HEIGHT_ZONES"


@pytest.mark.parametrize(
    "cuts",
    [
        [[[3, 0], [3, 8.9999]]],  # even a small missing segment requires review
        [[[2, 12], [2, 14]]],
        [[[0, 0], [0, 9]]],
        [[[4, 0], [4, 9]], [[4, 0], [4, 9]]],
        [[[3, 0], [10, 9]], [[9, 0], [4, 9]]],
        [[[1.5, 0], [1.5, 9]]],  # disconnected by courtyard
    ],
)
def test_incomplete_ambiguous_or_crossing_cuts_are_not_silently_repaired(cuts):
    with pytest.raises(Problem) as ex:
        partition([RING, COURT], cuts)
    assert ex.value.code == "INVALID_HEIGHT_ZONES"


@pytest.mark.parametrize(
    "defect", ["overlap", "gap", "outside", "cross", "open", "wrong-cut"]
)
def test_invalid_persisted_coverage_rejected_even_if_area_totals_match(defect):
    e = stepped()
    data = e["height_zones"]
    ring = data["zones"][1]["rings"][0]
    if defect in {"overlap", "gap", "outside"}:
        left = min(v[0] for v in ring)
        for p in ring:
            if defect == "outside":
                p[1] += 1
            elif p[0] == left:
                p[0] += -1 if defect == "overlap" else 1
    elif defect == "cross":
        ring[1], ring[2] = ring[2], ring[1]
    elif defect == "open":
        ring.pop()
    else:
        for p in data["boundaries"][0]["points"]:
            p[0] += 0.5
    with pytest.raises(Problem) as ex:
        build_mesh(e)
    assert ex.value.code == "INVALID_HEIGHT_ZONES"


def test_shadow_solver_never_substitutes_full_footprint_at_maximum_height(monkeypatch):
    e = stepped()
    ground = {**block(), "kind": "site_boundary", "entity_id": "ground"}
    docs = {
        "frame": {"north_rotation_deg": 0},
        "analysis_profile": {
            "solar": {
                "fixed_altitude_deg": 45,
                "fixed_azimuth_deg": 180,
                "receiver_entity_id": "ground",
                "horizontal_receiver": True,
            }
        },
        "scene": {"entities": [ground, e]},
    }
    monkeypatch.setattr(physical_sun, "clipped_area", lambda *a, **kw: (0, 100, [], []))
    result = physical_sun.solar(None, None, docs)
    blocked = [
        f["metric"]
        for f in result
        if f["metric"]["key"]
        in {"shadow_length_m", "shadow_area_m2", "sunlit_fraction"}
    ]
    assert len(blocked) == 3
    assert all(m["value"] is None and m["state"] == "unknown" for m in blocked)
    assert all(
        any("구역별" in reason for reason in m["missing_inputs"]) for m in blocked
    )
