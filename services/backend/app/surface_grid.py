"""Single constrained triangle cover for the scene and the issued ground.

Round in an explicitly placed Float32 frame *before* choosing diagonals.
A diagonal admissible in doubles may cross the boundary after transfer.
Neither the grid nor its triangles can modify approved curves or quantities.
"""

import numpy as np
import shapely as sh

from .height_zones import TRANSFER_EPS_M
from .street_ink import CHORD


def center(polygons):
    pts = np.array([xy for polygon in polygons for xy in polygon[0]])
    return (pts.min(0) + pts.max(0)) / 2


def encode(polygons, origin=None):
    origin = center(polygons) if origin is None else np.asarray(origin)
    triangles = []
    for polygon in polygons:
        rings = []
        for ring in polygon:
            local = np.asarray(ring) - origin
            grid = local.astype("<f4").astype("f8")
            if (
                not np.isfinite(grid).all()
                or np.linalg.norm(local - grid, axis=1).max() + CHORD > TRANSFER_EPS_M
            ):
                raise ValueError("공통 표시 원점에서 전달 정밀도 초과")
            rings.append(grid)
        patch = sh.Polygon(rings[0], rings[1:])
        if not patch.is_valid or patch.area <= 0:
            raise ValueError("표시 정밀도에서 경계 접힘 · 상세 면 보류")
        cells = sh.orient_polygons(sh.constrained_delaunay_triangles(patch))
        pieces = sh.get_parts(cells)
        # The constrained edges must enclose exactly the rounded footprints
        # including holes. Area alone would miss a cancelling gap and overlap.
        if (
            not len(pieces)
            or not sh.coverage_is_valid(pieces)
            or not sh.coverage_union_all(pieces).equals(patch)
        ):
            raise ValueError("표시 면의 누락·중첩 또는 경계 불일치")
        triangles.append(sh.get_coordinates(cells).reshape(-1, 4, 2)[:, :3])
    xy, ids = np.unique(
        np.concatenate(triangles).reshape(-1, 2), axis=0, return_inverse=True
    )
    tri = ids.reshape(-1, 3)
    a, b, c = xy[tri].transpose(1, 0, 2)
    u, v = b - a, c - a
    if np.any(u[:, 0] * v[:, 1] <= u[:, 1] * v[:, 0]):
        raise ValueError("표시 면의 반전 또는 퇴화")
    return {"origin": origin.tolist(), "xy": xy.tolist(), "triangles": tri.tolist()}
