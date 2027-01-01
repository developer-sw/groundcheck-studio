"""Original drawings in metres. No production project, keys or site fixtures."""

from copy import deepcopy
from math import cos, pi, sin, sqrt

import pytest
from shapely import Polygon

from services.backend.app import site_regions
from services.backend.app import tree_metrics as tm
from services.backend.app.store import Problem, checked
from services.backend.tests.test_cad_buildings import drawing
from services.backend.tests.test_solar_geometry import SITE, plain, rectangle, terraces

FRAME = [1, 0, 0, 0, 1, 0, 0, 0, 1]
FIXED = {"mode": "fixed", "azimuth_deg": 0, "elevation_deg": 45}


def tree(path, xy, width=2):
    return {
        "path": path,
        "species": "합성",
        "xy": xy,
        "symbol_m": 4,
        "width_m": width,
        "height_m": 5,
        "spec": "H5×R8",
        "match_path": None,
    }


def layers(at=(2, 0), width=2):
    return {
        "trees": [tree("slot/1", list(at), width), tree("slot/2", [2, -2], 1)],
        "areas": [
            {
                "kind": "site",
                "drawing": "base",
                "path": "a",
                "label": "경계",
                "polygons": SITE,
            }
        ],
    }


def test_signed_distance_ties_vertex_notch_hole_and_shared_height_edge():
    a = plain("a", 8, rectangle(-4, -2, -1, 2))
    b = plain("b", 9, rectangle(1, -2, 4, 2))
    src = layers((0, 0))
    original = deepcopy(src)
    result = tm.compare([b, a], src, FRAME, "slot/1", [1, 3], FIXED)
    checked("TreeComparison", result)
    before, after = result["before"], result["after"]
    assert [w["entity_id"] for w in before["walls"]] == ["a", "b"]
    assert before["crown_gap_m"] == 0
    assert before["symbol_gap_m"] == -1
    assert before["neighbors"][0]["crown_gap_m"] == pytest.approx(sqrt(8) - 1.5)
    assert after["walls"][0]["xy"] == [1, 2]
    assert src == original
    notch = plain(
        "notch",
        3,
        [[0, 0], [5, 0], [5, 1], [2, 1], [2, 5], [0, 5], [0, 0]],
    )
    court = plain("court", 4, rectangle(6, 0, 11, 6), rectangle(7, 1, 10, 4))
    r = tm.compare([court, notch], layers((3, 2)), FRAME, "slot/1", [8, 2], FIXED)
    assert r["before"]["walls"][0]["distance_m"] == 1
    assert r["after"]["walls"][0]["distance_m"] == 1
    assert r["after"]["blocked_reasons"] == []
    r = tm.compare([terraces()], layers(), FRAME, "slot/1", [2, 6], FIXED)
    hit = r["before"]["ray"]["hit"]
    assert hit["zone_id"] == "high" and hit["distance_m"] == 6
    inside = r["after"]
    assert inside["walls"][0]["distance_m"] == -2
    assert inside["blocked_reasons"] and inside["ray"]["state"] == "unknown"
    assert inside["crown_gap_m"] is None


@pytest.mark.parametrize("distance", [0, -1e-9, 1e-9])
def test_center_on_boundary_cannot_be_adopted(distance):
    r = tm.compare([terraces()], layers(), FRAME, "slot/1", [1, 4 - distance], FIXED)[
        "after"
    ]
    assert r["walls"][0]["distance_m"] == 0
    assert r["blocked_reasons"] and r["ray"]["state"] == "unknown"


def test_missing_width_never_falls_back_to_symbol_or_stem_or_moves_comparison():
    base = layers((2, 3), None)
    base["trees"][0]["match_path"] = "linked"
    r = tm.compare([terraces()], base, FRAME, "slot/1", [2, 0], FIXED)
    assert r["before"]["symbol_gap_m"] == -1
    assert r["after"]["symbol_gap_m"] == 2
    for v in r.values():
        assert v["crown_gap_m"] is None
        assert v["neighbors"][0]["crown_gap_m"] is None
        assert not v["blocked_reasons"]
        assert v["passage"]["width_m"] is None
        assert v["passage"]["missing"]
    assert base["trees"][0]["match_path"] == "linked"


