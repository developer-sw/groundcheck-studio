"""Analytic source vs. the accepted polygon. No project or drawing IDs."""

from copy import deepcopy
from math import cos, pi, sin

import pytest

from services.backend.app import site_regions
from services.backend.app.store import checked
from services.backend.app.tree_metrics import Point, TreeStudy
from services.backend.tests.test_tree_metrics import FRAME, drawing, layers, terraces


def disk(radius=1.0, *, clockwise=False, center=(0, 0)):
    hatch = drawing().modelspace().add_hatch()
    hatch.dxf.hatch_style = 0
    ring = hatch.paths.add_edge_path()
    for start in (180, 0) if clockwise else (0, 180):
        ring.add_arc(center, radius, start, start + 180, ccw=not clockwise)
    return hatch


def area(entity, matrix=FRAME, **kw):
    return site_regions.area(entity, "planting", "groundcover", "지피", matrix, **kw)


def reading(bed, point):
    src = layers()
    src["areas"].append(bed)
    prior = deepcopy(src)
    row = TreeStudy([terraces()], src, FRAME)._plots_at(Point(point), 1)[0]
    assert src == prior
    checked("TreePlot", row)
    return row


def test_valid_chords_still_require_a_source_comparison():
    theta = pi / 50
    point = (0.999 * cos(theta), 0.999 * sin(theta))
    entity = disk()
    bed = area(entity)
    assert not bed["repaired"]
    checked("SiteArea", bed)
    r = reading(bed, point)
    assert r["distance_m"] == pytest.approx(0.999 - cos(theta))
    assert "boundary_review" in r
    review = r["boundary_review"]
    assert review["source_distance_m"] == pytest.approx(-0.001)
    assert review["source_arc_count"] == 2
    d = review["detail"]
    assert (d["status"], d["relation"]) == ("measured", "different")
    assert d["nearest_source"]["xy"] == pytest.approx([cos(theta), sin(theta)])
    assert d["nearest_adopted"]["xy"] == pytest.approx(
        [cos(theta) ** 2, cos(theta) * sin(theta)]
    )
    assert site_regions.strip_curves({"areas": [bed]})["areas"] == [
        area(entity, reader_version=2)
    ]
    for v in (1, 2):
        historical = reading(area(entity, reader_version=v), point)
        assert "boundary_review" not in historical
        assert {k: v for k, v in r.items() if k != "boundary_review"} == historical


@pytest.mark.parametrize("sense", [1, -1])
@pytest.mark.parametrize("clockwise", [True, False])
@pytest.mark.parametrize(
    "x,y,value",
    [
        (0, 0, -1),
        (0, 1, 0),
        (-1, 0, 0),
        (3, 1, 10**0.5 - 1),
        (2, 0, 1),
        (0, -1 - 2e-8, 2e-8),
    ],
)
def test_endpoints_tangencies_rotations_and_reflection(sense, clockwise, x, y, value):
    frame = [0, -sense, 23, 1, 0, -18, 0, 0, 1]
    a = area(disk(clockwise=clockwise), frame)
    b = reading(a, (23 - sense * y, -18 + x))["boundary_review"]
    assert b["source_distance_m"] == pytest.approx(value, abs=1e-10)
    assert b["detail"]["status"] == "measured"


@pytest.mark.parametrize(
    "style,values",
    [
        (0, [-1, 0.5, -0.5, -0.5]),
        (1, [2, 0.5, -0.5, -0.5]),
        (2, [-3, -1.5, -0.5, -0.5]),
    ],
)
def test_rings_holes_islands_and_multiple_exteriors(style, values):
    entity = disk(3)
    for r, c in [(2, (0, 0)), (1, (0, 0)), (0.5, (5, 0))]:
        entity.paths.add_edge_path().add_arc(c, r, 0, 360)
    entity.dxf.hatch_style = style
    for x, v in zip((0, 1.5, 2.5, 5), values, strict=True):
        b = reading(area(entity), (x, 0))["boundary_review"]
        assert b["source_distance_m"] == pytest.approx(v)
        assert b["detail"]["status"] == "measured"


