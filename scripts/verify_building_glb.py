"""Audit Studio's downloaded GLB shells in world space without importing the exporter.

Run with python scripts/verify_building_glb.py FILE [--round 6]. The optional
rounded counts are diagnostic. This reader targets Studio's uncompressed
GLB subset and fails closed on unsupported geometry representations.
"""

import argparse
import json
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

if __package__:
    from .building_shells import connectivity, inspect_shell
else:
    from building_shells import connectivity, inspect_shell


def _require(check, message):
    if not check:
        raise ValueError(message)


def _get(items, slot):
    _require(type(slot) is int and 0 <= slot < len(items), "Invalid reference.")
    return items[slot]


def _parse(data):
    magic, version, size, chunk, kind = struct.unpack_from("<4sIII4s", data)
    _require(
        (magic, version, size, kind) == (b"glTF", 2, len(data), b"JSON"),
        "Not a GLB 2 file.",
    )
    doc = json.loads(data[20 : 20 + chunk])
    n, kind = struct.unpack_from("<I4s", data, 20 + chunk)
    buf = memoryview(data)[28 + chunk :]
    (declared,) = doc["buffers"]
    _require(
        kind == b"BIN\0"
        and n == len(buf)
        and "uri" not in declared
        and 0 <= n - declared["byteLength"] <= 3,
        "Missing or inconsistent embedded buffer.",
    )
    return doc, buf[: declared["byteLength"]]


def _read(doc, buf, slot, *, indices=False):
    spec = _get(doc["accessors"], slot)
    view = _get(doc["bufferViews"], spec["bufferView"])
    _require(
        view["buffer"] == 0 and "sparse" not in spec and not spec.get("normalized"),
        "Expected a dense accessor.",
    )
    if indices:
        dt = {5121: "<u1", 5123: "<u2", 5125: "<u4"}
        _require(
            spec["type"] == "SCALAR" and spec["componentType"] in dt, "Invalid indices."
        )
        size, width = np.dtype(dt[spec["componentType"]]), 1
    else:
        _require(
            spec["type"] == "VEC3" and spec["componentType"] == 5126, "Expected float3."
        )
        size, width = np.dtype("<f4"), 3
    count = spec["count"]
    start, length = view.get("byteOffset", 0), view["byteLength"]
    offset, stride = (
        spec.get("byteOffset", 0),
        view.get("byteStride", size.itemsize * width),
    )
    _require(
        count > 0
        and start >= 0
        and offset >= 0
        and stride >= size.itemsize * width
        and start + length <= len(buf)
        and offset + (count - 1) * stride + width * size.itemsize <= length,
        "Invalid accessor bounds.",
    )
    array = np.ndarray(
        (count, width), size, buf, start + offset, (stride, size.itemsize)
    )
    _require(np.isfinite(array).all(), "Nonfinite attribute.")
    return array.ravel() if indices else array.astype(np.float64)


def _matrix(node):
    if "matrix" in node:
        _require(
            not set(node).intersection(("scale", "translation", "rotation")),
            "Both TRS and matrix.",
        )
        out = np.asarray(node["matrix"], float).reshape(4, 4).T
    else:
        x, y, z, w = node.get("rotation", [0, 0, 0, 1])
        n = x * x + y * y + z * z + w * w
        _require(abs(n - 1) < 1e-5, "Invalid quaternion.")
        r = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]], dtype=float)
        out = np.eye(4)
        out[:3, :3] = (np.eye(3) + (2 / n) * (w * r + r @ r)) @ np.diag(
            node.get("scale", [1] * 3)
        )
        out[:3, 3] = node.get("translation", [0] * 3)
    _require(
        np.isfinite(out).all()
        and np.array_equal(out[3], [0, 0, 0, 1])
        and np.linalg.det(out[:3, :3]) != 0,
        "Invalid affine transform.",
    )
    return out


