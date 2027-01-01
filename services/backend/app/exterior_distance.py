"""Metric distances to finite CAD curves. Index chords are only a broad phase."""

import math
from dataclasses import dataclass
from itertools import pairwise

from shapely.geometry import LineString, Point

from .exterior_geometry import at, delta

# Numerical noise at coincident endpoints, not a drawing or search tolerance.
NOISE_M = 1e-10


def _fraction(edge, direction):
    """Return the oriented parameter only if the ray lies on the finite arc."""
    x, y = direction
    if x == y == 0:
        return None
    ax, ay = delta(edge["start"], edge["center"])
    sweep = edge["sweep_rad"]
    angle = math.atan2(ax * y - ay * x, ax * x + ay * y)
    if sweep < 0:
        angle = -angle
    if angle < 0:
        angle += math.tau
    if angle <= abs(sweep):
        return angle / abs(sweep)
    return None


def _closest(edge, point):
    a, b = edge["start"], edge["end"]
    if "center" in edge:
        u = _fraction(edge, delta(point, edge["center"]))
        if u is None:
            return min((a, b), key=lambda q: math.dist(q, point))
        return at(edge, u)
    dx, dy = delta(b, a)
    x, y = delta(point, a)
    squared = dx * dx + dy * dy
    return at(edge, (x * dx + y * dy) / squared) if squared else a


def _arc_segment(edge, a, b):
    # Minima on either finite endpoint, at an actual intersection, or where
    # both interior tangents are parallel. Never extend a segment or the arc.
    d = min(math.dist(p, _closest(edge, p)) for p in (a, b))
    line = {"start": a, "end": b}
    for p in (edge["start"], edge["end"]):
        d = min(d, math.dist(p, _closest(line, p)))
    span = math.dist(a, b)
    if not span or d <= NOISE_M:
        return d
    dx, dy = delta(b, a)
    ux, uy = dx / span, dy / span
    x, y = delta(a, edge["center"])
    station = -(x * ux + y * uy)
    offset = -x * uy + y * ux
    r = edge["radius_m"]
    # Test the two circle intersections in the center's local frame.
    if abs(offset) <= r:
        step = math.sqrt((r - abs(offset)) * (r + abs(offset)))
        for s in (-step, step):
            if 0 <= station + s <= span:
                ray = (s * ux - offset * uy, s * uy + offset * ux)
                if _fraction(edge, ray) is not None:
                    return 0.0
    if 0 <= station <= span:
        for sign in (-1, 1):
            if _fraction(edge, (-sign * uy, sign * ux)) is not None:
                d = min(d, abs(offset - sign * r))
    return d


def _rings(area):
    for polygon in getattr(area, "geoms", (area,)):
        yield polygon.exterior
        yield from polygon.interiors


@dataclass
class GapBudget:
    """Bound narrow-phase work for the entire review, including repeated arcs."""

    remaining: int = 1_500_000

    def _take(self, n):
        self.remaining -= n
        if self.remaining < 0:
            raise ValueError("DXF_RESOURCE_LIMIT")

    def closest(self, path, point):
        self._take(len(path["edges"]))
        return min(
            (_closest(edge, point) for edge in path["edges"]),
            key=lambda q: math.dist(q, point),
        )

    def distance(self, path, shape, area):
        edges = path["edges"]
        self._take(len(edges))
        if not any("center" in e for e in edges) and all(
            a["end"] == b["start"] for a, b in pairwise(edges)
        ):
            return shape.distance(area)
        best = math.inf
        for edge in edges:
            if "center" not in edge:
                gap = LineString([edge["start"], edge["end"]]).distance(area)
            elif area.covers(Point(edge["start"])):
                return 0.0
            else:
                gap = math.inf
                for ring in _rings(area):
                    self._take(len(ring.coords) - 1)
                    for a, b in pairwise(ring.coords):
                        gap = min(gap, _arc_segment(edge, a, b))
                        if gap <= NOISE_M:
                            return 0.0
            best = min(best, gap)
            if best <= NOISE_M:
                return 0.0
        return best
