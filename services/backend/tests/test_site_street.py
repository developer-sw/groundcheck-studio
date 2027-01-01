"""Artificial, small plan fragments. No customer schedule or site is required."""

import hashlib
import math
from copy import deepcopy

import ezdxf
import pytest

from services.backend.app import site_review, site_street
from services.backend.app.annex_plan import Collector
from services.backend.app.detail_annex import _paint
from services.backend.app.detail_mesh import Document
from services.backend.app.detail_street import add_street
from services.backend.app.site_facilities import read_plan
from services.backend.app.store import Problem, checked

FRAME = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def label(sheet, tip, name):
    p = (tip[0] + 15, tip[1] + 2)
    sheet.modelspace().add_leader([tip, p])
    sheet.modelspace().add_text(name, height=0.25).set_placement(p)


def measure(base, sheet, matrix=FRAME, greens=()):
    collector = Collector(matrix)
    result = read_plan(base, sheet, matrix, [], annex=collector)
    result["annex"] = collector.result(greens)
    assert site_street.complete(result)
    return checked("StreetPlan", result["annex"]["street"])


def strip(gap=0.0):
    base, f = ezdxf.new(), ezdxf.new()
    m = base.modelspace()
    m.add_line((0, 1), (6, 1))
    m.add_line((1, 1), (1, 1.6))
    m.add_line((1, 1.6), (4, 1.6))
    m.add_line((4, 1.6), (4, 1 + gap))
    label(f, (2, 1.2), "Seat wall")
    return base, f


def test_strip_uses_only_domains_and_preserves_a_single_green_source():
    g = {
        "drawing": "green",
        "path": "H",
        "source": {"edges": [{"start": [1, 1]}]},
        "hatches": [{"handle": "Q"}],
    }
    p = measure(*strip(), greens=[g])
    (facility,) = p["features"]
    assert facility["width_m"] == pytest.approx(0.6)
    assert facility["area_m2"] == pytest.approx(1.8)
    assert facility["height_m"] is None
    assert facility["green"][0]["hatches"] == ["Q"]
    assert sum(len(row["remainder"]) for row in p["sources"]) == 2
    trimmed = next(r for r in p["sources"] if r["remainder"])
    assert trimmed["points"] == [[0, 1], [6, 1]]
    assert trimmed["remainder"] == [[[0, 1], [1, 1]], [[4, 1], [6, 1]]]
    held = measure(*strip(0.00005))
    assert held["features"] == [] and held["warnings"]


def sector(*, brace=True, stop=1.0):
    base, sheet = ezdxf.new(), ezdxf.new()
    d = base.modelspace()

    def point(r, a):
        return r * math.cos(a), r * math.sin(a)

    angles = [2.8, 3.27, 3.64]
    a, w, b = angles
    for r, start, end in [(8, b, a), (8, a - 0.1, b + 0.1), (10, a - 0.3, b + 0.3)]:
        d.add_lwpolyline(
            [(*point(r, start), math.tan((end - start) / 4)), (*point(r, end), 2.0)],
            format="xyb",
        )
    for t in angles:
        d.add_line(point(8 if t != b else 5, t), point(10 * stop, t))
    for i, j in [(a, w), (w, b)]:
        d.add_line(point(8, i), point(10, j))
        if brace:
            d.add_line(point(8, j), point(10, i))
    label(sheet, point(9, 3.1), "Pergola Q")
    return base, sheet


def test_nonuniform_bays_reverse_wrap_trim_braces_and_gltf():
    p = measure(*sector())
    (item,) = p["features"]
    a, b = item["parts"]
    assert a["area_m2"] == pytest.approx(0.47 * 18)
    assert b["area_m2"] == pytest.approx(0.37 * 18)
    assert item["tip_part"] == 0 and len(item["coincident"]) == 1
    assert b["angles_rad"] == pytest.approx([3.27, 3.64])
    assert len(b["braces"]) == 2
    assert len(b["edges"]) == 4
    assert sum(x.get("unused_end_bulge") == 2 for x in p["sources"]) == 3
    assert all(len(r["source"]["edges"]) == 1 for r in p["sources"])
    assert sum(len(x["remainder"]) for x in p["sources"]) == 5
    doc = Document("test", [0, 0], {})
    add_street(doc, p, _paint)
    (node,) = [
        n for n in doc.doc["nodes"] if n.get("extras", {}).get("kind") == "street"
    ]
    primitives = doc.doc["meshes"][node["mesh"]]["primitives"]
    assert [
        q["extras"]["part"] for q in primitives if q["extras"]["kind"] == "street_face"
    ] == [0, 1]
    assert sum(len(q["extras"]["runs"]) for q in primitives if q.get("mode") == 1) == 11
    assert doc.encode()[:4] == b"glTF"


