"""Read the binary POSITION payload, independently of metadata and exporter helpers."""

import json
from collections import Counter
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Polygon
from shapely.ops import unary_union

from services.backend.app import physical_sun
from services.backend.app.building_height import resolve_building
from services.backend.app.export_geometry import glb
from services.backend.tests.glb_reader import vertices

EPS_M = 1e-5


def value(key, number, state="known", unit="m"):
    return {
        "key": key,
        "state": state,
        "unit": unit,
        "value": number,
        "evidence_ids": [key + "-ref"],
    }


def block(*properties, bottom=None, top=None, rings=None):
    return {
        "entity_id": "apartment-A",
        "label": "합성 건물",
        "layer_id": "buildings",
        "kind": "building",
        "geometry": {
            "type": "polygon",
            "rings": rings or [[[213, 42], [225, 42], [225, 50], [213, 50], [213, 42]]],
        },
        "properties": list(properties),
        "evidence_ids": ["outline-ref"],
        "vertical": {
            "status": "known" if top is not None else "unknown",
            "z_min_m": bottom,
            "z_max_m": top,
        },
    }


def snapshot(*entities):
    return {
        "view": {},
        "context": {"scene_revision_id": "scene-1", "review_context_id": "review-1"},
        "docs": {"scene": {"entities": list(entities)}},
    }


def test_60m_building_is_not_just_an_attribute():
    e = block(value("height_m", 60), bottom=0, top=60)
    site, extras = vertices(glb(snapshot(e)))
    assert extras["height_m"] == 60
    assert np.ptp(site, axis=0).tolist() == pytest.approx([12, 8, 60], abs=EPS_M)
    assert site.min(axis=0).tolist() == pytest.approx([213, 42, 0], abs=EPS_M)
    assert extras["building_height"]["height_state"] == "known"
    assert not extras["render_plane_assumed"]


def floors(storey=3):
    return (
        value("floor_count", 24, unit="count"),
        value("floor_height_m", storey, "assumed" if storey else "unknown"),
    )


def test_72m_assumption_preserves_concavity_courtyard_and_nonzero_base():
    # 14x9 minus a 5x4 recess and a 2x3 courtyard = 100 square metres.
    # Both rings are supplied with the opposite winding to the desired faces.
    outline = [[0, 0], [0, 9], [9, 9], [9, 5], [14, 5], [14, 0], [0, 0]]
    hole = [[2, 1], [4, 1], [4, 4], [2, 4], [2, 1]]
    rings = [
        [[x + 500000.25, y + 1000000.5] for x, y in ring] for ring in (outline, hole)
    ]
    e = block(*floors(), value("base_elevation_m", -2.25, "assumed"), rings=rings)
    site, extras = vertices(glb(snapshot(e)))
    assert extras["height_m"] == 72
    assert extras["building_height"]["height_state"] == "assumed"
    assert extras["building_height"]["base_state"] == "assumed"
    assert extras["building_height"]["source"] == "floors"
    assert "floor_count-ref" in extras["building_height"]["evidence_ids"]
    assert site.min(axis=0).tolist() == pytest.approx(
        [500000.25, 1000000.5, -2.25], abs=EPS_M
    )
    assert site.max(axis=0).tolist() == pytest.approx(
        [500014.25, 1000009.5, 69.75], abs=EPS_M
    )
    # Check the actual triangles, including normals, volume and every wall edge.
    triangles = (site - site.min(axis=0)).reshape(-1, 3, 3)
    a, b, c = triangles.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    volume = (a * normals).sum() / 6
    assert volume == pytest.approx(7200, abs=EPS_M)
    for level, sign in [(72, 1), (0, -1)]:
        mask = (triangles[:, :, 2] == level).all(axis=1)
        assert (sign * normals[mask, 2] > 0).all()
        cover = unary_union([Polygon(tri[:, :2]) for tri in triangles[mask]])
        assert cover.equals(Polygon(outline, [hole]))
    edges = Counter(
        (tuple(tri[i]), tuple(tri[(i + 1) % 3])) for tri in triangles for i in range(3)
    )
    assert all(count == edges[b, a] == 1 for (a, b), count in edges.items())


def test_floor_count_only_and_removing_assumption_keep_unknowns():
    before = block(*floors()[:1])
    removed = block(*floors(None))
    for e in (before, removed):
        site, extras = vertices(glb(snapshot(e)))
        assert set(site[:, 2]) == {0}
        assert extras["height_m"] is None and extras["render_plane_assumed"]
        resolved = extras["building_height"]
        assert resolved["base_m"] is None and resolved["height_state"] == "unknown"
        assert "floor_count-ref" in resolved["evidence_ids"]


def test_vertical_interval_and_floor_height_are_distinct_sources():
    e = block(bottom=12.5, top=44.5)
    site, extras = vertices(glb(snapshot(e)))
    assert set(site[:, 2]) == {12.5, 44.5}
    assert extras["building_height"]["source"] == "vertical"
    assert extras["height_m"] == 32
    e = block(*floors())
    site, extras = vertices(glb(snapshot(e)))
    assert set(site[:, 2]) == {0, 72}
    assert extras["building_height"]["base_m"] is None
    assert extras["render_plane_assumed"]


