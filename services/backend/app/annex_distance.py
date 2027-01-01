"""Measure a review band, without buffering a chord approximation or snapping it."""

import math
from itertools import pairwise

from .exterior_distance import _closest
from .exterior_geometry import at, delta, length


def _intervals(line, edge, radius):
    """Clip a finite straight test edge against a capsule or annular sector.

    In line-local coordinates every offset is a line or a circle. Between
    consecutive crossings a single finite-edge test classifies the interval.
    End caps also cover zero-length source chords.
    """
    origin = line["start"]
    size = length(line)
    if not size:
        return
    ux, uy = (v / size for v in delta(line["end"], origin))
    cuts = {0.0, size}

    def local(point):
        x, y = delta(point, origin)
        return x * ux + y * uy, y * ux - x * uy

    def circle(center, r):
        x, y = center
        if abs(y) <= r:
            chord = math.sqrt((r - abs(y)) * (r + abs(y)))
            cuts.update((x - chord, x + chord))

    def sides(a, b, r):
        x, y = a
        dx, dy = delta(b, a)
        if dy:
            t = x - y * dx / dy
            shift = r * math.hypot(dx, dy) / dy
            cuts.update((t - shift, t + shift))

    a, b = local(edge["start"]), local(edge["end"])
    circle(a, radius)
    circle(b, radius)
    if "center" in edge:
        c = local(edge["center"])
        circle(c, edge["radius_m"] + radius)
        if edge["radius_m"] > radius:
            circle(c, edge["radius_m"] - radius)
        sides(c, a, 0)
        sides(c, b, 0)
    else:
        sides(a, b, radius)
    cuts = sorted(x for x in cuts if 0 <= x <= size)
    for lo, hi in pairwise(cuts):
        p = at(line, (lo + hi) / (2 * size))
        if math.dist(p, _closest(edge, p)) <= radius + 1e-12:
            yield lo, hi


def compare_band(subject, neighbors, threshold_m):
    """Union on each test segment; multiple neighboring paths count once."""
    if any(e["kind"] != "line" for e in subject) or any(
        e["kind"] not in ("line", "arc", "zero")
        for path in neighbors.values()
        for e in path
    ):
        return None
    spans, paths, lengths = [], set(), []
    for side in subject:
        intervals = []
        for path, edges in neighbors.items():
            for edge in edges:
                for lo, hi in _intervals(side, edge, threshold_m):
                    intervals.append((lo, hi))
                    paths.add(path)
        union = []
        for lo, hi in sorted(intervals):
            if union and union[-1][1] >= lo:
                union[-1][1] = max(union[-1][1], hi)
            else:
                union.append([lo, hi])
        for lo, hi in union:
            spans.append([at(side, t / length(side)) for t in (lo, hi)])
            lengths.append(hi - lo)
    return {
        "threshold_m": threshold_m,
        "length_m": math.fsum(lengths),
        "paths": sorted(paths),
        "spans": spans,
    }
