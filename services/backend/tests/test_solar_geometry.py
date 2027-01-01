"""Synthetic ground-ray, swept-area, common-domain and E08 regression tests."""

import pytest
from shapely import Point, Polygon, union_all

from services.backend.app.height_zones import build_mesh
from services.backend.app.physical_sun import solar
from services.backend.app.solar_geometry import SolarModel
from services.backend.app.store import connect
from services.backend.tests.test_building_glb import block, value


def rectangle(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]


SITE = [[rectangle(-12, -12, 12, 12)]]


def terraces():
    e = block(rings=[rectangle(0, 4, 4, 8)])
    e["cad_class"] = "building"
    e["height_zones"] = {
        "base_m": 0,
        "state": "assumed",
        "floor_height_m": 2,
        "boundaries": [{"boundary_id": "wall", "points": [[0, 6], [4, 6]]}],
        "zones": [
            {
                "zone_id": label,
                "evidence_ids": [label + "-ref"],
                "rings": [rectangle(0, y, 4, y + 2)],
                "floors": floors,
                "floor_height_m": 2,
            }
            for label, y, floors in (("low", 4, 1), ("high", 6, 4))
        ],
    }
    e["height_zones"]["mesh"] = build_mesh(e)
    return e


def e08(db, entity):
    doc = {
        "scene": {
            "entities": [
                dict(block(rings=SITE[0]), entity_id="ground", kind="site_boundary"),
                entity,
            ]
        },
        "frame": {"north_rotation_deg": 0},
        "analysis_profile": {
            "solar": {
                "fixed_altitude_deg": 45,
                "fixed_azimuth_deg": 90,
                "receiver_entity_id": "ground",
                "horizontal_receiver": True,
            }
        },
    }
    return solar(db, None, doc)


def test_approved_cad_zones_reach_e08_postgis_without_filling_low_roof(client):
    # E08 counts the whole receiver, including the footprint.
    with connect() as db:
        results = e08(db, terraces())
    shade = next(r for r in results if r["metric"]["key"] == "shadow_area_m2")
    assert shade["metric"]["value"] == pytest.approx(2 * (4 + 2) + 2 * (4 + 8))
    assert shade["metric"]["state"] == "assumed"
    assert {"low-ref", "high-ref"}.issubset(shade["evidence_ids"])


def plain(eid, height, *rings):
    return {**block(value("height_m", height), rings=list(rings)), "entity_id": eid}


def test_nearest_wall_above_ray_and_matching_timeline():
    e = terraces()
    xy = [[2, 0], [-3, 7]]
    detailed = SolarModel([e], SITE)
    control = SolarModel([e], SITE, flat=True)
    first = detailed.trace(xy, 0, 45)[0]
    assert first["hit"]["zone_id"] == "high"
    assert first["hit"]["xy"] == [2, 6]
    assert first["hit"]["ray_m"] == pytest.approx(6)
    assert first["passed"][0]["zone_id"] == "low"
    assert first["passed"][0]["ray_m"] == pytest.approx(4)
    assert control.trace(xy, 0, 45)[0]["hit"]["zone_id"] == "low"
    assert detailed.timeline(xy, [(0, 45), (90, 45)]) == [
        [e["entity_id"] + "/high", "clear"],
        ["clear", e["entity_id"] + "/high"],
    ]
    assert detailed.areas(90, 45)["shadow_m2"] == pytest.approx(20)
    assert control.areas(90, 45)["shadow_m2"] == pytest.approx(32)
    assert e["height_zones"]["zones"][0]["floors"] == 1


def test_corner_collinearity_grazing_roof_and_deterministic_tie():
    a = plain("A", 3, rectangle(-2, 3, 0, 5))
    b = plain("B", 4, rectangle(0, 3, 2, 5))
    for order in ([a, b], [b, a]):
        hit = SolarModel(order, SITE).trace([[0, 0]], 360, 45)[0]
        assert hit["hit"]["entity_id"] == "A"
        assert hit["ties"][0]["entity_id"] == "B"
        assert hit["hit"]["ray_m"] == pytest.approx(3)
    model = SolarModel([b], SITE)
    assert model.trace([[-1, 4]], 45, 40)[0]["state"] == "blocked"
    assert model.trace([[-1.001, 4]], 45, 40)[0]["state"] == "clear"


