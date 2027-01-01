"""Off-footprint placement, curved evidence and revision-bound access."""

import math
from itertools import pairwise

import ezdxf
import pytest

from services.backend.tests import test_export_detail_lifecycle
from services.backend.tests.test_collaboration_exports import ok
from services.backend.tests.test_export_detail_lifecycle import bind_drawings
from services.backend.tests.test_import_flow import branch_info
from services.backend.tests.test_landscape_links import address, scope

site = test_export_detail_lifecycle.site
METRIC = (0.001, 0, 0, 0, 0.001, 0, 0, 0, 1)


def test_nested_grid_outside_support_survives_ocs_and_signed_scale():
    from services.backend.app.adapters.exterior_plan import inspect_sheet
    from services.backend.app.exterior_evidence import associate

    doc = ezdxf.new()
    grid = doc.blocks.new("marker", base_point=(4, 2))
    grid.add_lwpolyline(
        [(4, 2), (204, 2), (204, 202), (4, 202)],
        dxfattribs={"layer": "tactile dots"},
        close=True,
    )
    dots = [
        grid.add_circle((x, y), 13, dxfattribs={"layer": "tactile dots"})
        for y in (52, 152)
        for x in (54, 154)
    ]
    parent = doc.blocks.new("landing")
    parent.add_blockref(grid.name, (0, 0))
    parent.add_blockref(
        grid.name, (0, 0), dxfattribs={"extrusion": (0, 0, -1), "yscale": -1}
    )
    parent.add_blockref(grid.name, (0, 0), dxfattribs={"xscale": -1})
    doc.modelspace().add_blockref(parent.name, (1450, 500), dxfattribs={"rotation": 90})
    raw = inspect_sheet(doc, METRIC)
    result = associate(raw, {}, [footprint()])
    tiles = result["tiles"]
    assert len(tiles) == len({x["id"] for x in tiles}) == 3
    for tile in tiles:
        assert len(tile["chain"]) == 2
        assert tile["placement"] == pytest.approx([1.45, 0.5])
        assert tile["relations"][0]["entity_id"] == "house"
        assert tile["relations"][0]["distance_m"] > 0
        assert [d["handle"] for d in tile["dots"]] == [d.dxf.handle for d in dots]
        assert tile["dots"][0]["radius_m"] == pytest.approx(0.013)
    assert tiles[0]["dots"][0]["center"] == pytest.approx([1.4, 0.55])
    assert tiles[1]["dots"][0]["center"] == pytest.approx([1.5, 0.45])
    assert tiles[2]["dots"][0]["center"] == pytest.approx([1.4, 0.45])
    assert tiles[1]["chain"][-1]["extrusion"][-1] == -1
    assert tiles[2]["chain"][-1]["scale"][0] == -1
    assert not associate(raw, {}, [footprint(20)])["tiles"]


def footprint(dx=0):
    ring = [[dx, 0], [dx + 1, 0], [dx + 1, 1], [dx, 1], [dx, 0]]
    return {
        "entity_id": "house",
        "kind": "building",
        "geometry": {"type": "polygon", "rings": [ring]},
    }


