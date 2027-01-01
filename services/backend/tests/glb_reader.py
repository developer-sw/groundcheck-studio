"""Independent reader for Studio's unindexed, site-oriented GLB building nodes."""

import json
import struct

import numpy as np


def vertices(data, entity_id="apartment-A"):
    magic, version, size, chunk_size, kind = struct.unpack_from("<4sIII4s", data)
    if (magic, version, size, kind) != (b"glTF", 2, len(data), b"JSON"):
        raise ValueError("Invalid GLB header.")
    doc = json.loads(data[20 : 20 + chunk_size])
    nbytes, kind = struct.unpack_from("<I4s", data, 20 + chunk_size)
    if (nbytes, kind) != (len(data) - 28 - chunk_size, b"BIN\0"):
        raise ValueError("Invalid GLB buffer.")
    scene = doc["scenes"][doc["scene"]]
    matches = [
        doc["nodes"][i]
        for i in scene["nodes"]
        if doc["nodes"][i]["extras"]["entity_id"] == entity_id
    ]
    if len(matches) != 1:
        raise ValueError("Expected one scene node for this entity.")
    node = matches[0]
    # Site orientation is baked in. Fail rather than ignore an unexpected transform.
    if {"matrix", "rotation", "scale"} & node.keys():
        raise ValueError("Unsupported transform on a building node.")
    (primitive,) = doc["meshes"][node["mesh"]]["primitives"]
    if primitive["mode"] != 4 or "indices" in primitive:
        raise ValueError("Expected unindexed triangles.")
    accessor = doc["accessors"][primitive["attributes"]["POSITION"]]
    if (accessor["type"], accessor["componentType"]) != ("VEC3", 5126):
        raise ValueError("Expected float32 positions.")
    view = doc["bufferViews"][accessor["bufferView"]]
    start = view.get("byteOffset", 0)
    stride, offset = view.get("byteStride", 12), accessor.get("byteOffset", 0)
    count = accessor["count"]
    if (
        view["buffer"] != 0
        or start < 0
        or offset < 0
        or stride < 12
        or count < 3
        or count % 3
        or offset + (count - 1) * stride + 12 > view["byteLength"]
        or start + view["byteLength"] > nbytes
    ):
        raise ValueError("Invalid GLB position range.")
    xyz = np.ndarray(
        (count, 3), "<f4", data, 28 + chunk_size + start + offset, (stride, 4)
    ).astype(float)
    xyz += node["translation"]
    ox, oy = scene["extras"]["origin_xy_m"]
    site = np.column_stack((ox + xyz[:, 0], oy - xyz[:, 2], xyz[:, 1]))
    if not np.isfinite(site).all():
        raise ValueError("Non-finite site coordinates.")
    return site, node["extras"]