@pytest.mark.parametrize("angle", [0, 90, 143, 180, 270])
def test_projection_matches_independent_rays_with_hole_notch_and_overlaps(angle):
    court = plain("court", 2, rectangle(-5, -5, 5, 5), rectangle(-3, -3, 3, 3))
    notch = plain(
        "notch", 8, [[6, 0], [10, 0], [10, 1], [7, 1], [7, 6], [6, 6], [6, 0]]
    )
    model = SolarModel([court, notch], SITE)
    points = [[x + 0.11, y + 0.23] for x in range(-12, 12) for y in range(-12, 12)]
    result = model.areas(angle, 45)
    shade = union_all([Polygon(p[0], p[1:]) for p in result["shadow_polygons"]])
    assert result["excluded_m2"] == pytest.approx(100 - 36 + 9)
    assert result["clear_m2"] + shade.area == pytest.approx(result["ground_m2"])
    for xy, ray in zip(points, model.trace(points, angle, 45), strict=True):
        if model.ground.contains(Point(xy)):
            assert ray["state"] == ("blocked" if shade.contains(Point(xy)) else "clear")
        else:
            assert ray["reason"] == "ON_BUILDING"


def test_only_compare_on_common_ground_and_ignore_nonbuilding_objects():
    a = plain("A", 4, rectangle(-3, 0, -1, 2))
    b = plain("B", 4, rectangle(1, 0, 3, 2))
    first = SolarModel([a, {**b, "kind": "facility"}, {**b, "kind": "tree"}], SITE)
    both = SolarModel([a, b], SITE)
    m = both.areas(90, 45, first)
    assert m["common_m2"] == pytest.approx(24**2 - 8)
    assert m["only_ground_m2"] == 0
    assert m["other_only_ground_m2"] == pytest.approx(4)
    assert m["both_shadow_m2"] == pytest.approx(8)
    assert m["only_shadow_m2"] == pytest.approx(4)
    assert m["neither_shadow_m2"] == pytest.approx(m["common_m2"] - 12)
    assert both.areas(90, 0)["night_m2"] == pytest.approx(24**2 - 8)
    assert both.areas(90, 90)["clear_m2"] == pytest.approx(24**2 - 8)
    assert both.timeline([[0, 1]], [(90, 90), (90, 45), (90, 0), (90, -1)]) == [
        ["clear"],
        ["B/"],
        ["night"],
        ["night"],
    ]


def test_invalid_coordinates_do_not_become_zero_or_clear():
    m = SolarModel([terraces()], SITE)
    pts = [[], [1, None], [False, 0], [3, float("nan")], [50, 50], [3, 5]]
    rows = m.trace(pts, 20, 60)
    assert [r["reason"] for r in rows] == ["INVALID_POINT"] * 4 + [
        "OUTSIDE_SITE",
        "ON_BUILDING",
    ]
    assert m.timeline(pts, [(0, 0)]) == [["unknown"] * len(pts)]
    with pytest.raises(ValueError, match="INVALID_SOLAR_ANGLE"):
        m.trace([[0, 0]], 0, 91)


@pytest.mark.parametrize(
    "invalid", ["missing", "base", "stale", "broken", "source", "conflict"]
)
def test_unverified_zones_stay_on_hold(invalid):
    e = terraces()
    data = e["height_zones"]
    if invalid == "missing":
        del data["zones"][0]["floor_height_m"]
    elif invalid == "base":
        data["base_m"] = -1
    elif invalid == "stale":
        data["zones"][0]["floors"] += 1
    elif invalid == "broken":
        data["zones"][0]["rings"][0][1][1] += 1
    elif invalid == "source":
        e["derived_mesh_asset_id"] = "ifc"
    else:
        e["properties"] = [value("height_m", 18)]
    with pytest.raises(ValueError):
        SolarModel([e], SITE)


def test_missing_or_conflicting_single_height_and_unclosed_geometry():
    with pytest.raises(ValueError, match="MISSING_HEIGHT"):
        SolarModel([block()], SITE)
    with pytest.raises(ValueError, match="HEIGHT_CONFLICT"):
        SolarModel([block(value("height_m", 8), bottom=0, top=7)], SITE)
    with pytest.raises(ValueError, match="INVALID_POLYGON"):
        SolarModel([plain("open", 4, [[1, 2], [0, 2], [0, 0]])], SITE)