def test_finite_arc_matches_a_reverse_green_sub_arc_only():
    from services.backend.app.adapters.exterior_plan import inspect_sheet
    from services.backend.app.exterior_geometry import curve, flatten, overlaps

    doc = ezdxf.new()
    m = doc.modelspace()
    m.add_arc((0, 0), 2500, 270, 360)
    m.add_lwpolyline(
        [
            (2500, 0, -math.tan(math.pi / 16)),
            (2500 / math.sqrt(2), -2500 / math.sqrt(2), 0),
        ],
        format="xyb",
    )
    m.add_arc((0, 0), 2500, 10, 15)
    m.add_lwpolyline([(200, 0, 1), (300, 0, 1)], format="xyb", close=True)
    arc, part, other, loop = inspect_sheet(doc, METRIC)["paths"]
    edge = arc["edges"][0]
    (segment,) = overlaps(edge, part["edges"][0])
    assert segment["reversed"]
    assert (segment["green_from"], segment["green_to"]) == pytest.approx((1, 0))
    assert segment["length_m"] == pytest.approx(math.pi * 2.5 / 4)
    assert not overlaps(edge, other["edges"][0])
    full = curve([1, 0], [1, 0], [0, 0], 2 * math.pi)
    crossed = curve([0, 1], [0, -1], [0, 0], -math.pi)
    left, right = overlaps(full, crossed)
    assert (left["stop"], right["start"]) == pytest.approx((0.25, 0.75))
    assert (
        left["green_from"],
        left["green_to"],
        right["green_from"],
        right["green_to"],
    ) == pytest.approx((0.5, 0, 1, 0.5))
    assert len(loop["edges"]) == 2
    assert loop["closed"]
    assert sum(e["sweep_rad"] for e in loop["edges"]) == pytest.approx(2 * math.pi)
    points = flatten(edge, 0.00005)
    assert math.dist(points[0], (0, -2.5)) < 1e-12
    assert math.dist(points[-1], (2.5, 0)) < 1e-12
    for a, b in pairwise(points):
        assert 2.5 - math.hypot((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) <= 0.00005


def test_details_recheck_the_saved_drawing_basis(client, site):
    p, _, _ = site
    bind_drawings(client, p)
    ctx, _ = branch_info(client, p)
    addr = address(p, ctx)
    linked = ok(client.get(addr + "/landscape-binding", params=scope(ctx)))
    params = dict(scope(ctx), binding_sha256=linked["proof_sha256"])
    path = addr + "/building-details"
    res = client.get(path, params=params)
    value = ok(res)
    assert res.headers["cache-control"] == "private, no-store"
    assert value["binding_sha256"] == params["binding_sha256"]
    assert value["drawings"] == linked["drawings"][:2]
    assert not value["tiles"]
    before = branch_info(client, p)
    for key in ("binding_sha256", "review_context_id"):
        assert client.get(path, params={**params, key: "0" * 64}).status_code == 409
    assert (
        client.get(
            path, params=[*params.items(), ("binding_sha256", "0" * 64)]
        ).status_code
        == 422
    )
    assert ok(client.get(path, params=params)) == value
    assert branch_info(client, p) == before


def test_review_glb_keeps_oriented_references_when_float_positions_coalesce():
    from services.backend.app.detail_exterior import add_exterior
    from services.backend.app.detail_mesh import Document

    doc = Document("test", [0, 0], {})
    samples = [(120, 124), (124.0000001, 120.0000001), (120, 120.0000001), (120, 120)]
    edges = [{"start": [i, 0], "end": [j, 0]} for i, j in samples]
    add_exterior(doc, {"paths": [{"edges": edges}], "tiles": [], "edition": "test"})
    (node,) = doc.doc["nodes"]
    result = node["extras"]["paths"][0]["edges"]
    assert [e["segments"] for e in result] == [[1], [-1], [], []]
    assert result[2]["unrendered"] == "float32"
    assert result[3]["unrendered"] == "coincident"
    assert result[2]["end"] == edges[2]["end"]
    prim = doc.doc["meshes"][0]["primitives"][0]
    assert doc.doc["accessors"][prim["indices"]]["count"] == 2


def test_review_glb_references_only_the_coincident_datum_from_the_block():
    from services.backend.app.detail_exterior import add_exterior
    from services.backend.app.detail_mesh import Document

    doc = Document("test", [0, 0], {})
    edges = [{"start": [3, y], "end": [1, y]} for y in (0, 0.00002, 1)]
    paths = [
        {
            "id": "first",
            "edges": [{"curved": False, "index": 3, "points": [[1, 0], [3, 0]]}],
        },
        {
            "id": "raised",
            "edges": [{"curved": False, "index": 1, "points": [[1, 1], [3, 1]]}],
        },
    ]
    study = {
        "buildings": [
            {"entity_id": p["id"], "base_m": i, "paths": [p]}
            for i, p in enumerate(paths)
        ]
    }
    add_exterior(
        doc, {"paths": [{"edges": edges}], "tiles": [], "edition": "test"}, study
    )
    (node,) = doc.doc["nodes"]
    a, b, c = node["extras"]["paths"][0]["edges"]
    assert a["segments"] == []
    assert a["plan_ref"] == {
        "entity_id": "first",
        "path_id": "first",
        "edge": 3,
        "reversed": True,
    }
    assert b["segments"] and c["segments"]
