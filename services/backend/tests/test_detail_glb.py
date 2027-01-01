"""Synthetic CAD only. Decode the rendered indexed geometry and embedded paint."""

import io
import json
import struct
from copy import deepcopy

import numpy as np
import pytest
from PIL import Image
from shapely import Polygon, union_all

from services.backend.app import detail_glb, detail_mesh
from services.backend.app.store import Problem
from services.backend.tests.test_building_glb import block, snapshot, value
from services.backend.tests.test_stepped_mesh import assert_solid, stepped


def package(entity=None):
    entity = entity or block(value("height_m", 15))
    entity["cad_class"] = "building"
    snap = snapshot(entity)
    snap["docs"]["scene"]["scene_revision_id"] = "scene-1"
    snap["detail_manifest"] = {
        "generator": detail_glb.GENERATOR,
        "scene_revision_id": "scene-1",
        "site_sha256": None,
    }
    snap["evidence"] = [
        {
            "evidence_id": "outline-ref",
            "candidate_id": "plan",
            "locator": "outer",
            "storage_key": "private",
        },
        {"evidence_id": "unrelated", "quote": "do not embed"},
    ]
    snap["cad_elements"] = {
        "plan": {"building_review": {"closure": {"state": "requested"}}}
    }
    review = {
        "scene_revision_id": "scene-1",
        "buildings": [{"entity_id": entity["entity_id"], "bands": []}],
    }
    return snap, review


