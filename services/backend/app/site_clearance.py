"""Diagnostics on finite source edges, independent of rendered tessellation."""

import cmath
import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np

# Roundoff only. The display chord tolerance must never close measured gaps.
NUMERIC_M = 1e-8


@dataclass(frozen=True)
class Edge:
    owner: str
    index: int
    a: complex
    b: complex
    center: complex | None
    sweep: float

    def closest(self, point):
        options = [(abs(point - self.a), 0.0), (abs(point - self.b), 1.0)]
        c = self.center
        if c is not None and self.a != c:
            angle = cmath.phase((point - c) / (self.a - c))
            t = (angle % math.copysign(math.tau, self.sweep)) / self.sweep
            if 0 < t < 1:
                options.append((abs(abs(point - c) - abs(self.a - c)), t))
        elif self.a != self.b:
            t = ((point - self.a) / (self.b - self.a)).real
            if 0 < t < 1:
                options.append((abs(point - (self.a + t * (self.b - self.a))), t))
        return min(options)


def _read(e, frame, path):
    matrix = np.asarray(frame["transform"]).reshape(3, 4)

    def xy(v):
        x, y = matrix[:2, :3] @ np.asarray(v) + matrix[:2, 3]
        return complex(x, y)

    if e.dxftype() == "LINE":
        return [Edge(path, 0, xy(e.dxf.start), xy(e.dxf.end), None, 0)], False
    if e.dxftype() != "LWPOLYLINE":
        return None
    ocs = e.ocs()
    left = xy(ocs.ux) - xy((0, 0, 0))
    right = xy(ocs.uy) - xy((0, 0, 0))
    oriented = left.conjugate() * right
    same = (
        abs(oriented.real) <= abs(oriented) * 1.0e-9
        and math.isclose(abs(left), abs(right), rel_tol=1.0e-9)
        and oriented.imag != 0
    )
    sign = 1 if oriented.imag > 0 else -1
    points = [
        (xy(ocs.to_wcs((x, y, e.dxf.elevation))), s * sign)
        for x, y, s in e.get_points("xyb")
    ]
    if not points:
        return None
    if e.is_closed:
        points.append(points[0])
    edges = []
    for j, ((a, bulge), (b, _)) in enumerate(pairwise(points)):
        if a == b:
            continue
        center = None
        if bulge:
            if not same:
                return None
            center = (a + b) / 2 + 1j * (b - a) * (1 - bulge * bulge) / (4 * bulge)
        edges.append(Edge(path, j, a, b, center, 4 * math.atan(bulge)))
    return edges, e.is_closed


def examine(entries):
    """Nearest different *occurrence*, including a projection within an arc.

    Unsupported (for instance, elliptical after anisotropic scaling) must
    not become a false gap. The original strokes remain selectable.
    """
    edges = []
    ends = []
    for e, frame in entries:
        path = frame["path"] + "/" + e.dxf.handle
        data = _read(e, frame, path)
        if not data:
            return None
        parts, closed = data
        edges.extend(parts)
        if len(edges) > 600 or not parts:
            return None
        if not closed:
            ends.extend(
                [(path, 0, parts[0].a, parts[-1].b), (path, 1, parts[-1].b, parts[0].a)]
            )
    results = []
    for path, k, pt, other in ends:
        options = [(*s.closest(pt), s) for s in edges if s.owner != path]
        if not options:
            results.append(
                {
                    "path": path,
                    "end": k,
                    "relation": "isolated",
                    "gap_m": abs(pt - other),
                }
            )
            continue
        gap, t, s = min(options, key=lambda x: x[0])
        interior = min(abs(s.a - pt), abs(s.b - pt)) > NUMERIC_M
        relation = (
            "gap" if gap > NUMERIC_M else ("interior" if interior else "endpoint")
        )
        results.append(
            {
                "path": path,
                "end": k,
                "target": s.owner,
                "edge": s.index,
                "arc": s.center is not None,
                "t": t,
                "gap_m": gap,
                "relation": relation,
            }
        )
    return results
