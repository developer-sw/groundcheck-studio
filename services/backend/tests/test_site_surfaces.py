"""Small CAD fragments in an arbitrary frame. Compare analytical area to real issued vertices."""

import math
from copy import deepcopy

import ezdxf
import numpy as np
import pytest
import shapely as sh

from services.backend.app.annex_plan import Collector
from services.backend.app.detail_ground import add_ground
from services.backend.app.detail_mesh import Document
from services.backend.app.site_facilities import read_plan
from services.backend.app.store import checked

FRAME = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def measure(drawing, matrix=FRAME, sheet=None):
    collector = Collector(matrix)
    layers = read_plan(drawing, sheet or ezdxf.new(), matrix, [], annex=collector)
    layers["annex"] = checked("AnnexPlan", collector.result([]))
    return layers


def parcel():
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline(
        [(-14, -9), (14, -9), (14, 17), (-14, 17)],
        close=True,
        dxfattribs={"layer": "구역계"},
    )
    return doc


def segment(doc):
    ent = doc.modelspace().add_hatch(dxfattribs={"layer": "Exterior-Pave"})
    ent.set_pattern_fill("ANSI31", scale=0.35)
    edge = ent.paths.add_edge_path()
    edge.add_arc((0, 1), 7, 0, 180, ccw=False)
    edge.add_line((7, 1), (-7 + 1e-12, 1))
    return ent


def test_registered_face_retains_clockwise_arc_without_using_sample_area():
    doc = parcel()
    handle = segment(doc).dxf.handle
    layers = measure(doc)
    adopted = next(a for a in layers["areas"] if a["path"] == handle)
    exact = math.pi * 49 / 2
    assert adopted["area_m2"] == pytest.approx(exact, abs=1e-10)
    assert not adopted["repaired"]
    (surface,) = layers["annex"]["surfaces"]["faces"]
    assert surface["path"] == handle
    assert surface["rings"][0]["edges"][0]["sweep_rad"] == pytest.approx(-math.pi)
    assert surface["area_m2"] == adopted["area_m2"]
    assert exact - adopted["display_m2"] > 0.001
    assert 0 < exact - surface["mesh_m2"] < 0.001
    assert surface["strokes"]
    assert surface["height_m"] is None


def test_ground_file_carries_a_separate_addressable_mesh_not_just_an_atlas():
    doc = parcel()
    handle = segment(doc).dxf.handle
    layers = measure(doc)
    out = Document("sample", (0, 0), {})
    add_ground(out, layers)
    (cap,) = [
        n for n in out.doc["nodes"] if n["extras"].get("site_id") == "base/" + handle
    ]
    assert cap["extras"]["height_m"] is None
    mesh = out.doc["meshes"][cap["mesh"]]
    assert {p.get("mode", 4) for p in mesh["primitives"]} == {1, 4}


def _accessor(doc, index):
    a = doc.doc["accessors"][index]
    view = doc.doc["bufferViews"][a["bufferView"]]
    dtype = {5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]]
    return np.frombuffer(
        doc.data,
        offset=view["byteOffset"],
        count=view["byteLength"] // np.dtype(dtype).itemsize,
        dtype=dtype,
    )


def _triangles(out, kind):
    (node,) = [item for item in out.doc["nodes"] if item["extras"]["kind"] == kind]
    (prim,) = [
        p
        for p in out.doc["meshes"][node["mesh"]]["primitives"]
        if p.get("mode", 4) == 4
    ]
    pts = (
        _accessor(out, prim["attributes"]["POSITION"]).reshape(-1, 3)
        + node["translation"]
    )
    assert (pts[:, 1] == 0).all()
    xy = np.column_stack((pts[:, 0] + out.origin[0], out.origin[1] - pts[:, 2]))
    return sh.polygons(xy[_accessor(out, prim["indices"]).reshape(-1, 3)])


@pytest.mark.parametrize("reflected", [False, True])
def test_hole_is_ground_and_not_water_even_in_a_reflected_frame(reflected):
    doc = parcel()
    hatch = doc.modelspace().add_hatch(dxfattribs={"layer": "수경-검토"})
    hatch.paths.add_polyline_path([(1, 1), (5, 1), (5, 6), (1, 6)], is_closed=True)
    hatch.paths.add_polyline_path([(2, 2), (3, 2), (3, 4), (2, 4)], is_closed=True)
    sign = -1 if reflected else 1
    m = [0, -1, 37, sign, 0, -4, 0, 0, 1]
    result = measure(doc, m)
    (face,) = result["annex"]["surfaces"]["faces"]
    assert len(face["polygons"][0]) == 2
    out = Document("fresh", (3, -8), {})
    add_ground(out, result)
    cap = _triangles(out, "surface")
    actual = sh.union_all(cap)
    ground = sh.union_all(_triangles(out, "ground"))
    inside = sh.Point(34, sign * 2.5 - 4)
    assert actual.area == pytest.approx(18)
    assert sh.area(cap).sum() == pytest.approx(actual.area)
    assert not actual.covers(inside) and ground.contains(inside)
    assert actual.intersection(ground).area == 0
    assert actual.union(ground).area == pytest.approx(28 * 26)


def test_partial_shared_edge_keeps_both_sources_but_issues_one_stroke():
    doc = parcel()
    for vertices in [
        [(0, 0), (4, 0), (4, 2), (0, 2)],
        [(4, 0.5), (5, 0.5), (5, 1.5), (4, 1.5)],
    ]:
        doc.modelspace().add_hatch(
            dxfattribs={"layer": "포장"}
        ).paths.add_polyline_path(vertices, is_closed=True)
    result = measure(doc)
    a, b = result["annex"]["surfaces"]["faces"]
    (span,) = [s for s in b["outlines"] if s.get("shared")]
    assert span["shared"] == "base/" + a["path"]
    assert math.dist(*span["points"]) == pytest.approx(1)
    assert a["mesh_m2"] + b["mesh_m2"] == pytest.approx(9)


