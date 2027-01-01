"""Small, freely constructed CAD primitives for entrance evidence."""

import math
from itertools import pairwise

import ezdxf
import pytest

from services.backend.app.annex_plan import Collector
from services.backend.app.store import checked


def scan(doc, green=()):
    collector = Collector([1, 0, 0, 0, 1, 0, 0, 0, 1])
    collector.read("base", doc)
    collector.read("facility", doc)
    return checked("AnnexPlan", collector.result(green))


def by_path(doc):
    return {s["path"]: s for s in scan(doc)["items"]}


def rectangle(m, lo, hi, layer="CON"):
    a, b = lo
    c, d = hi
    return m.add_lwpolyline(
        [lo, (c, b), hi, (a, d)], close=True, dxfattribs={"layer": layer}
    )


def test_free_guard_label_is_not_a_facility_assignment_or_a_green_name():
    doc = ezdxf.new()
    m = doc.modelspace()
    rect = rectangle(m, (2, 2), (6, 6))
    inset = rectangle(m, (2.2, 2.2), (5.8, 5.8), "ELE")
    slash = m.add_line((2.2, 2.2), (5.8, 5.8))
    text = m.add_text(
        "경비실",
        height=0.4,
        dxfattribs={"insert": (4, 7), "halign": 4, "align_point": (5, 7.2)},
    )
    verts = [[1, 6.1], [7, 6.1], [7, 9], [1, 9], [1, 6.1]]
    area = {
        "path": "lot",
        "drawing": "green",
        "source": {
            "edges": [
                {"kind": "line", "start": a, "end": b} for a, b in pairwise(verts)
            ]
        },
    }
    items = {v["path"]: v for v in scan(doc, [area])["items"]}
    note = items[text.dxf.handle]
    assert note["label"]["extent"][1] == pytest.approx([6, 7])
    assert items[rect.dxf.handle]["category"] == "enclosure"
    assert "경비실" not in items[rect.dxf.handle]["title"]
    assert "green/lot" in [r["target"] for r in note["links"]]
    assert "base/" + rect.dxf.handle in [r["target"] for r in note["links"]]
    assert items[slash.dxf.handle]["category"] == "diagonal"
    assert items[inset.dxf.handle]["area_m2"] == pytest.approx(3.6**2)
    assert not any("height_m" in v or "assigned" in v for v in items.values())


def test_remote_nested_insert_keeps_each_mirrored_occurrence_and_signed_arc():
    doc = ezdxf.new()
    model = doc.modelspace()
    rectangle(model, (0, 0), (4, 4))
    model.add_text("guard house", height=0.4).set_placement((0, 5))
    target = model.add_line((1, -2), (5, -2), dxfattribs={"layer": "접근"})
    top = doc.blocks.new("parent", base_point=(1, 1))
    child = doc.blocks.new("inner", base_point=(12, 6))
    arc = child.add_arc((12, 6), 0.4, 25, 95)
    start = top.add_line((303, 100), (302, 99), dxfattribs={"layer": "신호등"})
    first, second = [
        top.add_blockref(
            "inner",
            (303, 100),
            dxfattribs={"layer": "시설", "xscale": -2, "yscale": 2, "rotation": 40},
        )
        for i in range(2)
    ]
    far = top.add_blockref("inner", (600, 400), dxfattribs={"layer": "시설"})
    ref = model.add_blockref("parent", (-301, -101))
    data = by_path(doc)
    path = lambda *es: "/".join(e.dxf.handle for e in es)
    assert path(target) in data and path(ref, start) in data
    assert path(ref, far, arc) not in data
    for insert in (first, second):
        item = data[path(ref, insert, arc)]
        assert item["source"]["edges"][0]["center"] == pytest.approx([1, -2])
        assert item["source"]["edges"][0]["sweep_rad"] == pytest.approx(
            -math.radians(70)
        )
        assert item["frame"] == path(ref, insert)


