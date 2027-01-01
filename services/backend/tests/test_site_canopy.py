"""Independent primitive symbols with arbitrary dimensions and bearings."""

import math

import ezdxf
import pytest

from services.backend.app.site_facilities import read_plan
from services.backend.app.site_ink import PlanReview
from services.backend.app.store import checked

UNIT = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def quad(rotation=0, centre=(0, 0), length=6, span=3):
    c = math.cos(math.radians(rotation))
    s = math.sin(math.radians(rotation))
    return [
        (centre[0] + u * c - v * s, centre[1] + u * s + v * c)
        for u, v in [(0, 0), (length, 0), (length, span), (0, span)]
    ]


def study(base, labels=None, matrix=UNIT):
    result = read_plan(
        base, labels or ezdxf.new(), matrix, [], evidence=PlanReview(matrix)
    )
    return [checked("SiteFixture", q) for q in result["fixtures"]]


def test_rotated_definition_with_two_touching_placements_and_one_in_detail():
    base, sheet = ezdxf.new(), ezdxf.new()
    block = base.blocks.new("Pergola-timber", base_point=(15, 9))
    ring = quad(-31, (15, 9))
    boundary = block.add_lwpolyline(ring, close=True)
    block.add_line(ring[0], ring[2])
    for x in (4, 8.5, 17):
        base.modelspace().add_blockref(
            block.name,
            (x, 2),
            dxfattribs={"xscale": 0.75, "yscale": 0.75, "rotation": 31},
        )
    sheet.modelspace().add_lwpolyline(
        quad(0, (16, 1), 8, 6), close=True, dxfattribs={"layer": "상세-bound"}
    )
    items = study(base, sheet)
    assert [i["inside_detail"] for i in items] == [False, False, True]
    for f in items:
        assert (f["width_m"], f["depth_m"], f["angle_deg"]) == pytest.approx(
            (4.5, 2.25, 0)
        )
        roof = f["canopy"]
        assert roof["frame"]["handle"] == boundary.dxf.handle
        assert roof["frame"]["corners"] == f["lines"][0][:4]
        assert roof["display"] == "assumed"
    assert items[0]["xy"] == pytest.approx((6.25, 3.125))
    assert items[0]["xy"][0] + 2.25 == pytest.approx(items[1]["xy"][0] - 2.25)


@pytest.mark.parametrize("sx", [-2, 2])
def test_nested_plan_and_signed_nonuniform_scale(sx):
    doc = ezdxf.new()
    inner = doc.blocks.new("frame", base_point=(3, 2))
    inner.add_lwpolyline(quad(90, (3, 2)), close=True)
    outer = doc.blocks.new("Pergola-kit", base_point=(2, 1))
    inst = outer.add_blockref("frame", (2, 1))
    top = doc.modelspace().add_blockref(
        outer.name, (4, 10), dxfattribs={"xscale": sx, "yscale": 3, "rotation": 18}
    )
    (f,) = study(doc, matrix=[0, -1, 3, 1, 0, 5, 0, 0, 1])
    assert f["path"] == top.dxf.handle
    assert f["origin"] == [-7, 9]
    assert f["reflected"] == (sx < 0)
    assert (f["width_m"], f["depth_m"], f["angle_deg"]) == pytest.approx((18, 6, -162))
    assert f["canopy"]["frame"]["chain"][0]["handle"] == inst.dxf.handle


@pytest.mark.parametrize(
    "issue", ["open", "duplicate", "skew", "curved", "loose", "tilt"]
)
def test_no_silent_box_for_unsupported_or_ambiguous_footprint(issue):
    doc = ezdxf.new()
    block = doc.blocks.new("Pergola-candidate")
    ring = quad(-23)
    edge = block.add_lwpolyline(ring, close=issue != "open")
    if issue == "duplicate":
        block.add_lwpolyline(ring, close=True)
    elif issue == "curved":
        edge[0] = (*ring[0], 0, 0, 0.000001)
    elif issue == "loose":
        block.add_line((1, 1), (34, 13))
    doc.modelspace().add_blockref(
        block.name,
        (1, 1),
        dxfattribs={
            "yscale": 2 if issue == "skew" else 1,
            "extrusion": (0, 1, 1) if issue == "tilt" else (0, 0, 1),
        },
    )
    (f,) = study(doc)
    assert f["canopy"]["display"] == "withheld"
    assert f["canopy"]["reason"] and "frame" not in f["canopy"]
    assert f["lines"]


