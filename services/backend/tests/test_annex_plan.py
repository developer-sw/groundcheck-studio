"""Primitive CAD regressions; no deployment coordinates, handles or block names."""

import math
from itertools import pairwise

import ezdxf
import pytest

from services.backend.app.store import checked

FRAME = (1, 0, 0, 0, 1, 0, 0, 0, 1)


def plan(doc, *sheets, greens=()):
    from services.backend.app.annex_plan import Collector

    collector = Collector(FRAME)
    for role, sheet in sheets:
        collector.read(role, sheet)
    collector.read("base", doc)
    return checked("AnnexPlan", collector.result(greens))


def placed(*, close=False, gap=0):
    doc = ezdxf.new()
    block = doc.blocks.new("plan", base_point=(12, 10))
    ring = [(12, 10), (16, 10), (16, 14), (12, 14)]
    outer = block.add_lwpolyline(
        ring if close else [*ring, (12 + gap, 10)], close=close
    )
    inner = [(12.2, 10.2), (15.8, 10.2), (15.8, 13.8), (12.2, 13.8)]
    peer = block.add_lwpolyline(inner, close=True)
    hatch = block.add_hatch()
    hatch.set_pattern_fill("LINE", scale=0.2)
    path = hatch.paths.add_polyline_path(inner, is_closed=True)
    hatch.associate(path, [peer])
    block.add_line((12, 12), (16, 12), dxfattribs={"layer": "CEN"})
    block.add_lwpolyline([(9, 12), (9, 13), (12, 13)])
    wrap = doc.blocks.new("wrapper")
    wrap.add_blockref(block.name, (1, 0), dxfattribs={"xscale": -1})
    model = doc.modelspace()
    model.add_blockref(wrap.name, (50, 60), dxfattribs={"rotation": 90})
    label = model.add_text("어린이집", height=0.2).set_placement((48, 59))
    return doc, outer, peer, hatch, label


@pytest.mark.parametrize(("close", "gap"), [(True, 0), (False, 0), (False, 0.00001)])
def test_placed_sheet_does_not_snap_or_complete_open_paths(close, gap):
    doc, outer, peer, hatch, label = placed(close=close, gap=gap)
    review = plan(doc)
    items = {item["source"]["handle"]: item for item in review["items"]}
    assert len(items) == 6
    shell = items[outer.dxf.handle]
    assert len(shell["path"].split("/")) == 3
    assert shell["source"]["closed"] is close
    assert shell["points"][0] == pytest.approx([50, 61])
    assert shell["points"][1] == pytest.approx([50, 57])
    assert shell["points"][-1] == pytest.approx([50, 61 - gap])
    if not gap:
        assert shell["area_m2"] == pytest.approx(16)
        assert "어린이집" in shell["title"]
    else:
        assert "area_m2" not in shell
    assert all("height_m" not in item for item in items.values())
    fill = items[hatch.dxf.handle]
    assert fill["hatch"]["references"] == [peer.dxf.handle]
    assert fill["hatch"]["strokes"]
    assert fill["area_m2"] == pytest.approx(12.96)
    assert items[peer.dxf.handle]["category"] == "rim"
    assert items[label.dxf.handle]["label"]["point"] == [48, 59]
    assert any(v["category"] == "axis" for v in items.values())
    assert any(
        len(v["points"]) == 3 and not v["source"]["closed"] for v in items.values()
    )


def test_planting_line_keeps_drawing_identity_and_does_not_create_trees():
    doc = placed()[0]
    other = ezdxf.new()
    other.modelspace().add_lwpolyline(
        [(40, 59), (49, 59)], dxfattribs={"layer": "tree-line"}
    )
    items = plan(doc, ("primary", other), ("planting", other))["items"]
    lines = [x for x in items if x["category"] == "plant"]
    assert len(lines) == 2
    assert {x["drawing"] for x in lines} == {"primary", "planting"}
    assert lines[0]["path"] == lines[1]["path"]
    assert all(x["length_m"] == 9 for x in lines)


def test_tolerance_is_a_union_along_edges_not_a_shared_wall():
    from services.backend.app.annex_distance import compare_band

    start = [-3, 0]
    end = [3, 0]
    arc = {
        "kind": "arc",
        "start": [1, 0],
        "end": [-1, 0],
        "center": [0, 0],
        "radius_m": 1,
        "sweep_rad": math.pi,
    }
    line = {"kind": "line", "start": [0, 0.01], "end": [1, 0.01]}
    subject = [{"kind": "line", "start": start, "end": end}]
    band = compare_band(subject, {"g": [arc], "other": [line], "copy": [arc]}, 0.02)
    assert band["length_m"] == pytest.approx(
        1.06 + math.sqrt(0.02**2 - 0.01**2), abs=1e-10
    )
    assert sorted(band["paths"]) == ["copy", "g", "other"]
    assert start == [-3, 0] and end == [3, 0]


