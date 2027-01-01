"""Context beside a proposed cut. Nothing here changes measured shared linework."""

import math
from itertools import pairwise

from shapely import LineString, Polygon, STRtree, union_all

from .cad_height_lines import EPS_M, EvidenceLimit, _at, _direction, _place, _project
from .source_spatial import project_xy

# This is a search radius for *nearby* counterexamples, never a snap distance.
NEARBY_M = 0.1
# Smaller discrepancies are still reported in the coverage difference.
PROJECTION_REVIEW_M = 0.01
MAX_CONTEXT_LINES = 2048


def _faces(shape):
    if isinstance(shape, Polygon):
        if not shape.is_empty and shape.area > EPS_M**2:
            yield shape
    else:
        for child in getattr(shape, "geoms", ()):
            yield from _faces(child)


def _rings(poly):
    return [[list(p) for p in ring.coords] for ring in (poly.exterior, *poly.interiors)]


def _coverage(face, hull, cut):
    """Report hull mismatch independently of the extreme transverse supports.

    The convex hull is a placement diagnostic, not a replacement footprint.
    Keep the source face intact and split off only parts outside the measured
    side limits of this particular insert, perpendicular to the label order.
    """
    origin = cut["points"][0]
    direction = _direction(*cut["points"])
    normal = [direction[1], -direction[0]]
    distances = [_project(p, origin, direction) for p in hull.exterior.coords]
    lo, hi = min(distances), max(distances)
    side = face.length
    band = Polygon(
        [
            _at(_at(origin, direction, u), normal, v)
            for u, v in ((lo, side), (hi, side), (hi, -side), (lo, -side))
        ]
    )
    bays = []
    for part in _faces(face.difference(band)):
        values = [_project(p, origin, direction) for p in part.exterior.coords]
        depth = max(lo - min(values), max(values) - hi)
        if depth > PROJECTION_REVIEW_M:
            bays.append({"rings": _rings(part), "depth_m": depth, "area_m2": part.area})
    return {
        "footprint_overlap_m2": face.intersection(hull).area,
        "missing_m2": face.difference(hull).area,
        "mismatch_rings": [_rings(p) for p in _faces(face.difference(hull))],
        "projections": bays,
    }


def projection_parts(projections, zones):
    """Derive the portions highlighted on each roof from this exact partition."""
    pieces = []
    for zone in zones:
        face = Polygon(zone["rings"][0], zone["rings"][1:])
        for bay in projections:
            footprint = Polygon(bay["rings"][0], bay["rings"][1:])
            for part in _faces(face.intersection(footprint)):
                pieces.append({"zone_id": zone["zone_id"], "rings": _rings(part)})
    return pieces


def model_index(items, matrix):
    lines = []
    for item in items:
        attrs, shape = item["attributes"], item["geometry"]
        if (
            not shape
            or attrs.get("space") != "model"
            or attrs.get("unsupported")
            or attrs.get("entity_type") not in {"LINE", "POLYLINE", "LWPOLYLINE"}
            or attrs.get("curve_tolerance_source_units")
        ):
            continue
        rings = shape["rings"] if shape["type"] == "polygon" else [shape["coordinates"]]
        for ring in rings:
            points = [project_xy(matrix, p) for p in ring]
            for index, (a, b) in enumerate(pairwise(points)):
                if math.dist(a, b) > EPS_M:
                    lines.append(
                        {
                            "handle": item["key"],
                            "layer": item["layer"],
                            "points": [a, b],
                            "index": index,
                        }
                    )
    return STRtree([LineString(v["points"]) for v in lines]), lines


def _direct(index, key, shape, radius):
    tree, lines = index
    hits = tree.query(shape, predicate="dwithin", distance=radius)
    if len(hits) > MAX_CONTEXT_LINES:
        raise EvidenceLimit
    for idx in sorted(hits):
        if lines[idx]["handle"] != key:
            yield lines[idx].copy()


def _offset(edge, cut, n):
    start = cut["points"][0]
    a, b = [_project(p, start, n) for p in edge["points"]]
    if abs(a - b) <= EPS_M:
        edge["offset_m"] = (a + b) / 2


def _nearby(paths, matrix, transform, cut, n, hatch):
    start, end = cut["points"]
    d = _direction(start, end)
    for path in paths:
        points = [_place(p, transform, matrix) for p in path["points"]]
        for index, (a, b) in enumerate(pairwise(points)):
            if abs(_project(a, b, n)) > EPS_M:
                continue
            lo, hi = sorted(_project(q, start, d) for q in (a, b))
            if min(math.dist(start, end), hi) - max(lo, 0) <= EPS_M:
                continue
            offset = _project(a, start, n)
            if abs(offset) > NEARBY_M or (not hatch and abs(offset) <= EPS_M):
                continue
            yield {
                "handle": path["handle"],
                "layer": path["layer"],
                "index": index,
                "points": [a, b],
                "offset_m": offset,
            }


def add_context(proposal, face, hull, paths, hatches, index, matrix):
    proposal.update(_coverage(face, hull, proposal["cuts"][0]))
    transform = proposal["insert"]["transform"]
    key = proposal["handle"]
    n = proposal["offset_direction"]
    bays = [Polygon(v["rings"][0], v["rings"][1:]) for v in proposal["projections"]]
    proposal["projection_lines"] = (
        list(_direct(index, key, union_all(bays), EPS_M)) if bays else []
    )
    count = len(proposal["projection_lines"])
    for cut in [*proposal["cuts"], *proposal["seams"]]:
        cut["model_lines"] = list(
            _direct(index, key, LineString(cut["points"]), NEARBY_M)
        )
        for edge in cut["model_lines"]:
            _offset(edge, cut, n)
        cut["hatches"] = list(_nearby(hatches, matrix, transform, cut, n, True))
        cut["parallels"] = list(_nearby(paths, matrix, transform, cut, n, False))
        count += sum(len(cut[k]) for k in ("model_lines", "hatches", "parallels"))
        if count > MAX_CONTEXT_LINES:
            raise EvidenceLimit


def direct_evidence(proposal):
    yield from proposal.get("projection_lines", ())
    for cut in [*proposal["cuts"], *proposal["seams"]]:
        yield from cut.get("model_lines", ())
