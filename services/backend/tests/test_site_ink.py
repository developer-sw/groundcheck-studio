"""Independent primitive fixtures. No project or private placement constants."""

import math

import ezdxf
import pytest

from services.backend.app.site_facilities import read_plan
from services.backend.app.site_ink import PlanReview, alignment, trace
from services.backend.app.site_regions import read_region
from services.backend.app.store import checked

FRAME = [1, 0, 0, 0, 1, 0, 0, 0, 1]


@pytest.mark.parametrize("flip", [1, -1])
@pytest.mark.parametrize("gap", [0, 1e-12])
def test_null_terminal_chord_does_not_suppress_a_valid_semicircle(flip, gap):
    doc = ezdxf.new()
    m = doc.modelspace()
    e = m.add_lwpolyline([(0, 0, 0), (0, 4, -1), (gap, 0, 2)], format="xyb", close=True)
    matrix = [flip, 0, 2000, 0, 1, 8000, 0, 0, 1]
    line = checked("SiteInkTrace", trace(e, matrix))
    assert len(line["edges"]) == 3
    straight, arc, held = line["edges"]
    assert straight["kind"] == "line"
    assert arc["sweep_rad"] == pytest.approx(-math.pi * flip)
    assert arc["center"] == pytest.approx([2000, 8002])
    assert held["kind"] == ("tiny" if gap else "zero")
    assert held["chord_units"] == gap and held["bulge"] == 2
    assert "center" not in held and line["issues"]
    if not gap:
        assert read_region(e, matrix).area == pytest.approx(2 * math.pi)
    h = m.add_hatch()
    loop = h.paths.add_edge_path()
    loop.add_line((0, 0), (0, 4))
    loop.add_arc((0, 2), 2, 270, 450, ccw=False)
    hatch = trace(h, matrix)
    assert hatch["closed"]
    for k in ("start", "end", "center", "sweep_rad"):
        assert hatch["edges"][1][k] == pytest.approx(arc[k])


@pytest.mark.parametrize("flip", [-1, 1])
def test_ellipse_matches_rotated_companion_and_rejects_partial_edge(flip):
    m = ezdxf.new().modelspace()
    e = m.add_ellipse((7, 5), major_axis=(3, -4), ratio=0.4)
    h = m.add_hatch()
    edge = h.paths.add_edge_path().add_ellipse((7, 5), (3, -4), 0.4)
    mtx = [0, 2, 0, 2 * flip, 0, 0, 0, 0, 1]
    a, b = [checked("SiteInkTrace", trace(v, mtx)) for v in (e, h)]
    assert len(a["edges"]) == len(b["edges"]) == 1
    # ezdxf converts an ellipse-edge angle to a parameter using atan2.
    # Preserve both readings rather than rounding the raw sweep.
    for key, value in a["edges"][0].items():
        expected = (
            pytest.approx(value, abs=2e-15, rel=0) if key == "sweep_rad" else value
        )
        assert b["edges"][0][key] == expected
    arc = a["edges"][0]
    assert arc["major"] == [-8, 6 * flip]
    assert arc["ratio"] == 0.4
    assert math.hypot(*arc["minor"]) == 4
    assert arc["sweep_rad"] == pytest.approx(-flip * math.tau)
    edge.end_angle = 180
    result = trace(h, mtx)
    assert not result["edges"] and not result["closed"] and result["issues"]


def test_cycle_and_reverse_keep_independent_shift_and_curve_difference():
    m = ezdxf.new().modelspace()
    src = m.add_lwpolyline(
        [(2, 1, 0.25), (6, 1, 0), (6, 9, 0), (2, 9, 0)], format="xyb", close=True
    )
    base = m.add_lwpolyline(
        [(6, 8.99, 0), (6, 0.99, -0.251), (2, 0.99, 0), (2, 8.99, 0)],
        format="xyb",
        close=True,
    )
    a, b = trace(src, FRAME), trace(base, FRAME)
    cmp = checked("SiteInkAlignment", alignment(a, b))
    assert cmp["reversed"] and cmp["worst_edge"] == 0 and cmp["base_edge"] == 1
    assert cmp["translation_m"] == pytest.approx([0, 0.01])
    assert cmp["residual_m"] < 1e-10 and cmp["midpoint_m"] == pytest.approx(0.002)
    assert b["edges"][1]["start"] == [6, 0.99]
    base.closed = False
    assert alignment(a, trace(base, FRAME)) is None


def test_nested_symbol_retains_insert_and_child_after_display_sort():
    base = ezdxf.new()
    child = base.blocks.new("ink", base_point=(4, 7))
    p = child.add_line((4, 7), (4, 8))
    boundary = child.add_lwpolyline([(4, 7), (7, 7), (7, 11), (4, 11)], close=True)
    parent = base.blocks.new("parking")
    ref = parent.add_blockref("ink", (5, 3), dxfattribs={"rotation": 90})
    for sign in (-1, 1):
        base.modelspace().add_blockref("parking", (1, 1), dxfattribs={"xscale": sign})
    proof = PlanReview(FRAME)
    fixtures = read_plan(base, ezdxf.new(), FRAME, [], evidence=proof)["fixtures"]
    symbols = checked("SitePlanReview", proof.result())["symbols"]
    assert len(symbols) == len(fixtures) == 2
    for value, item in zip(symbols, fixtures, strict=True):
        assert item["path"] == value["path"] == value["insert"]["handle"]
        assert item["reflected"] == (value["insert"]["scale"][0] < 0)
        outer, mark = value["children"]
        assert outer["closed"] and outer["handle"] == boundary.dxf.handle
        assert mark["handle"] == p.dxf.handle
        assert outer["chain"][0]["handle"] == ref.dxf.handle
        assert outer["chain"][0]["base"] == [4, 7, 0]
    assert fixtures[0]["lines"] != fixtures[1]["lines"]


def test_shallow_arc_keeps_sweep_and_marks_ill_conditioned_center():
    # A one-ulp shift of either chord end moves the remote centre
    # appreciably while the finite arc stays inside a sub-nanometre band.
    entity = (
        ezdxf.new()
        .modelspace()
        .add_lwpolyline(
            [(1e6, 9, -1e-12), (1e6, 17, 0), (1e6 + 5, 7, 0)], format="xyb", close=True
        )
    )
    item = checked("SiteInkTrace", trace(entity, FRAME))
    edge = item["edges"][0]
    assert edge["kind"] == "arc" and edge["bulge"] == -1e-12
    assert edge["center"][1] == pytest.approx(13, abs=1e-12)
    assert any("중심" in s for s in item["issues"])
    assert item["closed"] and edge["sweep_rad"] < 0