def test_plot_center_and_disk_are_distinct_in_holes_parts_and_on_the_edge():
    src = layers((2, 0))
    src["areas"].append(
        {
            "path": "bed",
            "drawing": "planting",
            "label": "고사리",
            "kind": "groundcover",
            "polygons": [
                [rectangle(-4, -4, 5, 4), rectangle(0, -1, 4, 1)],
                [rectangle(7, -4, 9, 4)],
            ],
        }
    )

    def bed(row):
        return next(a for a in row["plots"] if a["path"] == "bed")

    r = tm.compare([terraces()], src, FRAME, "slot/1", [7, 0], FIXED)
    assert bed(r["before"])["distance_m"] == 1
    assert bed(r["before"])["overlap_m2"] == 0
    assert bed(r["after"])["distance_m"] == 0
    assert bed(r["after"])["overlap_m2"] == pytest.approx(pi / 2, abs=1e-7)
    v = bed(tm.compare([terraces()], src, FRAME, "slot/1", [8, 0], FIXED)["after"])
    assert v["distance_m"] == -1
    assert v["overlap_m2"] == pytest.approx(pi)
    src["trees"][0]["width_m"] = None
    v = bed(tm.compare([terraces()], src, FRAME, "slot/1", [8, 0], FIXED)["after"])
    assert v["overlap_m2"] is None


def test_tied_cast_vertex_and_grazing_roof_are_not_unqualified_sun_results():
    a = plain("a", 7, rectangle(0, 2, 4, 4))
    b = plain("b", 3, rectangle(-1, 2, 0, 4))
    for buildings, start in (([a, b], [0, 0]), ([a], [0, 0]), ([a], [1, -5])):
        r = tm.compare(buildings, layers(start), FRAME, "slot/1", [1, 0], FIXED)
        assert r["before"]["ray"]["state"] == "unknown"
        assert r["before"]["ray"]["reason"] == "BOUNDARY_CONTACT"
        assert r["after"]["ray"]["hit"]["entity_id"] == "a"


def test_day_counts_transitions_and_calibrated_instant_share_the_same_ray():
    light = {
        "mode": "date",
        "latitude": 36,
        "longitude": 126,
        "timezone": "Asia/Seoul",
        "day": "2026-12-17",
        "minute": 720,
        "basis": "custom",
        "north_deg": 180,
    }
    r = tm.compare(
        [terraces()], layers(), FRAME, "slot/1", [-8, 0], light, [light["day"]]
    )
    (old,) = r["before"]["daily"]
    (new,) = r["after"]["daily"]
    for result in (old, new):
        assert sum(result[k] for k in ("clear", "night", "unknown", "blocked")) == 600
    assert old["night"] == new["night"] > 0
    assert new["opened"] and new["closed"]
    assert new["clear"] - old["clear"] == len(new["opened"]) - len(new["closed"])
    for key, state in (("opened", "clear"), ("closed", "blocked")):
        minute = new[key][0]
        ray = tm.compare(
            [terraces()],
            layers(),
            FRAME,
            "slot/1",
            [-8, 0],
            {**light, "minute": minute},
        )
        assert ray["after"]["ray"]["state"] == state
    rotated = [0, 1, 0, -1, 0, 0, 0, 0, 1]
    out = tm.compare([terraces()], layers(), rotated, "slot/1", [2, 0], FIXED)
    assert out["before"]["ray"]["state"] == "clear"


def test_approved_dxf_cross_section_narrows_or_recovers_at_trunk_not_canopy():
    doc = drawing()
    m = doc.modelspace()
    entrance = m.add_line((0, 0), (0, 2000))
    walk = m.add_lwpolyline(rectangle(0, 0, 8000, 2000), close=True)
    stem = m.add_lwpolyline(rectangle(-200, -200, 200, 200), close=True)

    def read(polyline):
        return Polygon([(x / 1000, y / 1000) for x, y in polyline.get_points("xy")])

    access = tm.Passage(
        entrance=[[0, 0], [0, float(entrance.dxf.end.y) / 1000]],
        end=[8, 1],
        walkway=read(walk),
        trunk=read(stem),
        height_m=1.1,
        evidence_ids=[e.dxf.handle for e in (entrance, walk, stem)],
    )
    original = layers((4, 2.5), width=9)
    for y, width in ((1.8, 1.6), (2.7, 2.0), (2.5, 2.0)):
        r = tm.compare(
            [terraces()], original, FRAME, "slot/1", [4, y], FIXED, passage=access
        )
        assert r["before"]["passage"]["width_m"] == 2
        assert r["after"]["passage"]["width_m"] == pytest.approx(width)
        assert not r["after"]["passage"]["missing"]
    access.height_m = None
    assert tm.passage_width([4, 1.8], access)["width_m"] is None


def test_invalid_path_nonfinite_shift_and_corrupt_zones_do_not_produce_candidates():
    e = terraces()
    with pytest.raises(Problem):
        tm.compare([e], layers(), FRAME, "other", [0, 0], FIXED)
    with pytest.raises(Problem):
        tm.compare([e], layers(), FRAME, "slot/1", [float("nan"), 0], FIXED)
    e["height_zones"]["zones"][0]["rings"] = [rectangle(0, 4, 3, 6)]
    with pytest.raises(Problem):
        tm.compare([e], layers(), FRAME, "slot/1", [2, -1], FIXED)


