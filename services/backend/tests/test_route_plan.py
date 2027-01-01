"""Calibrated, source-backed circulation evidence. No external drawings."""

import math
from copy import deepcopy

import ezdxf
import pytest

from services.backend.app.annex_plan import Collector
from services.backend.app.site_facilities import read_plan
from services.backend.app.store import checked


def plan(doc, frame=(1, 0, 0, 0, 1, 0, 0, 0, 1)):
    c = Collector(frame)
    c.read("base", doc)
    out = read_plan(doc, ezdxf.new(), frame, [], annex=c)
    out["annex"] = checked("AnnexPlan", c.result([]))
    return out


def lane(fill=True, mirror=False, double=False):
    doc = ezdxf.new()
    model = doc.modelspace()
    road = model.add_lwpolyline(
        [(2, 5, 0), (-2, 5, 0), (-2, 0, 0), (0, 0, 0), (2, 0, 4)],
        format="xyb",
        dxfattribs={"layer": "도로"},
    )
    limits = [(0, 0), (2, 0), (2, 5), (7, 6), (7, -2), (0, -2)]
    if mirror:
        limits.reverse()
    if fill:
        model.add_lwpolyline(limits, dxfattribs={"layer": "구역계"})
    if double:
        model.add_lwpolyline(limits, dxfattribs={"layer": "boundary"})
    return doc, road.dxf.handle


@pytest.mark.parametrize("reverse", [False, True])
def test_original_end_tangent_does_not_close_the_road(reverse):
    doc, h = lane(mirror=reverse)
    layers = plan(doc)
    data = layers["annex"]["routes"]
    item = next(p for p in data["paths"] if p["path"] == h)
    assert not item["source"]["closed"]
    assert len(item["source"]["edges"]) == 4
    assert item["unused_end_bulge"] == 4
    (candidate,) = data["closures"]
    assert candidate["road"] == h and candidate["closing_length_m"] == 5
    assert candidate["area_m2"] == 20 and candidate["status"] == "comparison"
    assert not layers["areas"]
    assert sum(bool(x.get("shared")) for p in data["paths"] for x in p["runs"]) >= 1


def test_no_fabricated_gap_or_indeterminate_join():
    for doc, _ in [lane(fill=False), lane(double=True)]:
        result = plan(doc)["annex"]["routes"]
        assert not result["closures"]
    doc, h = lane()
    b = doc.entitydb[h]
    b[3] = (0, 0.001)
    assert not plan(doc)["annex"]["routes"]["closures"]


def test_checked_placement_retains_the_direction_after_a_reflection():
    doc = ezdxf.new()
    child = doc.blocks.new("stripe")
    ent = child.add_lwpolyline([(1, 1, 0.5), (3, 1, 2)], format="xyb")
    i = doc.modelspace().add_blockref(
        "stripe", (7, 2), dxfattribs={"xscale": -1, "layer": "계획-선"}
    )
    layers = plan(doc)
    (row,) = layers["annex"]["routes"]["paths"]
    assert row["path"] == i.dxf.handle + "/" + ent.dxf.handle
    assert row["source"]["edges"][0]["sweep_rad"] == pytest.approx(-4 * math.atan(0.5))
    assert row["runs"][0]["points"][0] == [6, 3]
    assert row["unused_end_bulge"] == 2
    from services.backend.app import route_plan

    assert route_plan.complete(layers)
    stale = deepcopy(layers)
    stale["annex"]["routes"]["paths"][0]["runs"][0]["points"].reverse()
    assert not route_plan.complete(stale)


def test_line_z_check_uses_the_registered_unit_and_rejects_an_actual_slope():
    d = ezdxf.new()
    for dz in (0.00007, 2.5):
        d.modelspace().add_line(
            (10, 90, dz), (1000, 90, 0), dxfattribs={"layer": "계획-동선"}
        )
    q = plan(d, [0.001, 0, 0, 0, 0.001, 0, 0, 0, 1])["annex"]["routes"]
    assert len(q["paths"]) == len(q["held"]) == 1
    assert q["paths"][0]["length_m"] == pytest.approx(0.99)


@pytest.mark.parametrize("sense", [1, -1])
def test_partial_ellipse_keeps_wcs_center_signed_span_and_target(sense):
    doc = ezdxf.new()
    doc.modelspace().add_ellipse(
        (3, 4),
        major_axis=(2, 0),
        ratio=0.5,
        start_param=1.5 * math.pi,
        end_param=0.5 * math.pi,
        dxfattribs={"layer": "계획", "extrusion": (0, 0, sense)},
    )
    (row,) = plan(doc, [-1, 0, 13, 0, 1, 5, 0, 0, 1])["annex"]["routes"]["paths"]
    (e,) = row["source"]["edges"]
    assert not row["source"]["closed"] and not row["source"]["issues"]
    assert e["sweep_rad"] == pytest.approx(-sense * math.pi)
    assert e["center"] == pytest.approx([10, 9])
    assert e["start"] == pytest.approx([10, 9 - sense])
    assert e["end"] == pytest.approx([10, 9 + sense])
    assert min(p[0] for p in row["runs"][0]["points"]) == pytest.approx(8, abs=0.00005)


def test_short_route_remains_addressable_next_to_a_long_path():
    from services.backend.app import detail_routes
    from services.backend.app.detail_mesh import Document

    doc = ezdxf.new()
    short = doc.modelspace().add_lwpolyline(
        [(55, 4), (55 + 1e-7, 4), (55, 11)], dxfattribs={"layer": "road"}
    )
    doc.modelspace().add_line((1, 2), (2, 4), dxfattribs={"layer": "road"})
    overlay = plan(doc)["annex"]["routes"]
    out = Document("route", (0, 0), {"site": {}})
    detail_routes.issue(out, overlay, detail_routes.ExteriorIndex(None))
    entries = [
        r
        for mesh in out.doc["meshes"]
        for p in mesh["primitives"]
        for r in p["extras"]["runs"]
        if r["id"] == "base/" + short.dxf.handle
    ]
    assert sorted((e["slot"], e["count"]) for e in entries) == [(0, 2), (1, 2)]