@pytest.mark.parametrize(
    "prop",
    [
        value("height_m", 30),
        value("base_elevation_m", 4, "assumed"),
        value("floor_height_m", 2.5, "assumed"),
    ],
)
def test_conflicting_sources_never_create_verified_solid(prop):
    e = block(floors()[0], prop, bottom=5, top=77)
    site, extras = vertices(glb(snapshot(e)))
    assert np.ptp(site[:, 2]) == 0
    assert extras["height_m"] is None
    assert extras["building_height"]["conflict"]


def test_ifc_mesh_still_wins_over_building_footprint():
    e = block(value("height_m", 11), bottom=4, top=15)
    matrix = [1, 0, 0, 210, 0, 1, 0, 40, 0, 0, 1, 4, 0, 0, 0, 1]
    e.update(
        derived_mesh_asset_id="mesh-A",
        canonical_geometry_asset={"native_to_local_matrix_row_major": matrix},
    )
    mesh = {"vertices": [[3, 2, 0], [4, 2, 11], [3, 3, 0]], "triangles": [[0, 1, 2]]}
    site, extras = vertices(glb(snapshot(e), {("mesh", "mesh-A"): mesh}))
    assert extras["display_asset_id"] == "mesh-A"
    assert site.tolist() == [[213, 42, 4], [214, 42, 15], [213, 43, 4]]


def test_locked_demo_is_a_24_metre_assumption():
    fixture = (
        Path(__file__).resolve().parents[3] / "fixtures" / "demo_scene_source.json"
    )
    scene = json.loads(fixture.read_text(encoding="utf-8"))
    e = next(e for e in scene["entities"] if e["entity_id"] == "building_001")
    assert e["locked"]
    assert resolve_building(e)["source"] == "vertical"
    site, extras = vertices(glb(snapshot(e)), "building_001")
    assert np.ptp(site[:, 2]) == 24
    assert extras["building_height"]["height_state"] == "assumed"


@pytest.mark.parametrize(
    "entity, expected, state",
    [
        (block(*floors()), 72, "assumed"),
        (block(*floors(None)), None, "unknown"),
        (block(value("height_m", 60), bottom=1, top=61), 60, "computed"),
        (block(value("height_m", 60), bottom=1, top=62), None, "unknown"),
    ],
)
def test_shadow_input_follows_same_resolved_height(
    monkeypatch, entity, expected, state
):
    receiver = dict(block(), entity_id="ground", kind="site_boundary")
    docs = {
        "frame": {"north_rotation_deg": 0},
        "analysis_profile": {
            "solar": {
                "fixed_altitude_deg": 45,
                "fixed_azimuth_deg": 60,
                "receiver_entity_id": "ground",
                "horizontal_receiver": True,
            }
        },
        "scene": {"entities": [receiver, entity]},
    }
    # Only stub the two PostGIS geometry operations. Exercise the actual solver
    # and calculation at tan(45°)=1, including evidence and missing-input state.
    monkeypatch.setattr(physical_sun, "shadow_polygon", lambda db, g, dx, dy: g)
    monkeypatch.setattr(physical_sun, "clipped_area", lambda *a, **kw: (0, 100, [], []))
    result = physical_sun.solar(None, None, docs)
    (shadow,) = (f for f in result if f["metric"]["key"] == "shadow_length_m")
    assert shadow["metric"]["state"] == state
    if expected is None:
        assert shadow["metric"]["value"] is None and shadow["metric"]["missing_inputs"]
    else:
        assert shadow["metric"]["value"] == pytest.approx(expected, abs=EPS_M)
    if state == "assumed":
        assert "floor_count-ref" in shadow["evidence_ids"]


def test_assumed_building_shadow_in_postgis(client):
    from services.backend.app.store import connect

    # Horizontal receiver covers the entire southward projection.
    ground = block(rings=[[[180, -60], [250, -60], [250, 80], [180, 80], [180, -60]]])
    ground.update(kind="site_boundary", entity_id="receiver")
    docs = {
        "frame": {"north_rotation_deg": 0},
        "analysis_profile": {
            "solar": {
                "fixed_altitude_deg": 45,
                "fixed_azimuth_deg": 0,
                "receiver_entity_id": "receiver",
                "horizontal_receiver": True,
            }
        },
        "scene": {"entities": [ground, block(*floors())]},
    }
    with connect() as db:
        metrics = {
            f["metric"]["key"]: f["metric"] for f in physical_sun.solar(db, None, docs)
        }
    assert metrics["shadow_length_m"]["state"] == "assumed"
    assert metrics["shadow_length_m"]["value"] == pytest.approx(72)
    assert metrics["shadow_area_m2"]["value"] == pytest.approx(12 * (8 + 72))