class Inspection:
    """Read actual GLB accessor bytes, including indices and hierarchical transforms."""

    def __init__(self, blob):
        magic, version, length, size, tag = struct.unpack_from("<4sIII4s", blob)
        assert (magic, version, length, tag) == (b"glTF", 2, len(blob), b"JSON")
        self.doc = json.loads(blob[20 : 20 + size])
        self.scene = self.doc["scenes"][self.doc["scene"]]
        self.info = self.scene["extras"]
        self.binary = memoryview(blob)[28 + size :]
        assert self.doc["buffers"] == [{"byteLength": len(self.binary)}]
        assert not (
            {"extensionsRequired", "skins", "animations", "cameras"} & self.doc.keys()
        )

    def read(self, accessor):
        a = self.doc["accessors"][accessor]
        v = self.doc["bufferViews"][a["bufferView"]]
        assert v["byteOffset"] % 4 == 0 and "byteStride" not in v
        raw = np.frombuffer(
            self.binary[v["byteOffset"] : v["byteOffset"] + v["byteLength"]],
            dtype={5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[
                a["componentType"]
            ],
        )
        assert (
            raw.size
            == a["count"] * {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
        )
        return raw.reshape(a["count"], -1)

    def pieces(self):
        rows = self.doc["nodes"]
        ox, oy = self.info["origin_xy_m"]

        def visit(node, parent):
            transform = np.eye(4)
            transform[:3, 3] = node["translation"]
            if "rotation" in node:
                x, y, z, w = node["rotation"]
                assert x == z == 0
                assert y * y + w * w == pytest.approx(1)
                transform[:3, :3] = [
                    [1 - 2 * y * y, 0, 2 * w * y],
                    [0, 1, 0],
                    [-2 * w * y, 0, 1 - 2 * y * y],
                ]
            transform[:3, :3] @= np.diag(node.get("scale", [1, 1, 1]))
            world = parent @ transform
            assert np.linalg.det(world) > 0
            mesh = self.doc["meshes"][node["mesh"]]
            for p in mesh["primitives"]:
                attrs = p["attributes"]
                positions = self.read(attrs["POSITION"]).astype(float)
                normals = self.read(attrs["NORMAL"])
                indices = self.read(p["indices"]).reshape(-1, 3)
                np.testing.assert_array_equal(
                    np.unique(indices), np.arange(len(positions))
                )
                tri = positions[indices]
                cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
                np.testing.assert_allclose(
                    np.linalg.norm(normals, axis=1), 1, atol=1e-5
                )
                assert ((cross[:, None, :] * normals[indices]).sum(axis=2) > 0).all()
                pts = tri @ world[:3, :3].T + world[:3, 3]
                xyz = pts[:, :, [0, 2, 1]] * [1, -1, 1] + [ox, oy, 0]
                assert self.doc["materials"][p["material"]]["pbrMetallicRoughness"]
                uv = (
                    self.read(attrs["TEXCOORD_0"])[indices]
                    if "TEXCOORD_0" in attrs
                    else None
                )
                yield node["extras"], p["extras"]["kind"], xyz, uv
            for i in node.get("children", []):
                yield from visit(rows[i], world)

        for i in self.scene["nodes"]:
            yield from visit(rows[i], np.eye(4))


def test_real_vertices_of_stepped_building_follow_reviewed_edits_without_internal_walls():
    volumes = []
    for left in (4, 4.4):
        source = stepped(left=left, angle=32)
        snap, review = package(source)
        original = deepcopy(snap)
        blob = detail_glb.glb(snap, review)
        assert snap == original
        # Presentation choices and unrelated source records must not leak in.
        assert b"private" not in blob and b"do not embed" not in blob
        snap["view"] = {"layer_ids": ["hidden"], "selected_entity_ids": []}
        assert detail_glb.glb(snap, review) == blob
        result = Inspection(blob)
        assert result.info["site"] is None
        assert (
            result.info["source_anchors"][0]["building_review"]["closure"]["state"]
            == "requested"
        )
        pieces = list(result.pieces())
        assert [kind for _, kind, _, _ in pieces].count("step") == 2
        volume = 0
        for meta, kind, points, _ in pieces:
            if kind != "roof":
                continue
            zone = source["height_zones"]["zones"][meta["zone"] - 1]
            roof = union_all([Polygon(t[:, :2]) for t in points])
            outline = Polygon(zone["rings"][0], zone["rings"][1:])
            assert roof.symmetric_difference(outline).area < 1e-4
            expected = zone["floor_height_m"] * zone["floors"]
            np.testing.assert_allclose(points[:, :, 2], expected - 1.5, atol=1e-5)
            volume += expected * outline.area
        volumes.append(volume)
        assert_solid(np.vstack([q for _, _, q, _ in pieces]).reshape(-1, 3), volume)
    assert volumes[1] - volumes[0] == pytest.approx(0.4 * 9 * (7 - 11) * 3.25)


def test_facade_has_one_band_shared_storeys_correct_depth_and_no_ground_windows():
    snap, review = package()
    row = review["buildings"][0]
    row["pilotis"] = [{"withheld_floors": 1}]
    piece = {
        "piece_id": "bay",
        "start_m": 0,
        "end_m": 12,
        "floors": 5,
        "base_m": 0,
        "floor_height_m": 3,
        "normal": [0, -1],
        "wall": [[225, 42], [213, 42]],
    }
    row["bands"] = [
        {
            "handle": "panel",
            "band_id": "illustrated",
            "breaks_m": [6],
            "source_width_m": 12,
            "pieces": [piece, dict(piece, piece_id="narrow", end_m=0.3)],
        },
        {"band_id": "held", "pieces": []},
    ]
    model = Inspection(detail_glb.glb(snap, review))
    (parent,) = [n for n in model.doc["nodes"] if n["extras"]["kind"] == "facade"]
    assert [p["displayed"] for p in parent["extras"]["pieces"]] == [True, False]
    assert len(parent["children"]) == 4
    assert len({model.doc["nodes"][i]["mesh"] for i in parent["children"]}) == 1
    assert model.info["facade_review"][0]["held"][0]["band_id"] == "held"
    extents = {}
    for meta, kind, points, _ in model.pieces():
        if meta["kind"] == "zone":
            continue
        assert points[:, :, 2].min() >= 3 - 1e-5 and points[:, :, 2].max() <= 15 + 1e-5
        assert points[:, :, 0].min() >= 213 and points[:, :, 0].max() <= 225
        depth = 42 - points[:, :, 1]
        assert depth.min() > 0
        extents[kind] = depth.max()
    assert extents["rail"] > extents["trim"] > extents["frame"] > extents["glass"]


def test_terrain_uv_holes_embedded_pixels_primary_trees_and_mirror():
    snap, review = package()
    snap["detail_manifest"]["site_sha256"] = "pin"
    tree = {
        "path": "canopy/T2",
        "xy": [4, 2],
        "width_m": None,
        "symbol_m": 2,
        "habit": "evergreen",
        "species": "검증 수목",
        "height_m": 4.5,
        "match_path": "other",
    }
    bench = {
        "path": "bench",
        "label": "검증 의자",
        "kind": "bench",
        "reflected": True,
        "angle_deg": 90,
        "depth_m": 0.6,
        "width_m": 2,
        "inside_detail": False,
        "xy": [16, 3],
        "lines": [],
    }

    def region(kind, *rings):
        return {
            "path": kind,
            "drawing": "base",
            "kind": kind,
            "polygons": [rings],
            "label": kind,
            "height_m": 0.5 if kind == "shrub" else None,
        }

    outside = [[0, 0], [20, 0], [20, 5], [0, 5], [0, 0]]
    bed = [[10, 1], [15, 1], [15, 4], [10, 4], [10, 1]]
    hole = [[11, 2], [11, 3], [13, 3], [13, 2], [11, 2]]
    pool = [[2, 1], [6, 1], [6, 3], [2, 3], [2, 1]]
    site = {
        "scene_revision_id": "scene-1",
        "drawings": [],
        "matrix": [],
        "calibration_id": "calibrated",
        "layers": {
            "trees": [tree, dict(tree, path="T3", height_m=None)],
            "fixtures": [bench, dict(bench, path="plan", inside_detail=True)],
            "areas": [
                region("site", outside),
                region("water", pool),
                region("shrub", bed, hole),
            ],
            "lines": [],
        },
    }
    model = Inspection(detail_glb.glb(snap, review, site))
    kinds = [n["extras"]["kind"] for n in model.doc["nodes"]]
    assert kinds.count("tree") == kinds.count("fixture") == kinds.count("area") == 1
    assert model.info["site"]["held_trees"][0]["path"] == "T3"
    (image,) = model.doc["images"]
    assert image["mimeType"] == "image/png" and "uri" not in image
    view = model.doc["bufferViews"][image["bufferView"]]
    png = Image.open(
        io.BytesIO(
            model.binary[view["byteOffset"] : view["byteOffset"] + view["byteLength"]]
        )
    )
    assert png.width == 4096
    r, g, b = png.getpixel((png.width // 5, png.height // 2))
    assert min(g, b) > r
    for meta, kind, pts, uv in model.pieces():
        if uv is not None:
            np.testing.assert_allclose(
                uv, (pts[:, :, :2] - [0, 5]) / [20, -5], atol=1e-6
            )
        if kind == "canopy":
            surface = union_all([Polygon(t[:, :2]) for t in pts])
            assert surface.symmetric_difference(Polygon(bed, [hole])).area < 1e-7
        if kind == "tree":
            assert meta["width_source"] == "symbol_diameter_assumed"
            assert pts[:, :, 2].min() == 0 and pts[:, :, 2].max() == 4.5
            assert any(np.allclose(v, [4, 2, 0]) for v in pts.reshape(-1, 3))
        if kind == "bench":
            # Rotating the reflected backrest by 90 degrees displaces it to +X.
            assert pts[pts[:, :, 2] > 0.7, 0].min() > 16


@pytest.mark.parametrize(
    "case",
    [
        "generator",
        "revision",
        "site_missing",
        "facade_missing",
        "height",
        "precision",
        "budget",
    ],
)
def test_no_fallback_to_approximate_or_other_scene_geometry(case, monkeypatch):
    snap, review = package()
    if case == "generator":
        snap["detail_manifest"]["generator"] = "old"
    elif case == "revision":
        review["scene_revision_id"] = "other"
    elif case == "site_missing":
        snap["detail_manifest"]["site_sha256"] = "pinned"
    elif case == "facade_missing":
        review["buildings"] = []
    elif case == "height":
        snap["docs"]["scene"]["entities"][0]["properties"] = []
    elif case == "precision":
        snap["docs"]["scene"]["entities"][0]["geometry"]["rings"] = [
            [[0, 0], [50, 0], [50, 1], [49.99999999, 1], [50, 2], [0, 2], [0, 0]]
        ]
    else:
        monkeypatch.setattr(detail_mesh, "MAX_BYTES", 80)
    with pytest.raises(Problem):
        detail_glb.glb(snap, review)
