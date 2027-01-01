"""Independent synthetic DXFs. The CAD evidence and the display copy stay distinct."""

import math

import ezdxf
import pytest
from shapely import Polygon

from services.backend.app.site_facilities import read_plan
from services.backend.app.site_ground import _green, _numbers, _planting, read_ground
from services.backend.app.site_regions import parts, read_region

IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def square(x=0, y=0, side=1):
    return [(x, y), (x + side, y), (x + side, y + side), (x, y + side)]


def hatch(m, points, source, layer):
    h = m.add_hatch(dxfattribs={"layer": layer})
    p = h.paths.add_polyline_path(points, is_closed=True)
    p.source_boundary_objects = [source.dxf.handle]
    return h


@pytest.mark.parametrize("bulge", [1, -1])
@pytest.mark.parametrize("flip", [1, -1])
def test_signed_bulge_area_and_frame_invariance(bulge, flip):
    m = ezdxf.new().modelspace()
    boundary = m.add_lwpolyline(
        [(0, 0, bulge), (2, 0, 0), (2, 4, 0), (0, 4, 0)], format="xyb", close=True
    )
    region = read_region(boundary, [0, -2, 7, flip * 2, 0, -9, 0, 0, 1])
    assert region.area == pytest.approx(4 * (8 + bulge * math.pi / 2))
    assert 0.00001 < abs(region.area - region.shape.area) < 0.03
    assert not region.repaired


@pytest.mark.parametrize("ccw", [True, False])
def test_clockwise_boundary_and_hole_islands(ccw):
    h = ezdxf.new().modelspace().add_hatch()
    path = h.paths.add_edge_path()
    # The two directed semicircles close in either traversal direction.
    path.add_arc((0, 0), 3, 0, 180, ccw)
    path.add_arc((0, 0), 3, 180, 360, ccw)
    h.paths.add_polyline_path(square(-1, -1, 2), is_closed=True)
    h.paths.add_polyline_path(square(-0.5, -0.5, 1), is_closed=True)
    h.dxf.hatch_style = 0
    region = read_region(h, IDENTITY)
    assert region.area == pytest.approx(9 * math.pi - 4 + 1)
    assert len(parts(region.shape)) == 2
    assert len(max(parts(region.shape), key=lambda p: p.area).interiors) == 1
    h.dxf.hatch_style = 1
    assert read_region(h, IDENTITY).area == pytest.approx(9 * math.pi - 4)
    h.dxf.hatch_style = 2
    assert read_region(h, IDENTITY).area == pytest.approx(9 * math.pi)


def test_repeated_hatch_and_self_touch_do_not_multiply_green_areas():
    doc = ezdxf.new()
    m = doc.modelspace()
    ring = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0), (-1, 0), (-1, -1), (0, -1)]
    source = m.add_lwpolyline(ring, close=True, dxfattribs={"layer": "자연_녹지"})
    for _ in range(2):
        hatch(m, ring, source, "자연_녹지")
    ellipse = m.add_ellipse(
        (9, 3), major_axis=(0, 2), ratio=0.5, dxfattribs={"layer": "인공_녹지"}
    )
    hatch(m, square(), ellipse, "인공_녹지")
    m.add_lwpolyline(square(100, 10), close=True, dxfattribs={"layer": "인공_녹지"})
    values = _green(doc, IDENTITY, [])
    assert len(values) == 2
    by_kind = {v["kind"]: v for v in values}
    assert by_kind["artificial"]["area_m2"] == pytest.approx(2 * math.pi)
    v = by_kind["natural"]
    assert v["repaired"] and len(v["polygons"]) == 2 and v["area_m2"] == 2
    assert len(v["refs"]) == 2
    assert all(Polygon(r[0]).is_valid for r in v["polygons"])


def test_associated_interior_outline_is_not_another_area():
    doc = ezdxf.new()
    m = doc.modelspace()
    outer = square(side=6)
    hole = square(2, 2, 1)
    ring = m.add_lwpolyline(outer, close=True, dxfattribs={"layer": "자연_녹지"})
    void = m.add_lwpolyline(hole, close=True, dxfattribs={"layer": "자연_녹지"})
    h = hatch(m, outer, ring, "자연_녹지")
    h.dxf.hatch_style = 0
    p = h.paths.add_polyline_path(hole, is_closed=True)
    p.source_boundary_objects = [void.dxf.handle]
    (item,) = _green(doc, IDENTITY, [])
    assert item["area_m2"] == 35 and len(item["polygons"][0]) == 2


