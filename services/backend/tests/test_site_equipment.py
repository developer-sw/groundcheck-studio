"""Small author-created symbols. No customer drawing or location is used."""

import base64
import json
import math
import struct

import ezdxf
import numpy as np
import pytest

from services.backend.app import site_equipment
from services.backend.app.detail_equipment import add_equipment
from services.backend.app.detail_mesh import Document
from services.backend.app.site_facilities import read_plan
from services.backend.app.store import checked

METRES = [1, 0, 0, 0, 1, 0, 0, 0, 1]


def sheets():
    base = ezdxf.new()
    facility = ezdxf.new()
    group = base.blocks.new("Frame", base_point=(10, 12, 0))
    arm = base.blocks.new("Handle", base_point=(0, 4, 0))
    arm.add_line((1, 4), (2, 4))
    arm.add_lwpolyline([(1, 5, 0.5), (2, 5, 0.8)], format="xyb")
    group.add_blockref(
        "Handle",
        (-10, 12),
        dxfattribs={"xscale": -1, "yscale": 2, "rotation": 90, "extrusion": (0, 0, -1)},
    )
    top = base.modelspace().add_blockref(
        "Frame",
        (2, 8),
        dxfattribs={
            "xscale": 2,
            "yscale": 3,
            "rotation": 90,
            "layer": "outdoor-playground",
        },
    )
    top.grid(size=(1, 2), spacing=(3, 7))
    return base, facility


def inspect(base, sheet):
    from services.backend.app.annex_plan import Collector

    proof = Collector(METRES)
    output = read_plan(base, sheet, METRES, [], annex=proof)
    return output, checked("EquipmentPlan", proof.result([])["equipment"])


def test_placed_paths_follow_bases_normals_array_and_both_parent_scales():
    base, sheet = sheets()
    output, study = inspect(base, sheet)
    assert [s["kind"] for s in output["fixtures"]] == ["play", "play"]
    assert len(study["units"]) == 2
    assert len(study["definitions"]) == 2
    members = list(site_equipment.instances(study))
    assert len(members) == 4
    paths = set()
    for unit, frame, batch, xyz in members:
        assert len(frame["chain"]) == 2
        path = frame["path"] + "/" + batch["handles"][0]
        assert path not in paths
        paths.add(path)
        offset = 7 * frame["chain"][0]["cell"][1]
        if batch["kind"] == "LINE":
            np.testing.assert_allclose(
                xyz, [[5, 8 + offset, 0], [8, 8 + offset, 0]], atol=1e-12
            )
        else:
            np.testing.assert_allclose(
                xyz[[0, -1]], [[5, 12 + offset, 0], [8, 12 + offset, 0]], atol=1e-12
            )
            assert abs(xyz[:, 1].min() - (11 + offset)) < 0.0001
            assert len(xyz) > 2 and batch["kind"] == "LWPOLYLINE"
            assert unit["path"] in path
    assert len(paths) == 4


def test_zero_angle_held_and_summary_budget_unrelated_to_occurrence_count():
    base, sheet = ezdxf.new(), ezdxf.new()
    ref = base.blocks.new("station")
    for n in range(60):
        ref.add_line((n / 100, 0), (1, 1))
    ref.add_arc((0, -1e13), 1e13, 90, 90)
    ref.add_text("station", dxfattribs={"layer": "Defpoints"})
    base.modelspace().add_blockref("station", (2, 2), dxfattribs={"layer": "운동기구"})
    sheet.modelspace().add_lwpolyline(
        [(0, 0), (6, 0), (6, 6), (0, 6)], close=True, dxfattribs={"layer": "상세-경계"}
    )
    output, study = inspect(base, sheet)
    assert len(output["fixtures"][0]["lines"]) == 48
    assert output["fixtures"][0]["inside_detail"]
    unit = study["units"][0]
    assert unit["kind"] == "exercise" and unit["bounds"] == [2, 2, 3, 3]
    assert unit["height_m"] is None and unit["leaves"] == 62
    assert len(study["definitions"][0]["held"]) == 1
    doc = Document("test", [0, 0], {})
    add_equipment(doc, study)
    blob = doc.encode()
    size = struct.unpack_from("<I", blob, 12)[0]
    gltf = json.loads(blob[20 : 20 + size])
    nodes = [n for n in gltf["nodes"] if n["extras"].get("kind") == "equipment"]
    assert len(nodes) == 1 and nodes[0]["extras"]["site_id"] == "base/" + unit["path"]
    prim = gltf["meshes"][nodes[0]["mesh"]]["primitives"][0]
    assert prim["mode"] == 1
    assert gltf["accessors"][prim["indices"]]["count"] == 120
    # The data URI is split deliberately. Every part must have its own length.
    first = study["definitions"][0]["batches"][0]
    first["vertices"] = base64.b64encode(b"").decode()
    with pytest.raises(ValueError):
        list(site_equipment.instances(study))