def test_independent_detail_is_not_a_building_and_keeps_tiny_and_coincident_paths():
    doc = ezdxf.new()
    block = doc.blocks.new("test", base_point=(8, 4))
    lines = [
        block.add_line((9, 4), (9, 5), dxfattribs={"layer": "가구"}) for _ in range(3)
    ]
    mini = block.add_line((8, 5), (8.000038, 5), dxfattribs={"layer": "WIN"})
    a = block.add_line((8, 7), (10, 7), dxfattribs={"layer": "FNSH"})
    b = block.add_line((10.8, 7), (12, 7), dxfattribs={"layer": "FNSH"})
    open_path = block.add_lwpolyline(
        [(9, 4), (9, 6), (8, 6)], dxfattribs={"layer": "문-창"}
    )
    ref = doc.modelspace().add_blockref(block.name, (8, 9), dxfattribs={"rotation": 90})
    data = by_path(doc)

    def row(e):
        return data[ref.dxf.handle + "/" + e.dxf.handle]

    assert len(data) == 7
    assert row(mini)["length_m"] == pytest.approx(0.000038, abs=1e-12)
    assert row(mini)["points"][0] == pytest.approx([7, 9])
    assert all(row(i)["points"][1] == pytest.approx([7, 10]) for i in lines)
    for i in lines:
        assert len([x for x in row(i)["links"] if "동일" in x["relation"]]) == 2
    assert any(
        r["target"].endswith("/" + b.dxf.handle)
        and r.get("distance_m") == pytest.approx(0.8)
        for r in row(a)["links"]
    )
    assert not row(open_path)["source"]["closed"]
    assert "area_m2" not in row(open_path)


def test_dn_is_a_repeat_pattern_with_direction_not_a_step_count():
    doc = ezdxf.new()
    model = doc.modelspace()
    text = model.add_text("DN", height=0.3).set_placement((-1, 0.5))
    strokes = [
        model.add_line((0.25 * j, 0), (0.25 * j, 1.4), dxfattribs={"layer": "pave"})
        for j in range(6)
    ]
    arrow = model.add_line((0, 0.7), (2, 0.7))
    mark = model.add_circle((0, 0.7), 0.09)
    other = model.add_line((20, 0), (20, 1.4), dxfattribs={"layer": "pave"})
    data = by_path(doc)
    assert other.dxf.handle not in data
    assert all(data[s.dxf.handle]["category"] == "repeat" for s in strokes)
    assert data[arrow.dxf.handle]["category"] == "direction"
    assert data[mark.dxf.handle]["source"]["closed"]
    assert data[mark.dxf.handle]["length_m"] == pytest.approx(2 * math.pi * 0.09)
    groups = data[text.dxf.handle]["runs"]
    assert [r["paths"] for r in groups] in (
        [[s.dxf.handle for s in strokes]],
        [[s.dxf.handle for s in reversed(strokes)]],
    )
    assert groups[0]["pitch_m"] == pytest.approx(0.25)
    assert not any("steps" in item or "rise_m" in item for item in data.values())


def test_paper_schedule_keeps_column_roles_separate_from_entrance_geometry():
    doc = ezdxf.new()
    paper = doc.layouts.new("표")
    for k, labels in enumerate(
        [
            ["기호", "시 설 명", "규격", "단위", "수량", "비고"],
            ["입", "단지입구표지판", "-", "식", "4", "감독관지정위치"],
            ["종", "단지종합안내판", "-", "식", "1", "단지입구"],
        ]
    ):
        for j, t in enumerate(labels):
            paper.add_text(t, height=0.6).set_placement((10 * j, 25 - 4 * k))
    doc.modelspace().add_text("입", height=0.3).set_placement((5, 6))
    result = scan(doc)
    assert not result["items"]
    assert len(result["schedule"]) == 2
    for row in result["schedule"]:
        assert row["layout"] == "표" and row["drawing"] == "facility"
        assert row["unit"]["text"] == "식"
        assert row["count"]["text"] == ("4" if row["symbol"]["text"] == "입" else "1")
        assert row["note"]["text"] in ("감독관지정위치", "단지입구")
        assert not row["placements"]