def _triangle_stream(doc, buf, primitive, world):
    _require(
        primitive.get("mode", 4) == 4 and not primitive.get("targets"),
        "Expected triangles.",
    )
    att = primitive["attributes"]
    points = _read(doc, buf, att["POSITION"])
    idx = (
        _read(doc, buf, primitive["indices"], indices=True)
        if "indices" in primitive
        else np.arange(len(points))
    )
    _require(idx.size % 3 == 0 and idx.max() < len(points), "Invalid triangle indices.")
    vertices = points @ world[:3, :3].T + world[:3, 3]
    triangles = vertices[idx].reshape(-1, 3, 3)
    reversed_normals = 0
    if "NORMAL" in att:
        normals = _read(doc, buf, att["NORMAL"])
        _require(len(normals) == len(points), "Normal count mismatch.")
        directions = normals @ np.linalg.inv(world[:3, :3])
        a, b, c = triangles.transpose(1, 0, 2)
        face = np.cross(b - a, c - a)
        cos = np.einsum("ijk,ik->ij", directions[idx].reshape(-1, 3, 3), face)
        reversed_normals = int(np.count_nonzero((cos <= 0).any(axis=1)))
    info = {
        "indexed": "indices" in primitive,
        "normal_attribute": "NORMAL" in att,
        "normal_conflicts": reversed_normals,
        "raw_index_edges": connectivity(idx.reshape(-1, 3).tolist()),
    }
    return triangles, info


def shells(data):
    """Resolve every ancestor. A zone node may end at the next zone's edge."""
    doc, buf = _parse(data)
    scene = _get(doc["scenes"], doc.get("scene", 0))
    extras = scene["extras"]
    x, y = extras["origin_xy_m"]
    to_site = np.array([[1, 0, 0, x], [0, 0, -1, y], [0, 1, 0, 0], [0, 0, 0, 1]], float)
    seen = set()
    parts = defaultdict(list)
    stack = [(i, to_site) for i in reversed(scene["nodes"])]
    while stack:
        key, parent = stack.pop()
        node = _get(doc["nodes"], key)
        _require(key not in seen, "Repeated scene node.")
        seen.add(key)
        world = parent @ _matrix(node)
        stack.extend((child, world) for child in reversed(node.get("children", [])))
        source = node.get("extras", {})
        role = source.get("kind")
        if role not in ("zone", "building"):
            continue
        ident = source["entity_id"]
        _require(
            isinstance(ident, str)
            and ident
            and "skin" not in node
            and "EXT_mesh_gpu_instancing" not in node.get("extensions", {}),
            "Expected a static building.",
        )
        geo = _get(doc["meshes"], node["mesh"])
        streams, indices = [], []
        for primitive in geo["primitives"]:
            triangles, info = _triangle_stream(doc, buf, primitive, world)
            streams.append(triangles)
            indices.append(info)
        parts[ident].append(
            (
                np.concatenate(streams),
                {
                    "node": key,
                    "kind": role,
                    "zone_id": source.get("zone_id"),
                    "transform": world.tolist(),
                    "primitives": indices,
                },
            )
        )
    _require(parts, "No building shell in the active scene.")
    if "buildings" in extras:
        listed = [b["entity_id"] for b in extras["buildings"]]
        _require(
            len(listed) == len(set(listed)) and set(listed) == set(parts),
            "Building identity mismatch.",
        )
    return parts


def verify(data, decimals=()):
    result = {}
    for ident, pieces in shells(data).items():
        surfaces, nodes = zip(*pieces, strict=True)
        info = inspect_shell(np.concatenate(surfaces), decimals=decimals)
        _require(
            len({n["zone_id"] for n in nodes}) == len(nodes),
            "Repeated building or zone.",
        )
        if len(nodes) > 1:
            _require(
                all(n["kind"] == "zone" and n["zone_id"] for n in nodes),
                "Incomplete zones.",
            )
        info["nodes"] = nodes
        if any(p["normal_conflicts"] for n in nodes for p in n["primitives"]):
            info["ok"] = False
        result[ident] = info
    return {"ok": all(r["ok"] for r in result.values()), "buildings": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("glb", type=Path)
    parser.add_argument("--round", dest="digits", action="append", type=int, default=[])
    args = parser.parse_args()
    try:
        output = verify(args.glb.read_bytes(), args.digits)
        print(json.dumps(output, allow_nan=False))
        sys.exit(0 if output["ok"] else 1)
    except (
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        ArithmeticError,
        OSError,
        struct.error,
        np.linalg.LinAlgError,
    ) as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        sys.exit(1)