def test_large_insert_outside_review_area_does_not_crop_transformed_strokes():
    base, sheet = ezdxf.new(), ezdxf.new()
    model = base.blocks.new("Anonymous")
    model.add_circle((-2000, 1000), 1)
    model.add_line((-2000, 999), (-2000, 1001), dxfattribs={"layer": "안전거리"})
    base.modelspace().add_blockref(
        "Anonymous", (2001, -998), dxfattribs={"layer": "놀이시설"}
    )
    _, result = inspect(base, sheet)
    assert result["units"][0]["bounds"] == pytest.approx([0, 1, 2, 3], abs=0.0001)
    assert {b["role"] for b in result["definitions"][0]["batches"]} == {
        "body",
        "safety",
    }
    assert math.isclose(result["units"][0]["safety"]["raw_m"], 2)


def test_partial_definition_cannot_publish_or_poison_next_read(monkeypatch):
    import hashlib
    from copy import deepcopy

    from services.backend.app import site_review
    from services.backend.app.annex_plan import Collector
    from services.backend.app.store import Problem

    scene, equipment = inspect(*sheets())
    annex = Collector(METRES).result([])
    site = {
        **scene,
        "trees": [],
        "tree_notes": [],
        "schedule": [],
        "differences": [],
        "ground_notes": [],
        "annex": {**annex, "equipment": equipment},
    }
    assert site_equipment.complete(site)
    deleted = deepcopy(site)
    del deleted["annex"]["equipment"]
    missing = deepcopy(site)
    missing["annex"]["equipment"]["definitions"].pop()
    incomplete = deepcopy(site)
    incomplete["annex"]["equipment"]["units"].pop()
    stale = deepcopy(site)
    stale["annex"]["equipment"]["edition"] = "previous"
    shortened = deepcopy(site)
    shortened["annex"]["equipment"]["units"][0]["frames"][-1]["chain"].pop(0)
    incomplete_batch = deepcopy(site)
    incomplete_batch["annex"]["equipment"]["definitions"][-1]["batches"][0][
        "vertices"
    ] = ""
    returned = iter(
        [deleted, missing, incomplete, stale, shortened, incomplete_batch, site]
    )
    files = tuple(
        (r, hashlib.sha256(r.encode()).hexdigest(), r) for r in site_review.ROLES
    )
    monkeypatch.setattr(
        site_review.source_objects, "get_blob", lambda key: key.encode()
    )
    monkeypatch.setattr(
        site_review.import_jobs, "parse_isolated", lambda *a: next(returned)
    )
    key = ("temporary-incomplete-equipment", files, tuple(METRES))
    for _ in range(6):
        with pytest.raises(Problem) as bad:
            site_review._layers(*key)
        assert (bad.value.status, bad.value.code) == (503, "SITE_PLAN_VERSION")
    assert site_review._layers(*key)["annex"] == site["annex"]
    assert site_review._layers(*key)["annex"] == site["annex"]


def test_incompatible_worker_holds_before_opening_database():
    from services.backend.app import detail_annex, detail_glb, export_detail
    from services.backend.app.store import Problem

    with pytest.raises(Problem) as bad:
        export_detail.render(
            {
                "project_id": "p",
                "detail_manifest": {
                    "generator": detail_glb.GENERATOR,
                    "annex": {"edition": "previous"},
                    "annex_appearance": detail_annex.appearance(),
                },
            },
            "reviewer",
        )
    assert (bad.value.status, bad.value.code) == (503, "SITE_PLAN_VERSION")


def test_partial_overlap_and_true_finite_arc_contact_do_not_close_clearance():
    base, sheet = ezdxf.new(), ezdxf.new()
    group = base.blocks.new("playground")
    safety = {"layer": "clearance"}
    group.add_lwpolyline([(0, 0), (4, 0)], dxfattribs=safety)
    stub = group.add_lwpolyline([(0, 0), (2, 0)], dxfattribs=safety)
    group.add_lwpolyline([(5, 0, 1), (7, 0, 3)], format="xyb", dxfattribs=safety)
    branch = group.add_line((6, -1), (6, -2), dxfattribs=safety)
    group.add_line((6, 1), (6, 3), dxfattribs=safety)
    base.modelspace().add_blockref(
        "playground", (9, 5), dxfattribs={"rotation": 27, "xscale": -1}
    )
    _, study = inspect(base, sheet)
    track = study["units"][0]["safety"]
    assert track["raw_m"] - track["unique_m"] == pytest.approx(2, abs=1e-6)
    for definition, expected in [(stub, False), (branch, True)]:
        found = [
            v
            for v in track["ends"]
            if v["relation"] == "interior"
            and v["path"].endswith("/" + definition.dxf.handle)
        ]
        assert len(found) == 1 and found[0]["arc"] is expected
        assert found[0]["t"] == pytest.approx(0.5)
    assert any(v["relation"] == "gap" and v["gap_m"] > 1 for v in track["ends"])