def test_missing_rib_or_brace_does_not_make_a_solid_or_use_an_unused_bulge():
    for case in [sector(stop=0.99), sector(brace=False)]:
        p = measure(*case)
        assert p["features"] == [] and p["warnings"]


def test_adjacent_approach_owns_full_ink_but_not_the_canopy_faces():
    plan = measure(*sector())
    outer = plan["features"][0]["parts"][0]["edges"][1]["handle"]
    doc = Document("shared", [0, 0], {})
    add_street(doc, plan, _paint, {outer})
    (node,) = [
        n for n in doc.doc["nodes"] if n.get("extras", {}).get("kind") == "street"
    ]
    meshes = doc.doc["meshes"][node["mesh"]]["primitives"]
    shared = [{"role": "edges", "slot": 1, "target": "base/" + outer}]
    assert sum(q["extras"]["kind"] == "street_face" for q in meshes) == 2
    for primitive in meshes:
        tag = primitive["extras"]
        assert tag["shared_ink"] == shared
        for run in tag.get("runs", []):
            assert (run["role"], run["slot"]) != ("edges", 1)


def test_repeated_arrow_and_conflicting_plan_layers_do_not_double_count():
    base, sheet = strip()
    label(sheet, (3, 1.3), "Seat wall")
    plan = measure(base, sheet)
    assert len(plan["features"]) == 1 and plan["warnings"]
    for e in list(base.modelspace()):
        base.modelspace().add_line(e.dxf.start, e.dxf.end, dxfattribs={"layer": "copy"})
    plan = measure(base, sheet)
    assert not plan["features"] and plan["warnings"]


def test_paper_quantity_is_column_aligned_not_nearest_digit_or_installation():
    base, f = strip()
    l = f.layouts.new("Sheet")
    for x in (1, 9, 17, 25, 33, 41):
        l.add_lwpolyline([(x, 2), (x, 14)])
    for y in (2, 6, 10, 14):
        l.add_line((1, y), (41, y))
    for y, row in [
        (12, ["기호", "시설명", "규격", "단위", "수량"]),
        (8, ["", "Seat wall", "7", "m", "-"]),
        (4, ["", "테이블", "20", "set", "4"]),
    ]:
        for x, txt in zip((2, 10, 18, 26, 34), row, strict=True):
            if txt:
                l.add_text(txt, height=1).set_placement((x, y))
    key = f.blocks.new("Seat key")
    key.add_line((0, 0), (0.5, 0))
    l.add_blockref(key.name, (4, 8))
    plan = measure(base, f)
    (book,) = plan["books"]
    wall, table = book["rows"]
    assert wall["quantity"] is None and wall["count"]["text"] == "-"
    assert len(wall["legends"][0]["strokes"]) == 1 and len(wall["facilities"]) == 1
    assert table["quantity"] == 4 and not table["facilities"]
    assert len(plan["features"]) == 1


def test_partial_street_rejected_before_cache(monkeypatch):
    collector = Collector(FRAME)
    scene = read_plan(*strip(), FRAME, [], annex=collector)
    data = {
        **scene,
        "trees": [],
        "tree_notes": [],
        "schedule": [],
        "differences": [],
        "ground_notes": [],
        "annex": collector.result([]),
    }
    inputs = []
    for field in ["sources", "features", "content_sha256"]:
        cut = deepcopy(data)
        del cut["annex"]["street"][field]
        inputs.append(cut)
    changed = deepcopy(data)
    changed["annex"]["street"]["features"][0]["height_m"] = 0
    inputs.append(changed)
    # Even a structurally valid string and recomputed checksum cannot
    # substitute for the reader edition supported by this process.
    other = deepcopy(data)
    street = other["annex"]["street"]
    street["edition"] = "unsupported"
    street["content_sha256"] = site_street._digest(street)
    inputs.append(other)
    inputs.append(data)
    replies = iter(inputs)
    files = tuple(
        (r, hashlib.sha256(r.encode()).hexdigest(), r) for r in site_review.ROLES
    )
    monkeypatch.setattr(
        site_review.source_objects, "get_blob", lambda key: key.encode()
    )
    monkeypatch.setattr(
        site_review.import_jobs, "parse_isolated", lambda *a: next(replies)
    )
    key = ("temporary-incomplete-street", files, tuple(FRAME))
    for _ in inputs[:-1]:
        with pytest.raises(Problem) as bad:
            site_review._layers(*key)
        assert (bad.value.status, bad.value.code) == (503, "SITE_PLAN_VERSION")
    for _ in range(2):
        assert site_review._layers(*key)["annex"] == data["annex"]
