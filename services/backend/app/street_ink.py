"""Parametric sub-domains of registered plan ink, independent of drawing IDs.

Coincidence here is a roundoff check on finite source edges. Display
chords do not extend lines, close paths, or supply missing construction.
"""

import math
from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

import shapely as sh

from .annex_ink import _ring_area, _shape
from .boundary_math import cross, dot, minus
from .exterior_geometry import at, curve, flatten, length

JOIN = 1.0e-7
CHORD = 0.000025
MAX_EDGES = 40000
MAX_PROJECTED = 300000


def _require(ok):
    if not ok:
        raise ValueError("DXF_RESOURCE_LIMIT")


@dataclass(frozen=True, eq=False)
class Source:
    handle: str
    index: int
    info: dict

    @property
    def a(self):
        return self.info["start"]

    @property
    def b(self):
        return self.info["end"]

    def parameter(self, p):
        if math.dist(p, self.a) <= JOIN:
            return 0.0
        if math.dist(p, self.b) <= JOIN:
            return 1.0
        edge = self.info
        if "center" in edge:
            u, v = minus(self.a, edge["center"]), minus(p, edge["center"])
            w = edge["sweep_rad"]
            angle = math.atan2(cross(u, v), dot(u, v))
            t = (angle % math.copysign(math.tau, w)) / w
        else:
            u = minus(self.b, self.a)
            t = dot(u, minus(p, self.a)) / dot(u, u)
        if 0 <= t <= 1 and math.dist(p, at(edge, t)) <= JOIN:
            return t
        return None


@dataclass(frozen=True)
class Span:
    edge: Source
    start: float = 0.0
    stop: float = 1.0

    def reverse(self):
        return Span(self.edge, self.stop, self.start)

    def geometry(self):
        info = self.edge.info
        a, b = at(info, self.start), at(info, self.stop)
        if "center" in info:
            return curve(
                a, b, info["center"], info["sweep_rad"] * (self.stop - self.start)
            )
        return {"start": a, "end": b}

    def record(self):
        return {
            "handle": self.edge.handle,
            "edge": self.edge.index,
            "t0": self.start,
            "t1": self.stop,
            "points": flatten(self.geometry(), CHORD),
        }


def read_edges(doc, matrix):
    """Only horizontal, first-level plan evidence. Inspect no nested symbol or XREF."""
    sources = {}
    edges = []
    for ent in doc.modelspace().query("LWPOLYLINE LINE ARC"):
        if ent.dxftype() == "LINE":
            if abs(ent.dxf.start.z - ent.dxf.end.z) > JOIN:
                continue
        elif abs(ent.dxf.extrusion.normalize().z) < 1 - 1e-12:
            continue
        try:
            ink = _shape(ent, matrix)
        except (ValueError, ArithmeticError) as exc:
            if str(exc) == "DXF_RESOURCE_LIMIT":
                raise
            continue
        if not ink["edges"]:
            continue
        h = ink["handle"]
        row = {"source": ink}
        if ent.dxftype() == "LWPOLYLINE" and not ent.closed and len(ent):
            row["unused_end_bulge"] = float(ent[-1][4])
        sources[h] = row
        edges.extend(
            Source(h, i, e)
            for i, e in enumerate(ink["edges"])
            if e["kind"] in ("line", "arc") and length(e) > JOIN
        )
        _require(len(edges) <= MAX_EDGES)
    return sources, edges


def surfaces(boundary, braces=()):
    """Publish one face with exact area, a separate indexed display mesh and its source runs."""
    edges = [s.geometry() for s in boundary]
    error = max(
        math.dist(e["end"], f["start"]) for e, f in pairwise([*edges, edges[0]])
    )
    if error > JOIN:
        return None
    runs = [s.record() for s in boundary]
    ring = [tuple(p) for r in runs for p in r["points"][:-1]]
    _require(len(ring) < 16000)
    if len(ring) < 3 or len(set(ring)) != len(ring):
        return None
    polygon = sh.Polygon(ring)
    if not polygon.is_valid or polygon.area <= JOIN**2:
        return None
    ids = {p: i for i, p in enumerate(ring)}
    triangles = sh.constrained_delaunay_triangles(polygon)
    if not math.isclose(
        sum(q.area for q in triangles.geoms), polygon.area, abs_tol=1.0e-9
    ):
        return None
    label = polygon.representative_point()
    return {
        "edges": runs,
        "braces": [s.record() for s in braces],
        "triangles": [
            [ids[p] for p in list(tri.exterior.coords)[:3]] for tri in triangles.geoms
        ],
        "area_m2": _ring_area(edges),
        "gap_m": error,
        "anchor": [label.x, label.y],
    }


def _outside(edge, uses):
    last = 0
    for lo, hi in sorted(uses):
        if lo > last and (lo - last) * length(edge) > JOIN:
            yield last, lo
        last = max(last, hi)
    if last < 1 and (1 - last) * length(edge) > JOIN:
        yield last, 1.0


def collect(sources, features):
    """Split the old background only where active plan geometry replaces it."""
    by_source = defaultdict(lambda: defaultdict(list))
    for feature in features:
        for part in feature["parts"]:
            for run in part["edges"] + part["braces"]:
                by_source[run["handle"]][run["edge"]].append(
                    sorted((run["t0"], run["t1"]))
                )
        for run in feature["coincident"]:
            by_source[run["handle"]][run["edge"]].append(sorted((run["t0"], run["t1"])))
    projected = 0
    result = []
    for key, used in by_source.items():
        value = sources[key]
        full = []
        rest = []
        for i, edge in enumerate(value["source"]["edges"]):
            if edge["kind"] not in ("line", "arc"):
                continue
            whole = flatten(edge, CHORD)
            full.extend(whole[:-1])
            projected += len(whole)
            _require(projected <= MAX_PROJECTED)
            for a, b in _outside(edge, used[i]):
                part = Span(Source(key, i, edge), a, b)
                vertices = flatten(part.geometry(), CHORD)
                rest.append(vertices)
                projected += len(vertices)
                _require(projected <= MAX_PROJECTED)
        full.append(value["source"]["edges"][-1]["end"])
        result.append({**value, "points": full, "remainder": rest})
    return result