def test_missing_site_or_declared_height_holds_only_sunlight():
    src = layers()
    src["areas"] = []
    r = tm.compare([terraces()], src, FRAME, "slot/1", [2, -1], FIXED)
    assert r["after"]["ray"]["reason"] == "MISSING_SITE"
    assert not r["after"]["blocked_reasons"]
    b = plain("a", 3, rectangle(0, 2, 4, 4))
    b["properties"] = []
    r = tm.compare([b], layers(), FRAME, "slot/1", [2, -1], FIXED)
    assert r["after"]["ray"]["reason"] == "MISSING_HEIGHT"
    assert r["after"]["walls"][0]["distance_m"] == 3


def test_repaired_source_is_flagged_without_mutating_layers():
    src = layers()
    src["areas"].append(
        {
            "kind": "shrub",
            "path": "branch/a",
            "drawing": "planting",
            "label": "생울타리",
            "repaired": True,
            "polygons": [[rectangle(-3, -3, 3, 3)]],
        }
    )
    reading = tm.compare([terraces()], src, FRAME, "slot/1", [2, -1], FIXED)
    assert "보정 검토" in reading["after"]["plots"][0]["label"]
    assert src["areas"][1]["label"] == "생울타리"
    assert reading["after"]["plots"][0]["boundary_review"] == {
        "source_arc_count": 0,
        "source_distance_m": None,
    }


def _crossing_circles():
    hatch = drawing().modelspace().add_hatch()
    path = hatch.paths.add_edge_path()
    for x, start in ((0, 60), (0, 240), (1, 120), (1, 300)):
        path.add_arc((x, 0), 1, start, start + 180)
    return hatch


@pytest.mark.parametrize("reflection", [-1, 1])
def test_repaired_bed_original_arc_does_not_replace_the_adopted_polygon(reflection):
    matrix = [0, -reflection, 10, 1, 0, 30, 0, 0, 1]
    bed = site_regions.area(
        _crossing_circles(), "planting", "groundcover", "합성 원호", matrix
    )
    checked("SiteArea", bed)
    assert bed["repaired"] and len(bed["source_arcs"]) == 4
    src = layers((10, 29.5))
    src["areas"].append(bed)
    prior = deepcopy(src)
    old_layers = site_regions.strip_curves(src)
    assert "source_arcs" not in old_layers["areas"][1]
    # Inside the arc but outside one chord. Only the diagnostic may disagree.
    a = pi / 3 + 16.5 * pi / 25
    point = [10 - reflection * 0.999 * sin(a), 30 + 0.999 * cos(a)]
    cases = [
        tm.compare([terraces()], data, matrix, "slot/1", point, None)
        for data in (src, old_layers)
    ]
    for result in cases:
        checked("TreeComparison", result)
    r = cases[0]["after"]["plots"][0]
    assert r["distance_m"] > 0
    assert r["boundary_review"]["source_distance_m"] == pytest.approx(-0.001)
    assert r["boundary_review"]["source_arc_count"] == 4
    start = cases[0]["before"]["plots"][0]
    assert start["boundary_review"]["source_distance_m"] == pytest.approx(-0.5)
    for result in cases:
        for row in result.values():
            row["plots"][0].pop("boundary_review")
        checked("TreeComparison", result)  # Earlier saved reviews.
    assert cases[0] == cases[1]
    assert src == prior


def test_arc_ray_at_shared_end_contact_tangent_and_unsupported_transform():
    hatch = _crossing_circles()
    rings = site_regions.read_region(hatch, FRAME).source_arcs
    assert tm._arc_distance(tm.Point(0.5, sqrt(3) / 2), rings) == 0
    assert tm._arc_distance(tm.Point(0, 1), rings) == 0
    assert tm._arc_distance(tm.Point(3, 1), rings) == pytest.approx(sqrt(5) - 1)
    assert tm._arc_distance(tm.Point(1.5, 0), rings) == pytest.approx(-0.5)
    assert tm._arc_distance(tm.Point(-2, 0), rings) == pytest.approx(1)
    matrix = [1, 0, 0, 0, 2, 0, 0, 0, 1]
    assert site_regions.read_region(hatch, matrix).source_arcs is None


def test_diagnostic_shape_and_review_contracts_are_closed():
    bed = site_regions.area(
        _crossing_circles(), "planting", "groundcover", "합성 원호", FRAME
    )
    with pytest.raises(Problem):
        checked("SiteArea", {**bed, "source_arcs": [[0, 1]]})
    src = layers()
    src["areas"].append(bed)
    comparison = tm.compare([terraces()], src, FRAME, "slot/1", [1, 2], FIXED)
    result = comparison["after"]["plots"][0]
    checked("TreePlot", result)
    with pytest.raises(Problem):
        checked("TreePlot", {**result, "boundary_review": {"source_arc_count": 1}})
    with pytest.raises(Problem):
        checked("TreePlot", {**result, "source_arcs": bed["source_arcs"]})