def test_bulge_is_bound_to_original_start_even_after_a_zero_length_chord():
    m = drawing().modelspace()
    vertices = [(0, 0, 0), (0, 0, 1), (2, 0, 0), (2, 2, 0), (0, 2, 0)]
    for e in (m.add_lwpolyline(vertices, format="xyb", close=True), m.add_hatch()):
        if e.dxftype() == "HATCH":
            e.paths.add_polyline_path(vertices, is_closed=True)
        row = reading(area(e), (1, -0.9))["boundary_review"]
        assert row["source_arc_count"] == 1
        assert row["source_distance_m"] == pytest.approx(-0.1)
        assert row["detail"]["nearest_source"]["edge_idx"] == 1
        assert row["detail"]["relation"] == "consistent"


def test_crossing_parity_is_diagnostic_and_cannot_confirm_intent():
    m = drawing().modelspace()
    e = m.add_lwpolyline([(0, 0), (3, 2), (0, 2), (3, 0)], close=True)
    b = reading(area(e), (1, 0.5))["boundary_review"]
    assert b["source_distance_m"] < 0
    d = b["detail"]
    assert d["status"] == "review" and d["contacts"] == 1 and d["reason"]
    assert d["relation"] == "indeterminate"
    assert d["contact_xy"] == pytest.approx([1.5, 1.0])


def test_open_or_distorted_curve_does_not_imply_outside():
    line = (
        drawing().modelspace().add_lwpolyline([(1, 1), (2, 1), (2, 2), (1, 1 + 1e-7)])
    )
    for bed in (area(line), area(disk(), [1, 0, 0, 0, 2, 0, 0, 0, 1])):
        b = reading(bed, (1.8, 1.5))["boundary_review"]
        assert b["source_distance_m"] is None
        d = b["detail"]
        assert d["status"] == "unavailable" and d["reason"]
        assert d["relation"] == "indeterminate" and d["nearest_source"] is None


@pytest.mark.parametrize("delta", [0, 2.5e-6, 0.16])
def test_adjacent_arcs_can_meet_again_below_a_display_chord(delta):
    # Unit circles share (1,0) and meet at (cos(delta), -sin(delta)).
    # The common endpoint alone is not a crossing. No drawing tolerance
    # may erase the second hit, even inside a valid display polygon.
    e = drawing().modelspace().add_hatch()
    path = e.paths.add_edge_path()
    path.add_arc((0, 0), 1, 180, 360)
    theta = delta * 180 / pi
    second = path.add_arc((1 + cos(delta), -sin(delta)), 1, 180 - theta, 360 - theta)
    path.add_line(second.real_end_point, (3, 2))
    path.add_line((3, 2), (-1, 2))
    path.add_line((-1, 2), (-1, 0))
    bed = area(e)
    d = reading(bed, (1, 0.4))["boundary_review"]["detail"]
    if delta:
        assert d["contacts"] == 1
        assert d["contact_xy"] == pytest.approx([cos(delta), -sin(delta)], abs=1e-11)
        assert d["status"] == "review"
        if delta < 1e-5:
            assert not bed["repaired"]
    else:
        assert d["contacts"] == 0 and d["status"] == "measured"


def test_major_arc_wrapping_zero_and_unrelated_screen_detail(monkeypatch):
    shape = drawing().modelspace().add_hatch()
    path = shape.paths.add_edge_path()
    arc = path.add_arc((0, 0), 2, 205, 505)
    path.add_line(arc.real_end_point, arc.real_start_point)
    for chord in (0.01, 0.002, 0.0003):
        monkeypatch.setattr(site_regions, "SAGITTA_M", chord)
        b = reading(area(shape), (1.9999, 0))["boundary_review"]
        assert b["source_distance_m"] == pytest.approx(-0.0001)
        assert b["detail"]["nearest_source"]["xy"] == pytest.approx([2, 0])
        assert b["detail"]["status"] == "measured"