def test_hatch_keeps_original_line_endpoints_without_a_phantom_triangle():
    from services.backend.app.annex_ink import occurrence
    from services.backend.app.detail_annex import add_annex
    from services.backend.app.detail_mesh import Document

    # The last arc was computed through an independent path; the endpoints
    # differ by arithmetic noise and the same XY after float32 storage.
    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch()
    loop = hatch.paths.add_edge_path()
    loop.add_line((0, 0), (2, 0))
    loop.add_line((2, 0), (2, 1))
    loop.add_line((2, 1), (0, 1))
    loop.add_line((0, 1), (0, 5.0e-14))
    row = occurrence(hatch, [1, 0, 0, 0, 1, 0, 0, 0, 1], "hatch", "h")
    original = row["points"][-1]
    assert row["source"]["closed"] and original != row["points"][0]
    out = Document("independent", [0, 0], {})
    out.scene["extras"]["site"] = {}
    add_annex(out, {"items": [row]})
    primitives = out.doc["meshes"][0]["primitives"]
    face = next(x for x in primitives if x["extras"]["kind"] == "annex_hatch")
    assert out.doc["accessors"][face["indices"]]["count"] == 6
    assert row["points"][-1] == original and len(row["points"]) == 5
    assert primitives[-1]["extras"]["segments"][0]["count"] == 4


def test_single_strokes_keep_calibrated_width_without_becoming_closed_objects():
    from shapely.geometry import Polygon

    from services.backend.app.annex_ink import occurrence

    model = ezdxf.new().modelspace()
    # Mirrored, quarter-turned. Both a taper and an off-centre circular fan.
    m = [0, 0.025, 2, 0.025, 0, 7, 0, 0, 1]

    def placed(vertices, width=0):
        line = model.add_lwpolyline(vertices, dxfattribs={"const_width": width})
        return checked("AnnexItem", occurrence(line, m, "placed", "표기"))

    tip = placed([(0, 0, 24, 0), (48, 0)])
    assert tip["widths"] == [[24, 0], [0, 0]]
    assert tip["ribbon"]["ends_m"] == pytest.approx([0.6, 0])
    assert Polygon(tip["ribbon"]["ring"]).area == pytest.approx(0.36)
    assert tip["points"] == [[2, 7], [2, 8.2]]
    for width in [10, 80]:
        turn = placed([(40, 0, 0, 0, math.tan(math.pi / 8)), (0, 40)], width)
        ring = Polygon(turn["ribbon"]["ring"])
        assert ring.is_valid
        assert ring.area == pytest.approx(
            0.5 * math.pi * 0.025 * width, abs=ring.length * 5e-5
        )
        assert not turn["source"]["closed"]
        assert "area_m2" not in turn
    invalid = placed([(40, 0, 0, 0, math.tan(math.pi / 8)), (0, 40)], 90)
    assert "ribbon" not in invalid
    assert invalid["notes"] and invalid["length_m"] == pytest.approx(math.pi / 2)


def test_endpoint_at_a_guide_break_is_not_lost_to_nearest_guide():
    doc = ezdxf.new()
    m = doc.modelspace()
    rectangle(m, (0, 0), (4, 3))
    m.add_text("guard house", height=0.5).set_placement((1, 4))
    first = m.add_line((0, -1), (2, -1), dxfattribs={"layer": "접근"})
    second = m.add_line((2.000002, -1), (4, -1), dxfattribs={"layer": "접근"})
    away = m.add_line((2.05, -1), (4, -1.3), dxfattribs={"layer": "접근"})
    b = doc.blocks.new("signal", base_point=(5, 4))
    stroke = b.add_line((5, 4), (4.8, 4.2), dxfattribs={"layer": "signal"})
    ref = m.add_blockref("signal", (2, -1))
    rows = by_path(doc)
    path = ref.dxf.handle + "/" + stroke.dxf.handle
    child = rows[path]
    assert child["points"][0] == pytest.approx([2, -1])
    gaps = {r["target"]: r["distance_m"] for r in child["links"]}
    assert gaps["base/" + first.dxf.handle] == pytest.approx(0)
    assert gaps["base/" + second.dxf.handle] == pytest.approx(0.000002)
    assert "base/" + away.dxf.handle not in gaps
    assert any(r["target"] == "base/" + path for r in rows[second.dxf.handle]["links"])