def test_anonymous_reuse_requires_tip_inside_placed_contour_and_distinguishes_paper():
    base, sheet = ezdxf.new(), ezdxf.new()
    block = base.blocks.new("Anon")
    ring = quad(-31)
    block.add_lwpolyline(ring, close=True)
    first, second = [
        base.modelspace().add_blockref(
            "Anon", (x, 0), dxfattribs={"rotation": 31, "layer": "시설"}
        )
        for x in (0, 10)
    ]
    m = sheet.modelspace()
    lead = m.add_leader([(4, 1), (4, 7), (7, 7)])
    source = m.add_text("Pergola", height=1).set_placement((7, 7))
    note = m.add_text("material pending", height=1).set_placement((7, 5.5))
    paper = sheet.layout()
    paper.add_text("Pergola", height=1).set_placement((8, 0))
    cell = paper.add_text("1", height=1).set_placement((16, 0))
    f, g = study(base, sheet)
    assert f["path"] == first.dxf.handle and g["path"] == second.dxf.handle
    assert (
        f["canopy"]["leaders"]
        == g["canopy"]["leaders"]
        == [
            {
                "path": f["path"],
                "leader": lead.dxf.handle,
                "tip": [4, 1],
                "label": source.dxf.handle,
                "text": "Pergola",
                "note": note.dxf.handle,
                "note_text": "material pending",
            }
        ]
    )
    assert g["canopy"]["schedule"][0]["cell"] == cell.dxf.handle
    # This point lies inside the rotation of the inflated box only.
    m.delete_entity(lead)
    m.add_leader([(2, 3.4), (4, 7), (7, 7)])
    assert all(x["kind"] == "other" for x in study(base, sheet))


def test_member_projection_is_the_placed_outline_not_an_axis_aligned_box():
    from shapely import MultiPoint, Polygon, union_all

    from services.backend.app.detail_glb import glb
    from services.backend.tests.test_detail_glb import Inspection, package

    base, sheet = ezdxf.new(), ezdxf.new()
    ring = quad(-19, (7, 4))
    b = base.blocks.new("Pergola", base_point=(7, 4))
    b.add_lwpolyline(ring, close=True)
    m = base.modelspace()
    for u in (0, 6, 14):
        m.add_blockref(b.name, (u, 0), dxfattribs={"rotation": 19})
    m.add_blockref(b.name, (6, 7), dxfattribs={"rotation": 43, "xscale": -1})
    m.add_blockref(b.name, (0, 12), dxfattribs={"yscale": 2})
    sheet.modelspace().add_lwpolyline(
        quad(0, (13, -1), 10, 6), close=True, dxfattribs={"layer": "상세-bound"}
    )
    rows = study(base, sheet)
    assert rows[2]["inside_detail"]
    assert rows[-1]["canopy"]["display"] == "withheld"
    snap, facade = package()
    snap["detail_manifest"]["site_sha256"] = "pin"
    site = {
        "scene_revision_id": "scene-1",
        "drawings": [],
        "matrix": UNIT,
        "calibration_id": "verified",
        "layers": {"trees": [], "fixtures": rows, "areas": [], "lines": []},
    }
    model = Inspection(glb(snap, facade, site))
    placed = {e["path"]: v for e, kind, v, uv in model.pieces() if kind == "pergola"}
    assert set(placed) == {row["path"] for row in rows[:-1]}
    tops = []
    for source in rows[:-1]:
        faces = placed[source["path"]]
        top = faces[:, :, 2].max()
        assert top == pytest.approx(2.58)
        outline = Polygon(source["lines"][0])
        assert (
            MultiPoint(faces[:, :, :2].reshape(-1, 2)).convex_hull.hausdorff_distance(
                outline
            )
            < 1e-5
        )
        tops.append(
            union_all(
                [Polygon(t[:, :2]) for t in faces if max(abs(t[:, 2] - top)) < 1e-6]
            )
        )
        assert 0 < tops[-1].area < outline.area
        assert tops[-1].convex_hull.boundary.hausdorff_distance(outline.boundary) < 1e-5
    assert (
        tops[0].intersection(tops[1]).area < 1e-6 and tops[0].distance(tops[1]) < 1e-6
    )


@pytest.mark.parametrize("problem", ["far", "same_distance", "alignment"])
def test_unrelated_leader_caption_cannot_classify_anonymous_symbols(problem):
    from ezdxf.enums import TextEntityAlignment

    base, sheet = ezdxf.new(), ezdxf.new()
    b = base.blocks.new("NameX")
    b.add_lwpolyline(quad(), close=True)
    base.modelspace().add_blockref(b.name, (0, 0), dxfattribs={"layer": "시설"})
    m = sheet.modelspace()
    m.add_leader([(1, 1), (7, 1)])
    t = m.add_text("Pergola A", height=1)
    if problem == "alignment":
        t.set_placement((67, 19), align=TextEntityAlignment.RIGHT)
        t.dxf.insert = (7, 1)
    elif problem == "same_distance":
        t.set_placement((7, 1))
        m.add_text("Pergola B", height=1).set_placement((7, 1))
    else:
        t.set_placement((67, 19))
    (fixture,) = study(base, sheet)
    assert fixture["kind"] == "other" and "canopy" not in fixture


def test_incomplete_child_cannot_be_used_as_an_enclosing_measurement():
    doc = ezdxf.new()
    b = doc.blocks.new("Pergola")
    b.add_lwpolyline(quad(), close=True)
    b.add_blockref("not-supplied", (1, 2))
    doc.modelspace().add_blockref(b.name, (2, 3))
    (fixture,) = study(doc)
    assert fixture["canopy"]["display"] == "withheld"
