"""Re-read the synthetic GC-01 app download independently of the exporter."""

import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.backend.tests.glb_reader import vertices

EPS_M = 1e-5
EPS_M2 = 1e-4


def verify(data, entity_id):
    points, extras = vertices(data, entity_id)
    minimum = points.min(axis=0)
    extent = np.ptp(points, axis=0)
    error = max(abs(minimum - [10, 20, 8.125]).max(), abs(extent - [12, 8, 72]).max())
    if error > EPS_M:
        raise ValueError("Site origin or dimensions differ from the synthetic case.")
    triangles = points.reshape(-1, 3, 3)
    edges = Counter(
        (tuple(tri[i]), tuple(tri[(i + 1) % 3])) for tri in triangles for i in range(3)
    )
    if not all(count == edges[b, a] == 1 for (a, b), count in edges.items()):
        raise ValueError("Mesh is open or has inconsistent winding.")
    a, b, c = triangles.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    areas = {}
    for label, level, sign in [("floor", 8.125, -1), ("roof", 80.125, 1)]:
        mask = (np.abs(triangles[:, :, 2] - level) <= EPS_M).all(axis=1)
        cover = unary_union([Polygon(t[:, :2]) for t in triangles[mask]])
        if (
            not (sign * normals[mask, 2] > 0).all()
            or cover.symmetric_difference(box(10, 20, 22, 28)).area > EPS_M2
            or abs(normals[mask, 2].sum() / 2 - sign * 96) > EPS_M2
        ):
            raise ValueError(f"Incorrect {label} coverage or orientation.")
        areas[label] = cover.area
    height = extras["building_height"]
    ids = extras["evidence_ids"]
    if (
        extras["kind"] != "building"
        or extras["height_m"] != 72
        or height["height_m"] != 72
        or height["base_m"] != 8.125
        or height["height_state"] != "assumed"
        or height["base_state"] != "assumed"
        or height["conflict"]
        or height["source"] != "floors"
        or len(set(ids)) < 3
        or not set(ids).issubset(height["evidence_ids"])
    ):
        raise ValueError("Missing assumption status or CAD evidence.")
    return {
        "ok": True,
        "entity_id": entity_id,
        "evidence_ids": ids,
        "height_state": height["height_state"],
        "base_state": height["base_state"],
        "minimum_m": minimum.tolist(),
        "extent_m": extent.tolist(),
        "max_abs_error_m": float(error),
        "tolerance_m": EPS_M,
        "areas_m2": areas,
        "tolerance_m2": EPS_M2,
        "closed_triangles": len(triangles),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("glb", type=Path)
    parser.add_argument("entity_id")
    args = parser.parse_args()
    try:
        result = verify(args.glb.read_bytes(), args.entity_id)
    except (OSError, ValueError, TypeError, KeyError, IndexError, struct.error) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        sys.exit(1)
    print(json.dumps(result, allow_nan=False))