def test_hatch_only_symbol_hole_island_and_issued_faces():
    base, sheet = ezdxf.new(), ezdxf.new()
    group = base.blocks.new("fitness")
    hatch = group.add_hatch()
    for i in [0, 1, 2]:
        j = 5 - i
        hatch.paths.add_polyline_path([(i, i), (j, i), (j, j), (i, j)], is_closed=True)
    base.modelspace().add_blockref("fitness", (7, 8), dxfattribs={"xscale": -1})
    scene, study = inspect(base, sheet)
    assert scene["fixtures"][0]["xy"] == [4.5, 10.5]
    batch = study["definitions"][0]["records"][0]
    assert batch["depths"] == [0, 1, 2] and batch["parts"] == [5, 5, 5]
    doc = Document("unit", [3, 1], {})
    add_equipment(doc, study)
    meshes = doc.doc["meshes"]
    face, line = meshes[0]["primitives"]
    assert face["extras"]["kind"] == "equipment_hatch"
    assert doc.doc["accessors"][line["indices"]]["count"] == 24
    _, _, _, vertices = next(site_equipment.instances(study))
    triangles = vertices[np.array(batch["faces"])]
    a, b, c = triangles.transpose(1, 0, 2)
    assert np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2 == pytest.approx(
        25 - 9 + 1
    )
    assert doc.placed_triangles == len(triangles)


def test_rational_piecewise_spline_nonuniform_spans_and_negative_normal_ellipse():
    from shapely import LineString, hausdorff_distance

    from services.backend.app.equipment_curves import TOLERANCE_M

    base, sheet = ezdxf.new(), ezdxf.new()
    ref = base.blocks.new("fitness")
    spline = ref.add_rational_spline(
        control_points=[(0, 0), (1, 2), (2, 1), (3, -1), (4, 2), (5, 1)],
        weights=[1, 0.4, 1, 0.85, 1, 0.55],
        degree=3,
        knots=[0, 0, 0, 0, 0.21, 0.78, 1, 1, 1, 1],
    )
    ref.add_ellipse(
        (0, -2),
        major_axis=(2, 0),
        ratio=0.25,
        start_param=math.pi * 1.5,
        end_param=math.pi * 0.5,
        dxfattribs={"extrusion": (0, 0, -1)},
    )
    base.modelspace().add_blockref(
        "fitness", (1, 2), dxfattribs={"xscale": -1.5, "yscale": 0.6}
    )
    _, study = inspect(base, sheet)
    parts = {
        batch["kind"]: xyz[:, :2]
        for _, _, batch, xyz in site_equipment.instances(study)
    }
    theta = np.linspace(1.5 * math.pi, 2.5 * math.pi, 5001)
    drawing = {
        "SPLINE": np.array(
            list(spline.construction_tool().points(np.linspace(0, 1, 5001)))
        )[:, :2],
        "ELLIPSE": np.stack((2 * np.cos(theta), -2 - 0.5 * np.sin(theta)), axis=1),
    }
    for kind, xy in drawing.items():
        truth = LineString(xy * [-1.5, 0.6] + [1, 2])
        assert hausdorff_distance(truth, LineString(parts[kind])) < TOLERANCE_M


def test_legacy_widths_and_unused_final_bulge_remain_evidence():
    base, sheet = ezdxf.new(), ezdxf.new()
    ref = base.blocks.new("playground")
    raw = ref.add_polyline2d([(0, 0), (1, 0), (1, 3)])
    raw.vertices[0].dxf.bulge = -0.5
    raw.vertices[2].dxf.bulge = 7.0
    raw.vertices[1].dxf.start_width = 0.02
    raw.vertices[1].dxf.end_width = 0.03
    base.modelspace().add_blockref("playground", (2, 3, 2))
    _, study = inspect(base, sheet)
    record = study["definitions"][0]["records"][0]
    assert record["widths_bulges"] == [[0, 0, -0.5], [0.02, 0.03, 0], [0, 0, 7]]
    _, _, b, xyz = next(site_equipment.instances(study))
    assert not b["closed"] and list(xyz[-1]) == [3, 6, 2]
    assert np.allclose(xyz[:, 2], 2)
    assert abs(xyz[:-1, 1].max() - 3.25) < 0.000025


def test_area_membership_uses_ink_and_not_just_placement_centroid():
    base, sheet = ezdxf.new(), ezdxf.new()
    ref = base.blocks.new("fitness")
    ref.add_line((-1, 0), (1, 0))
    for i in (1.5, 2.0, 2.5):
        base.modelspace().add_blockref("fitness", (i, 2))
    sheet.modelspace().add_lwpolyline(
        [(0, 0), (3, 0), (3, 3), (0, 3)], close=True, dxfattribs={"layer": "상세-경계"}
    )
    _, study = inspect(base, sheet)
    assert [u["zone_relation"] for u in study["units"]] == [
        "inside",
        "contact",
        "crossing",
    ]
