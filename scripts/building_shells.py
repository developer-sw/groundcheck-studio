"""Geometry checks for an individual Studio shell, in metres.

Use *only* equal positions to join corners split at material/normal seams.
Rounding is an optional sensitivity experiment, never an acceptance rule.
"""

import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from itertools import pairwise

import numpy as np


def _components(adjacency):
    remaining = set(adjacency)
    count = 0
    while remaining:
        count += 1
        stack = [remaining.pop()]
        while stack:
            touched = set(adjacency[stack.pop()]) & remaining
            remaining.difference_update(touched)
            stack.extend(touched)
    return count


def _integer_points(points):
    # Every finite IEEE value is a dyadic fraction. A common power of two
    # allows exact tests for collinearity with integer operations, including
    # on very narrow corners and far from the modelling origin.
    ratios = [[float(v).as_integer_ratio() for v in pt] for pt in points]
    denominator = max(d for pt in ratios for _, d in pt)
    return [tuple(n * (denominator // d) for n, d in pt) for pt in ratios]


def _parallel(a, b, p):
    x, y, z = (q - r for q, r in zip(b, a, strict=True))
    u, v, w = (q - r for q, r in zip(p, a, strict=True))
    return x * v == y * u and y * w == z * v and z * u == x * w


def _t_junctions(points, edges):
    # Look only between the segment ends on its dominant axis. Exclude
    # endpoints and reject any point even slightly off the original line.
    by_axis = [sorted((p[i], j) for j, p in enumerate(points)) for i in range(3)]
    count = 0
    for u, v in edges:
        if u == v:
            continue
        a, b = points[u], points[v]
        axis = max(range(3), key=lambda i: abs(b[i] - a[i]))
        lo, hi = sorted((a[axis], b[axis]))
        ordered = by_axis[axis]
        left = bisect_right(ordered, (lo, len(points)))
        right = bisect_left(ordered, (hi, 0))
        for i in range(left, right):
            point = points[ordered[i][1]]
            if _parallel(a, b, point):
                count += 1
    return count


def connectivity(ids):
    """Report edges by *given* vertex identities, including raw accessor ids."""
    oriented = Counter()
    incidence = Counter()
    for a, b, c in ids:
        for edge in pairwise((a, b, c, a)):
            oriented[edge] += 1
            incidence[tuple(sorted(edge))] += 1
    return {
        "vertices": len({v for edge in incidence for v in edge}),
        "edges": len(incidence),
        "open": sum(v == 1 for v in incidence.values()),
        "multiple": sum(v > 2 for v in incidence.values()),
        "reused": sum(v - 1 for v in oriented.values()),
        "unbalanced": sum(
            a == b or oriented[a, b] != 1 or oriented[b, a] != 1 for a, b in incidence
        ),
    }


def _quality(vertices, ids):
    # Every vertex must have one connected ring of incident faces. Testing
    # the two half-edges alone would miss two bodies joined at a single point.
    points = _integer_points(vertices)
    links = defaultdict(lambda: defaultdict(set))
    adjacency = defaultdict(set)
    unique = set()
    degenerate = 0
    for f in ids:
        a, b, c = f
        unique.add(tuple(sorted(f)))
        degenerate += _parallel(points[a], points[b], points[c])
        for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
            links[u][v].add(w)
            links[u][w].add(v)
            adjacency[u].update((v, w))
    edges = [(u, v) for u, ns in adjacency.items() for v in ns if u < v]
    pinches = sum(
        any(len(ns) != 2 for ns in ring.values()) or _components(ring) != 1
        for ring in links.values()
    )
    return {
        "degenerate": degenerate,
        "duplicate": len(ids) - len(unique),
        "bad_vertex_links": pinches,
        "components": _components(adjacency),
        "t_junctions": _t_junctions(points, edges),
    }


def _winding(t):
    # Work relative to a common point for volume only. Do not re-centre or
    # snap individual zones, and do not discard small nonzero triangles.
    a, b, c = t.transpose(1, 0, 2)
    n = np.cross(b - a, c - a)
    area = np.linalg.norm(n, axis=1) / 2.0
    volume = math.fsum(np.einsum("ij,ij->i", a - a[0], n)) / 6.0
    return {
        "surface_m2": math.fsum(area),
        "volume_m3": volume,
        "min_face_m2": float(area.min()),
    }


def _indices(points):
    vertices, index = np.unique(points, axis=0, return_inverse=True)
    return vertices, index.reshape(-1, 3).tolist()


def inspect_shell(triangles, *, decimals=()):
    """Measure one exterior envelope assembled from all zones of one entity."""
    t = np.asarray(triangles, dtype=np.float64)
    if t.ndim != 3 or t.shape[1:] != (3, 3) or not len(t) or not np.isfinite(t).all():
        raise ValueError("Expected finite non-empty XYZ triangles.")
    positions = t.reshape(-1, 3)
    vertices, ids = _indices(positions)
    checks = connectivity(ids) | _quality(vertices, ids) | _winding(t)
    closed = (
        checks["components"] == 1
        and checks["volume_m3"] > 0
        and not any(
            checks[key]
            for key in (
                "unbalanced",
                "duplicate",
                "degenerate",
                "bad_vertex_links",
                "t_junctions",
            )
        )
    )
    sensitivity = []
    for places in decimals:
        if type(places) is not int or not 0 <= places <= 15:
            raise ValueError("Use 0 to 15 decimal places.")
        rounded, keys = _indices(np.round(positions, places))
        sensitivity.append(
            {
                "decimals": places,
                "merged_positions": len(vertices) - len(rounded),
                **connectivity(keys),
            }
        )
    return {"ok": closed, "triangles": len(t), **checks, "rounding_only": sensitivity}
