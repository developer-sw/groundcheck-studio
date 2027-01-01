"""Find bounded seat walls and individually braced annular bays at plan arrows.

A label alone gives no length, height or installation count. Share endpoints
on finite edges, never buffer a path into a replacement footprint.
"""

import math
from collections import defaultdict
from itertools import pairwise

import shapely as sh

from .boundary_math import cross, minus
from .exterior_geometry import at, flatten, length, overlaps
from .street_ink import CHORD, JOIN, MAX_PROJECTED, Span, _require, surfaces


class PlanIndex:
    """Spatial filter only. Acceptance uses the original line/arc equations."""

    def __init__(self, edges):
        self.edges = edges
        paths = []
        total = 0
        for edge in edges:
            line = flatten(edge.info, 0.001)
            total += len(line)
            _require(total <= MAX_PROJECTED)
            paths.append(sh.LineString(line))
        self.index = sh.STRtree(paths)

    def near(self, p, radius):
        return [
            self.edges[i]
            for i in sorted(
                self.index.query(
                    sh.Point(p), predicate="dwithin", distance=radius + 0.001
                )
            )
        ]


def _fragments(edges):
    """Node shared endpoints and T-junctions, leaving unmarked crosses alone."""
    all_points = [tuple(p) for e in edges for p in (e.a, e.b)]
    index = sh.STRtree(sh.points(all_points))
    checked = 0
    vertices = {}
    for e in edges:
        line = sh.LineString(flatten(e.info, 0.001))
        hits = index.query(line, predicate="dwithin", distance=0.001 + JOIN)
        checked += len(hits)
        _require(checked <= MAX_PROJECTED)
        nodes = {}
        for n in sorted(hits):
            p = all_points[n]
            t = e.parameter(p)
            if t is None:
                continue
            if n not in vertices:
                group = index.query(sh.Point(p), predicate="dwithin", distance=JOIN)
                target = all_points[min(group)]
                for j in group:
                    if math.dist(all_points[j], target) <= JOIN:
                        vertices[j] = target
            v = vertices.get(n, p)
            if v not in nodes or t in (0.0, 1.0):
                nodes[v] = t
        for (p, t), (q, u) in pairwise(sorted(nodes.items(), key=lambda pair: pair[1])):
            if (u - t) * length(e.info) > JOIN:
                yield p, q, Span(e, t, u)


def _loops(edges, tip):
    # Polygonize only these source fragments. The lookup also rejects
    # ambiguous traversals where two sources cover the same fragment.
    refs = defaultdict(list)
    paths = []
    size = 0
    for p, q, span in _fragments(edges):
        points = [p, *[tuple(x) for x in flatten(span.geometry(), CHORD)[1:-1]], q]
        size += len(points)
        _require(size <= MAX_PROJECTED)
        paths.append(sh.LineString(points))
        for a, b in pairwise(points):
            refs[a, b].append(span)
            refs[b, a].append(span.reverse())
    for poly in sh.polygonize(paths).geoms:
        if (
            not poly.contains(tip)
            or poly.interiors
            or poly.exterior.distance(tip) <= CHORD
        ):
            continue
        walk = []
        for a, b in pairwise(poly.exterior.coords):
            matches = refs[a, b]
            if len(matches) != 1:
                break
            if not walk or walk[-1] != matches[0]:
                walk.append(matches[0])
        else:
            if len(walk) > 1 and walk[0] == walk[-1]:
                walk.pop()
            yield walk


def _spacing(a, b):
    if "center" in a or "center" in b:
        if (
            "center" in a
            and "center" in b
            and math.dist(a["center"], b["center"]) <= JOIN
            and a["sweep_rad"] * b["sweep_rad"] < 0
        ):
            return abs(a["radius_m"] - b["radius_m"])
    else:
        u = minus(a["end"], a["start"])
        v = minus(b["end"], b["start"])
        if (
            abs(cross(u, v)) <= JOIN * min(length(a), length(b))
            and sum(x * y for x, y in zip(u, v, strict=True)) < 0
        ):
            return abs(cross(u, minus(b["start"], a["start"]))) / length(a)
    return None


def _wall_width(walk):
    # Two straight ends and a matched pair of rails on each leg. Allow
    # oblique cut-offs but require at least one measured normal return.
    if not 4 <= len(walk) <= 64 or len(walk) % 2:
        return None
    edges = [s.geometry() for s in walk]
    middle = len(walk) // 2
    options = []
    for k in range(middle):
        seq = edges[k:] + edges[:k]
        if "center" in seq[0] or "center" in seq[middle]:
            continue
        width = min(length(seq[0]), length(seq[middle]))
        if sum(map(length, seq[1:middle])) <= width:
            continue
        if all(
            (d := _spacing(seq[j], seq[-j])) is not None and abs(d - width) <= JOIN
            for j in range(1, middle)
        ):
            options.append(width)
    return options[0] if len(options) == 1 else None