def test_partial_replies_rejected_before_cache_and_reader_recovers(monkeypatch):
    import hashlib

    from services.backend.app import site_review, site_surfaces
    from services.backend.app.store import Problem

    drawing = parcel()
    segment(drawing)
    good = {
        **measure(drawing),
        "trees": [],
        "tree_notes": [],
        "schedule": [],
        "differences": [],
        "ground_notes": [],
    }
    attempts = []
    for key in ["faces", "held", "content_sha256", "edition"]:
        data = deepcopy(good)
        del data["annex"]["surfaces"][key]
        attempts.append(data)
    for field, value in [("height_m", 0), ("area_m2", 13)]:
        data = deepcopy(good)
        q = data["annex"]["surfaces"]
        q["faces"][0][field] = value
        data["annex"]["surfaces"] = site_surfaces.finish(q)
        attempts.append(data)
    data = deepcopy(good)
    data["annex"]["surfaces"]["faces"][0]["rings"][0]["edges"][0]["sweep_rad"] *= -1
    attempts.append(data)
    replies = iter([*attempts, good])
    files = tuple(
        (k, hashlib.sha256(k.encode()).hexdigest(), k) for k in site_review.ROLES
    )
    monkeypatch.setattr(
        site_review.source_objects, "get_blob", lambda key: key.encode()
    )
    monkeypatch.setattr(
        site_review.import_jobs, "parse_isolated", lambda *args: next(replies)
    )
    args = ("surface-compatibility", files, tuple(FRAME))
    for _ in attempts:
        with pytest.raises(Problem) as error:
            site_review._layers(*args)
        assert (error.value.status, error.value.code) == (503, "SITE_PLAN_VERSION")
    for _ in range(2):
        assert (
            site_review._layers(*args)["annex"]["surfaces"] == good["annex"]["surfaces"]
        )


def test_overlapping_faces_hold_both_even_if_the_first_has_valid_ink():
    doc = parcel()
    for i in range(2):
        hatch = doc.modelspace().add_hatch(dxfattribs={"layer": "pave"})
        hatch.paths.add_polyline_path(
            [(i, 0), (i + 4, 0), (i + 4, 2), (i, 2)], is_closed=True
        )
    review = measure(doc)["annex"]["surfaces"]
    assert not review["faces"] and len(review["held"]) == 2


def test_water_uses_analytic_leader_not_display_chord_or_an_adjacent_cell():
    from services.backend.app.street_match import _water

    doc = parcel()
    ent = segment(doc)
    ent.dxf.layer = "수경"
    ent2 = doc.modelspace().add_hatch(dxfattribs={"layer": "수경"})
    ent2.paths.add_polyline_path([(9, 0), (12, 0), (12, 4), (9, 4)], is_closed=True)
    rows = measure(doc)["areas"]
    area = next(q for q in rows if q["path"] == ent.dxf.handle)
    mid = max(
        (
            np.mean([x, y], axis=0)
            for x, y in zip(area["polygons"][0][0], area["polygons"][0][0][1:])
        ),
        key=lambda p: p[1],
    )
    direction = mid - [0, 1]
    point = direction / np.linalg.norm(direction) * (7 - 0.000001) + [0, 1]
    assert not sh.Polygon(area["polygons"][0][0]).contains(sh.Point(point))
    row = {"facilities": []}
    _water(row, rows, [{"tip": point.tolist()}, {"tip": [12, 0]}])
    assert [r["path"] for r in row["facilities"]] == [ent.dxf.handle]


def test_tangent_cap_frontend_indices_match_issued_triangle_set_and_cutout():
    # An independent long, concave ring with a very short collinear edge.
    # Topology checks operate on the Float32 coordinates seen by both readers.
    doc = parcel()
    h = doc.modelspace().add_hatch(dxfattribs={"layer": "Pave"})
    h.paths.add_polyline_path(
        [
            (0, 0),
            (9, 0),
            (9, 7),
            (3.2, 7),
            (3.2, 3),
            (3.2, 2.9999998),
            (3, 3),
            (3, 7),
            (0, 7),
        ],
        is_closed=True,
    )
    h.paths.add_polyline_path([(1, 1), (2, 1), (2, 2), (1, 2)], is_closed=True)
    layer = measure(doc)
    out = Document("mesh", (0, 0), {})
    add_ground(out, layer)
    (face,) = layer["annex"]["surfaces"]["faces"]
    g = face["grid"]
    pts = np.asarray(g["xy"], dtype="<f4").astype("f8") + g["origin"]
    draw = sh.polygons(pts[np.asarray(g["triangles"])])
    issued = _triangles(out, "surface")
    assert sh.coverage_is_valid(draw) and sh.is_ccw(sh.get_exterior_ring(draw)).all()
    assert sh.equals(draw, issued).all()
    shape = sh.union_all(issued)
    assert shape.area == pytest.approx(61.2, abs=1e-6)
    assert not shape.contains(sh.Point(1.2, 1.2))
    assert not shape.contains(sh.Point(3.1, 4))


def test_common_grid_refuses_a_closed_hole_collapsed_by_transfer():
    from services.backend.app.surface_grid import encode

    outer = [(95, 0), (105, 0), (105, 5), (95, 5), (95, 0)]
    inner = [(101, 1), (101 + 1e-7, 1), (101 + 1e-7, 2), (101, 2), (101, 1)]
    assert sh.Polygon(outer, [inner]).is_valid
    with pytest.raises(ValueError, match="경계"):
        encode([[outer, inner]], [0, 0])