def test_detail_lines_are_segments_and_do_not_bridge_open_ends():
    import numpy as np

    from services.backend.app.detail_annex import add_annex
    from services.backend.app.detail_mesh import Document

    raw = plan(placed()[0])
    doc = Document("test", [45, 62], {})
    doc.scene["extras"]["site"] = {}
    add_annex(doc, raw)
    evidence, caps = {}, set()
    for node in doc.doc["nodes"]:
        for primitive in doc.doc["meshes"][node["mesh"]]["primitives"]:
            meta = primitive["extras"]
            if meta["kind"] == "annex_hatch":
                caps.add(meta["id"])
                continue
            if meta["kind"] == "annex_label":
                assert meta["display_only"]
                continue
            assert primitive["mode"] == 1
            acc = doc.doc["accessors"][primitive["attributes"]["POSITION"]]
            view = doc.doc["bufferViews"][acc["bufferView"]]
            values = np.frombuffer(
                doc.data, "<f4", acc["count"] * 3, view["byteOffset"]
            ).reshape(-1, 3)
            coords = values + node["translation"]
            assert not coords[:, 1].any()
            for link in meta["segments"]:
                lo = 2 * link["start"]
                pts = coords[lo : lo + 2 * link["count"]]
                path = np.column_stack((pts[:, 0] + 45, 62 - pts[:, 2]))
                evidence[link["id"]] = path
    assert len(caps) == 1
    for item in raw["items"]:
        if "label" in item:
            continue
        ident = item["drawing"] + "/" + item["path"]
        xy = item["points"]
        expected = [p for a, b in pairwise(xy) for p in (a, b)]
        np.testing.assert_allclose(evidence[ident], expected, rtol=0, atol=1e-5)
        assert (ident in caps) == ("hatch" in item)


def test_no_name_by_nearest_and_no_fusing_independent_placements():
    doc, _, _, _, label = placed()
    m = doc.modelspace()
    # A different placement of the same block with an independent note.
    m.add_blockref("plan", (0, 0))
    text = m.add_text("경로당", height=0.1).set_placement((1, 1))
    review = plan(doc)
    assert len(review["frames"]) == 2
    shells = [v for v in review["items"] if v["category"] == "outline"]
    assert len(shells) == 2 and shells[0]["path"] != shells[1]["path"]
    for shell in shells:
        target = "base/" + (text if "경로당" in shell["title"] else label).dxf.handle
        assert [v["target"] for v in shell["links"] if "정렬점" in v["relation"]] == [
            target
        ]
    m.delete_entity(text)
    label.set_placement((-0.05, 1))
    held = plan(doc)
    assert len(held["items"]) == 1 and not held["items"][0]["links"]


def test_detail_plane_survives_opaque_ground_and_marks_substitute_glyphs():
    import io

    from PIL import Image

    from services.backend.app.detail_annex import add_annex
    from services.backend.app.detail_mesh import Document

    raw = plan(placed()[0])
    doc = Document("test", [45, 62], {})
    doc.scene["extras"]["site"] = {}
    land = doc.material("other layer")
    add_annex(doc, raw)
    assert "alphaMode" not in doc.doc["materials"][land]
    labels = []
    for node in doc.doc["nodes"]:
        for pr in doc.doc["meshes"][node["mesh"]]["primitives"]:
            mat = doc.doc["materials"][pr["material"]]
            assert mat["alphaMode"] == "BLEND"
            assert node["translation"][1] == 0
            if pr["extras"]["kind"] != "annex_label":
                continue
            labels.append(pr["extras"])
            assert "TEXCOORD_0" in pr["attributes"]
            texture = mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]
            source = doc.doc["textures"][texture]["source"]
            image = doc.doc["images"][source]
            data = doc.doc["bufferViews"][image["bufferView"]]
            start = data["byteOffset"]
            buf = doc.data[start : start + data["byteLength"]]
            assert Image.open(io.BytesIO(buf)).getextrema()[3] == (0, 255)
    (note,) = [x for x in raw["items"] if "label" in x]
    meta = doc.scene["extras"]["site"]["annex"]
    assert meta["items"] == raw["items"]
    if meta["appearance"]["font_sha256"] is None:
        assert not labels and meta["metadata_only"]
    else:
        assert len(labels) == 1 and labels[0]["id"] == "base/" + note["path"]
        assert labels[0]["display_only"] is True
        assert not meta["metadata_only"]


def test_detail_without_substitute_font_keeps_source_and_explicit_notice(monkeypatch):
    from services.backend.app import detail_annex
    from services.backend.app.detail_mesh import Document

    monkeypatch.setattr(detail_annex, "_font_file", lambda: None)
    raw = plan(placed()[0])
    doc = Document("test", [45, 62], {})
    doc.scene["extras"]["site"] = {}
    detail_annex.add_annex(doc, raw)
    meta = doc.scene["extras"]["site"]["annex"]
    (note,) = [x for x in raw["items"] if "label" in x]
    assert meta["metadata_only"] == {"base/" + note["path"]: "font_unavailable"}
    assert note in meta["items"]


def test_new_drawing_material_fingerprint_is_checked_before_replay():
    from services.backend.app import detail_annex, detail_glb, export_detail
    from services.backend.app.store import Problem

    identity = {
        "generator": detail_glb.GENERATOR,
        "annex": {"binding_sha256": "same-drawing"},
        "annex_appearance": {**detail_annex.appearance(), "font_sha256": "different"},
    }
    with pytest.raises(Problem) as fault:
        export_detail.render({"project_id": "p", "detail_manifest": identity}, "editor")
    assert fault.value.code == "ENGINE_VERSION_CHANGED"