def tags(h, group, qty, spec):
    h.set_xdata(
        "SYNTHETIC",
        [
            (1000, group),
            (1000, ""),
            (1040, qty),
            (1005, "0"),
            (1005, "0"),
            (1070, 1),
            (1000, "예시"),
            (1000, "C1"),
            (1000, "C1"),
            (1000, "C1"),
            (1000, "test"),
            (1040, 0),
            (1040, 0),
            (1040, 0),
            (1040, 0),
            (1070, 0),
            (1070, 0),
            (1000, spec),
        ],
    )


def test_typed_planting_counts_do_not_depend_on_text_or_group_uniqueness():
    doc = ezdxf.new()
    m = doc.modelspace()
    for i, (qty, spec) in enumerate(
        [(8, "H0.4xW0.3"), (7, "H0.4xW0.3"), (11, "8cm"), (1.5, "8cm")]
    ):
        ring = square(i * 2)
        source = m.add_lwpolyline(ring, close=True)
        layer = "관목_Plant" if i < 2 else "지피_Plant"
        tags(hatch(m, ring, source, layer), "same-group", qty, spec)
        if i == 1:
            tags(hatch(m, ring, source, layer), "same-group", qty, spec)
    paper = doc.layout()
    for i, s in enumerate(["예시", "H0.4xW0.3", "주", "15", "15"]):
        paper.add_text(s, height=1).set_placement((i * 5, 0))
    notes = []
    values = _planting(doc, IDENTITY, notes)
    assert len(values) == 3
    assert sum(v["quantity"] for v in values if v["kind"] == "shrub") == 15
    assert values[0]["height_m"] == 0.4 and len(values[0]["refs"]) == 6
    assert values[2]["height_m"] is None and values[2]["quantity"] == 11
    assert any("중복" in note for note in notes)
    assert any("XDATA 검토" in note for note in notes)


def test_grand_total_does_not_double_count_subtotals():
    m = ezdxf.new().modelspace()
    for i, (label, val) in enumerate([("소계", 1), ("소 계", 2), ("합 계", 3)]):
        m.add_text(label, height=1).set_placement((0, i * 3))
        m.add_text(str(val), height=1).set_placement((8, i * 3))
    assert sum(n for _, _, n in _numbers([m])) == 3


def test_active_nested_reflected_symbols_use_block_origin_and_transformed_center():
    base = ezdxf.new()
    m = base.modelspace()
    detail = ezdxf.new()
    block = base.blocks.new("seat", base_point=(10, 2))
    block.add_lwpolyline(square(10, 2, 2), close=True)
    group = base.blocks.new("outdoor-table")
    group.add_blockref("seat", (0, 0))
    base.blocks.new("unused-table").add_lwpolyline(square(4, 3), close=True)
    m.add_blockref("outdoor-table", (5, 5), dxfattribs={"rotation": 90, "xscale": -1})
    m.add_blockref("outdoor-table", (15, 5))
    detail.modelspace().add_lwpolyline(
        square(2, 2, 5), close=True, dxfattribs={"layer": "상세-bound"}
    )
    m.add_lwpolyline(square(side=20), close=True, dxfattribs={"layer": "구역계"})
    m.add_text("+1.20").set_placement((5, 5))
    m.add_text("+1.35").set_placement((25, 5))
    site = read_plan(base, detail, IDENTITY, [])
    a, b = site["fixtures"]
    assert a["origin"] == [5, 5] and a["xy"] == pytest.approx([4, 4])
    assert a["reflected"] and a["inside_detail"] and a["width_m"] == pytest.approx(2)
    assert not b["reflected"] and not b["inside_detail"]
    assert [v["inside"] for v in site["levels"]] == [True, False]
    assert len(site["areas"]) == 2


def test_invalid_meter_transform_is_rejected_before_any_io():
    with pytest.raises(ValueError, match="CAD_UNITS_REQUIRED"):
        read_ground(None, None, None, None, [1, 0, 0, 0, 2, 0, 0, 0, 1])


def test_fitted_polyline_uses_generated_vertices_not_control_polygon():
    m = ezdxf.new().modelspace()
    source = m.add_polyline2d(square(side=5) + square(side=3), close=True)
    source.dxf.flags |= 4
    source.dxf.smooth_type = 6
    for i, v in enumerate(source.vertices):
        v.dxf.flags = 16 if i < 4 else 8
    result = read_region(source, IDENTITY)
    assert result.area == pytest.approx(9)
    assert result.shape.equals(Polygon(square(side=3)))
