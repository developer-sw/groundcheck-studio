"""One-buffer glTF 2.0 writer for the local, static inspection model.

All mesh coordinates are in metres, Y-up. Accumulate only one primitive at
a time; moving a node never mutates a shared mesh or a pinned source.
"""

import io
import json
import math
import struct
from functools import lru_cache

import numpy as np

from .store import Problem

MAX_BYTES = 64 * 1024 * 1024
MAX_NODES = 30000


def require_budget(ok):
    if not ok:
        raise Problem(
            413, "EXPORT_RESOURCE_LIMIT", "상세 모형의 표시 한도를 초과합니다."
        )


def valid(ok):
    if not ok:
        raise Problem(
            422, "INVALID_GEOMETRY", "상세 모형의 형상과 표시 근거를 확인하세요."
        )


@lru_cache(maxsize=128)
def srgb(hex_color):
    """The glTF vertex color attribute lives in linear space."""

    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return tuple(map(channel, bytes.fromhex(hex_color.lstrip("#"))))


class Document:
    def __init__(self, generator, origin, metadata):
        self.origin = origin
        self.data = bytearray()
        self.scene = {"nodes": [], "extras": {"origin_xy_m": origin, **metadata}}
        self.doc = {
            "asset": {"version": "2.0", "generator": generator},
            "scene": 0,
            "scenes": [self.scene],
            "nodes": [],
            "meshes": [],
            "materials": [],
            "bufferViews": [],
            "accessors": [],
        }
        self.materials = {}
        self.placed_triangles = 0

    def position(self, point, elevation=0):
        return [point[0] - self.origin[0], elevation, self.origin[1] - point[1]]

    def _append(self, key, item):
        rows = self.doc.setdefault(key, [])
        rows.append(item)
        return len(rows) - 1

    def view(self, payload, target=None):
        n = len(self.data)
        require_budget(n + len(payload) <= MAX_BYTES)
        view = {"buffer": 0, "byteOffset": n, "byteLength": len(payload)}
        if target:
            view["target"] = target
        self.data.extend(payload)
        self.data.extend(b"\0" * (-len(payload) % 4))
        return self._append("bufferViews", view)

    def attribute(self, array, *, position=False, index=False, colors=False):
        if index:
            component, dtype = (5123, "<u2") if array.max() < 65535 else (5125, "<u4")
        elif colors:
            component, dtype = 5121, "u1"
        else:
            component, dtype = 5126, "<f4"
        a = np.asarray(array, dtype=dtype)
        valid(a.size and np.isfinite(a).all())
        entry = {
            "bufferView": self.view(a.tobytes(), 34963 if index else 34962),
            "componentType": component,
            "count": len(a),
            "type": "SCALAR" if index else "VEC" + str(a.shape[1]),
        }
        if colors:
            entry["normalized"] = True
        if position:
            entry.update(min=a.min(axis=0).tolist(), max=a.max(axis=0).tolist())
        return self._append("accessors", entry)

    def material(self, name, color="#ffffff", roughness=0.8, metal=0, image=None):
        if name in self.materials:
            return self.materials[name]
        pbr = {
            "baseColorFactor": [*srgb(color), 1],
            "roughnessFactor": roughness,
            "metallicFactor": metal,
        }
        if image is not None:
            encoded = io.BytesIO()
            image.save(encoded, format="PNG", compress_level=4)
            image_id = self._append(
                "images",
                {
                    "name": name,
                    "bufferView": self.view(encoded.getvalue()),
                    "mimeType": "image/png",
                },
            )
            sampler = self._append(
                "samplers",
                {
                    "wrapS": 33071,
                    "wrapT": 33071,
                    "magFilter": 9729,
                    "minFilter": 9987,
                },
            )
            texture = self._append("textures", {"source": image_id, "sampler": sampler})
            pbr["baseColorTexture"] = {"index": texture}
        key = self._append("materials", {"name": name, "pbrMetallicRoughness": pbr})
        self.materials[name] = key
        return key

    def primitive(self, vertices, faces, material, extras, *, colors=None, uv=None):
        """Validate winding *after* float32 serialization and share flat vertices.

        No epsilon culling. A millimetre-scale projection or very narrow return
        can be valid. If the storage grid changes topology, reject the object.
        """
        xyz = np.asarray(vertices, dtype=np.float64)
        faces = np.asarray(faces, dtype=np.int32)
        require_budget(len(faces) <= 300000 and len(xyz) <= 750000)

        def normals(points):
            a, b, c = (points[col] for col in faces.T)
            return np.cross(b - a, c - a)

        before = normals(xyz)
        stored = xyz.astype("<f4")
        after = normals(stored.astype(np.float64))
        valid(np.isfinite(after).all() and ((before * after).sum(axis=1) > 0).all())
        normal = after / np.linalg.norm(after, axis=1, keepdims=True)
        # Different hard-edge normals get distinct vertices. The join uses
        # input indices and normals; coincident UV seams must not be welded.
        keys = np.column_stack(
            (faces.ravel(), np.repeat(normal.astype("<f4"), 3, axis=0))
        )
        records, remap = np.unique(keys, axis=0, return_inverse=True)
        ids = records[:, 0].astype(int)
        attrs = {
            "POSITION": self.attribute(stored[ids], position=True),
            "NORMAL": self.attribute(records[:, 1:]),
        }
        if colors is not None:
            rgb = np.asarray(colors)[ids]
            valid(np.isfinite(rgb).all())
            rgba = np.column_stack((rgb, np.ones(len(rgb))))
            attrs["COLOR_0"] = self.attribute(
                np.rint(np.clip(rgba, 0, 1) * 255), colors=True
            )
        if uv is not None:
            attrs["TEXCOORD_0"] = self.attribute(np.asarray(uv)[ids])
        return {
            "attributes": attrs,
            "indices": self.attribute(remap.reshape(-1), index=True),
            "material": material,
            "extras": extras,
        }

    def mesh(self, name, primitives):
        valid(bool(primitives))
        return self._append("meshes", {"name": name, "primitives": primitives})

    def node(self, name, mesh, position, attrs, *, yaw=0, scale=None, parent=None):
        require_budget(len(self.doc["nodes"]) < MAX_NODES)
        node = {"name": name, "mesh": mesh, "translation": position, "extras": attrs}
        for p in self.doc["meshes"][mesh]["primitives"]:
            if p.get("mode", 4) == 4:
                self.placed_triangles += (
                    self.doc["accessors"][p["indices"]]["count"] // 3
                )
        require_budget(self.placed_triangles <= 4000000)
        if yaw:
            node["rotation"] = [0, math.sin(yaw / 2), 0, math.cos(yaw / 2)]
        if scale is not None:
            node["scale"] = scale
        if parent is None:
            parent = self.scene["nodes"]
        else:
            parent = parent.setdefault("children", [])
        parent.append(self._append("nodes", node))
        return node

    def encode(self):
        self.doc["buffers"] = [{"byteLength": len(self.data)}]
        js = json.dumps(
            self.doc,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        js += b" " * (-len(js) % 4)
        size = 28 + len(js) + len(self.data)
        require_budget(size <= MAX_BYTES and len(js) <= 32 * 1024 * 1024)
        return b"".join(
            (
                struct.pack("<4sIII4s", b"glTF", 2, size, len(js), b"JSON"),
                js,
                struct.pack("<I4s", len(self.data), b"BIN\x00"),
                self.data,
            )
        )


# Vertices 0–3 run anticlockwise on the +Z face, 4–7 on the far face.
CUBE = (
    np.array(
        [
            [-1, -1, 1],
            [1, -1, 1],
            [1, 1, 1],
            [-1, 1, 1],
            [-1, -1, -1],
            [1, -1, -1],
            [1, 1, -1],
            [-1, 1, -1],
        ]
    )
    * 0.5
)
FACES = np.array(
    [
        (0, 1, 2),
        (0, 2, 3),
        (5, 4, 7),
        (5, 7, 6),
        (4, 0, 3),
        (4, 3, 7),
        (1, 5, 6),
        (1, 6, 2),
        (3, 2, 6),
        (3, 6, 7),
        (0, 4, 5),
        (0, 5, 1),
    ]
)


class Parts:
    """A small indexed batch for repeated architectural and botanical forms."""

    def __init__(self):
        self.vertices = []
        self.colors = []
        self.faces = []

    def add(self, vertices, colors, faces):
        base = len(self.vertices)
        self.faces.extend((base + i, base + j, base + k) for i, j, k in faces)
        self.vertices.extend(vertices)
        self.colors.extend(colors)

    def box(self, center, size, color):
        self.add(CUBE * size + center, [srgb(color)] * 8, FACES)

    def primitive(self, doc, material, kind, *, basis=None, **tags):
        points = np.array(self.vertices)
        faces = np.array(self.faces)
        if basis is not None:
            points = points @ basis.T
            if np.linalg.det(basis) < 0:
                faces = faces[:, ::-1]
        return doc.primitive(
            points, faces, material, {"kind": kind, **tags}, colors=self.colors
        )