def test_semicircle_with_diameter_hole_in_same_bed_and_shared_ends():
    e = drawing().modelspace().add_hatch()
    e.dxf.hatch_style = 0
    path = e.paths.add_edge_path()
    path.add_arc((0, 0), 2, 0, 180)
    path.add_line((-2, 0), (2, 0))
    e.paths.add_polyline_path([(-0.5, 0.5, 1), (0.5, 0.5, 1)], is_closed=True)
    b = reading(area(e), (0, 0.5))["boundary_review"]
    assert b["source_distance_m"] == pytest.approx(0.5)
    # The hole touches the diameter and must not be certified.
    assert b["detail"]["status"] == "review"


@pytest.mark.parametrize(
    "point,value", [((0, 0), -1), ((0, 1), 0), ((4, 0), 1), ((0, -2), 1), ((3, 0), 0)]
)
def test_ellipse_not_an_inscribed_polygon(point, value):
    e = drawing().modelspace().add_ellipse((0, 0), (3, 0), 1 / 3)
    r = reading(area(e), point)["boundary_review"]
    assert r["source_distance_m"] == pytest.approx(value)
    assert r["detail"]["status"] == "measured"


def test_finite_null_chord_with_bulge_is_not_silently_a_line():
    e = (
        drawing()
        .modelspace()
        .add_lwpolyline(
            [(0, 0, 1), (0, 0, 1), (2, 0, 0), (2, 2, 0), (0, 2, 0)],
            format="xyb",
            close=True,
        )
    )
    bed = area(e)
    assert bed["polygons"] == area(e, reader_version=2)["polygons"]
    b = reading(bed, (1, -0.999))["boundary_review"]
    assert b["source_distance_m"] is None
    assert "현" in b["detail"]["reason"]


def test_small_radius_large_coordinates_and_on_contact():
    m = drawing().modelspace()
    h = m.add_hatch()
    v = 0.000035
    h.paths.add_edge_path().add_arc((2610, 845), v, 55, 415)
    for dx, value in [(0, -v), (v, 0), (v + 2.5e-8, 2.5e-8)]:
        b = reading(area(h), (2610 + dx, 845))["boundary_review"]
        assert b["source_distance_m"] == pytest.approx(value, abs=1.0e-10)


def test_comparison_budget_is_a_visible_hold(monkeypatch):
    from services.backend.app import source_boundary

    monkeypatch.setattr(source_boundary, "MAX_EDGES", 1)
    bed = area(disk())
    assert bed["polygons"]
    result = reading(bed, (1, 0))["boundary_review"]
    assert result["source_distance_m"] is None
    assert "한도" in result["detail"]["reason"]


def test_other_bed_cannot_hide_disagreement_for_a_tree_with_unknown_width():
    src = layers(width=None)
    first = disk(center=(1, 0))
    second = disk()
    src["areas"] += [area(first), area(second)]
    a = pi / 50
    plots = TreeStudy([terraces()], src, FRAME)._plots_at(
        Point(0.999 * cos(a), 0.999 * sin(a)), None
    )
    assert len(plots) == 2
    assert plots[0]["boundary_review"]["detail"]["relation"] == "consistent"
    assert plots[1]["boundary_review"]["detail"]["relation"] == "different"


def test_document_uses_the_frozen_diagnostic_not_a_fresh_interpretation():
    from services.backend.app.inspection_pdf import _boundary_rows

    a = pi / 50
    circle = disk()
    pt = (0.999 * cos(a), 0.999 * sin(a))
    before = reading(area(circle, reader_version=2), pt)
    after = reading(area(circle), pt)
    no = reading(area(circle, [2, 0, 0, 0, 1, 0, 0, 0, 1]), pt)
    report = {
        "comparison": {"before": {"plots": [before]}, "after": {"plots": [after, no]}}
    }
    mismatch, hold = list(_boundary_rows(report))
    assert mismatch[0] == "후보" and mismatch[2] == "-1.000 / 안"
    assert mismatch[4] == "경계 판정 다름"
    assert hold[2] == "판독 보류" and "비균일" in hold[4]