def seat_wall(edges, tip):
    for loop in _loops(edges, sh.Point(tip)):
        width = _wall_width(loop)
        if width is None:
            continue
        face = surfaces(loop)
        if face:
            yield {
                "kind": "seat_wall",
                "width_m": width,
                "parts": [face],
                "coincident": [],
            }


def _radial(r, c, u):
    return [c[0] + r * u[0], c[1] + r * u[1]]


def _rib(line, inner, outer):
    c = inner.info["center"]
    r, R = inner.info["radius_m"], outer.info["radius_m"]
    d = minus(max((line.a, line.b), key=lambda p: math.dist(c, p)), c)
    norm = math.hypot(*d)
    if norm < R - JOIN:
        return None
    unit = [v / norm for v in d]
    a, b = _radial(r, c, unit), _radial(R, c, unit)
    i, j = line.parameter(a), line.parameter(b)
    t, u = inner.parameter(a), outer.parameter(b)
    if None in (i, j, t, u):
        return None
    return t, u, Span(line, i, j)


def _cross(lines, a, b):
    hits = []
    for edge in lines:
        i, j = edge.parameter(a), edge.parameter(b)
        if i is not None and j is not None and i != j:
            hits.append(Span(edge, i, j))
    if len(hits) == 1:
        return hits[0]


def _bays(inner, outer, lines):
    ribs = [values for edge in lines if (values := _rib(edge, inner, outer))]
    w = inner.info["sweep_rad"]
    ribs.sort(key=lambda row: row[0], reverse=w < 0)
    # The defining inner arc terminates on the first and last ribs.
    if not 3 <= len(ribs) <= 65 or {ribs[0][0], ribs[-1][0]} != {0.0, 1.0}:
        return
    c = inner.info["center"]
    angle = math.atan2(*reversed(minus(at(inner.info, ribs[0][0]), c)))
    for (a, b, l), (x, y, r) in pairwise(ribs):
        turn = (x - a) * w
        if (
            not 0 < turn < math.pi
            or abs(turn - (y - b) * outer.info["sweep_rad"]) * outer.info["radius_m"]
            > JOIN
        ):
            return
        p, q = l.geometry(), r.geometry()
        cross1 = _cross(lines, p["start"], q["end"])
        cross2 = _cross(lines, p["end"], q["start"])
        if not (cross1 and cross2):
            return
        face = surfaces(
            [l, Span(outer, b, y), r.reverse(), Span(inner, x, a)], [cross1, cross2]
        )
        if not face:
            return
        face["angles_rad"] = [angle, angle + turn]
        angle += turn
        yield face


def radial_canopy(edges, tip):
    arcs = [e for e in edges if "center" in e.info]
    lines = [e for e in edges if "center" not in e.info]
    comparisons = 0
    for inner in arcs:
        c = inner.info["center"]
        r = inner.info["radius_m"]
        radial = math.dist(c, tip)
        if not r + CHORD < radial:
            continue
        if inner.parameter(_radial(r, c, [v / radial for v in minus(tip, c)])) is None:
            continue
        for outer in arcs:
            R = outer.info["radius_m"]
            if not radial + CHORD < R or math.dist(c, outer.info["center"]) > JOIN:
                continue
            comparisons += len(lines)
            _require(comparisons <= MAX_PROJECTED)
            parts = list(_bays(inner, outer, lines))
            if (
                not parts
                or abs(
                    sum(b["angles_rad"][1] - b["angles_rad"][0] for b in parts)
                    - abs(inner.info["sweep_rad"])
                )
                * r
                > JOIN
            ):
                continue
            hits = []
            for i, part in enumerate(parts):
                shape = sh.Polygon(
                    [p for run in part["edges"] for p in run["points"][:-1]]
                )
                if (
                    shape.contains(sh.Point(tip))
                    and shape.exterior.distance(sh.Point(tip)) > CHORD
                ):
                    hits.append(i)
            if len(hits) != 1:
                continue
            aliases = []
            for edge in arcs:
                if edge is inner:
                    continue
                for section in overlaps(inner.info, edge.info):
                    if section["offset_m"] <= JOIN:
                        aliases.append(
                            Span(
                                edge, section["green_from"], section["green_to"]
                            ).record()
                        )
            yield {
                "kind": "radial_canopy",
                "parts": parts,
                "coincident": aliases,
                "tip_part": hits[0],
                "center": c,
                "inner_radius_m": r,
                "outer_radius_m": R,
                "width_m": R - r,
            }
