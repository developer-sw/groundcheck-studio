"""Read shared, straight block edges as *evidence*, never as approved storey limits.

Operate on the v3 definition DAG. Only an actual placement enclosing the mapped
labels competes, and its straight segments are tested in the project frame.
"""

import math
from collections import defaultdict
from itertools import pairwise

from shapely import LineString, MultiPoint, Polygon, STRtree
from shapely.errors import GEOSException

from .adapters.dxf_area_review import MAX_PAIRS
from .cad_store import MAX_GRAPH_PATHS, _multiply
from .source_spatial import project_xy
from .store import digest

# Numerical coincidence of *source linework* only. This never authorizes an
# endpoint repair, extends short evidence or implies survey accuracy.
EPS_M = 1e-7
MAX_SHARED = 512
MAX_PROJECTED = 1_000_000
PARALLEL_EPS = 1e-8


class EvidenceLimit(Exception):
    pass


def _placements(items, definitions):
    def visit(ref, path, matrix):
        key = ref.get("definition_id")
        if ref.get("cad_role") != "instance" or key not in definitions:
            return
        yield key, path, matrix
        for child in definitions[key]["placements"]:
            marker = child["handle"]
            if "array_index" in child:
                row, col = child["array_index"]
                marker += f"@{row},{col}"
            yield from visit(
                child, [*path, marker], _multiply(child["transform"], matrix)
            )

    count = 0
    for item in items:
        ref = item["attributes"]
        if (
            ref.get("space") != "model"
            or not item["geometry"]
            or ref.get("cad_role") != "instance"
        ):
            continue
        for key, path, matrix in visit(ref, [item["key"]], ref["transform"]):
            count += 1
            if count > MAX_GRAPH_PATHS:
                raise EvidenceLimit
            yield {
                "handle": ref["handle"],
                "key": item["key"],
                "definition_id": key,
                "insert_path": path,
                "transform": matrix,
            }


def _place(p, transform, matrix):
    # DXF block matrices are row-vector local → parent, including base point.
    # The calibrated source → project transform uses column vectors.
    x, y, z = p
    t = transform
    return project_xy(
        matrix,
        (
            x * t[0] + y * t[4] + z * t[8] + t[12],
            x * t[1] + y * t[5] + z * t[9] + t[13],
        ),
    )


def _project(point, start, vector):
    return (point[0] - start[0]) * vector[0] + (point[1] - start[1]) * vector[1]


def _at(origin, direction, distance):
    return [origin[i] + direction[i] * distance for i in (0, 1)]


def _direction(a, b):
    length = math.dist(a, b)
    t = [(b[i] - a[i]) / length for i in (0, 1)]
    # Canonical +Y (horizontal +X). Avoid comparing absolute components:
    # near 45 degrees roundoff would reverse some collinear source segments.
    if t[1] < -PARALLEL_EPS or (abs(t[1]) <= PARALLEL_EPS and t[0] < 0):
        return [-t[0], -t[1]]
    return t


def _normal(t):
    return [t[1], -t[0]]


def _shared(paths, matrix, insert, kinds):
    edges, attrs = [], []
    for path in paths:
        points = [_place(p, insert["transform"], matrix) for p in path["points"]]
        for index, (a, b) in enumerate(pairwise(points)):
            if math.dist(a, b) > EPS_M:
                edges.append(LineString([a, b]))
                attrs.append((path["handle"], index, path["layer"]))
    index = STRtree(edges)
    examined = 0
    for i, edge in enumerate(edges):
        hits = index.query(edge, predicate="dwithin", distance=EPS_M)
        examined += len(hits)
        if examined > MAX_PAIRS:
            raise EvidenceLimit
        a, b = edge.coords
        direction = _direction(a, b)
        n = _normal(direction)
        start, end = sorted([0, _project(b, a, direction)])
        for j in sorted(hits):
            if i >= j or attrs[i][0] == attrs[j][0]:
                continue
            other = edges[j].coords
            if any(abs(_project(p, a, n)) > EPS_M for p in other):
                continue
            low, high = sorted(_project(p, a, direction) for p in other)
            low, high = max(low, start), min(end, high)
            if high - low <= EPS_M:
                continue
            handles, indices, layers = zip(attrs[i], attrs[j], strict=True)
            yield {
                "points": [_at(a, direction, low), _at(a, direction, high)],
                "handles": list(handles),
                "indices": list(indices),
                "layers": list(layers),
                "types": [kinds[h] for h in handles],
            }


def _axes(segments):
    axes = []
    for count, segment in enumerate(segments, 1):
        if count > MAX_SHARED:
            raise EvidenceLimit
        a, b = segment["points"]
        for start, direction, group in axes:
            if all(
                abs(_project(p, start, _normal(direction))) <= EPS_M for p in (a, b)
            ):
                group.append(segment)
                break
        else:
            axes.append((a, _direction(a, b), [segment]))
    return axes


def _boundary(face, origin, direction, group, identity):
    # Use only a single continuous section of the footprint. Never bridge a
    # courtyard, a second wing or an interval with missing source linework.
    distance = math.dist(origin, face.exterior.coords[0]) + face.length
    line = LineString([_at(origin, direction, d) for d in (-distance, distance)])
    cut = line.intersection(face)
    if (
        not isinstance(cut, LineString)
        or cut.length <= EPS_M
        or cut.intersection(face.boundary).length > EPS_M
    ):
        return
    start, end = cut.coords[0], cut.coords[-1]
    intervals = sorted(
        sorted(_project(p, start, direction) for p in s["points"]) for s in group
    )
    lo, hi = intervals[0]
    for left, right in intervals[1:]:
        if left > hi + EPS_M:
            return
        hi = max(hi, right)
    covered = min(cut.length, hi) - max(0, lo)
    # At least one end must reach the perimeter. Both corrections are
    # retained, with positive length for inferred extensions and negative
    # length for trimming; neither changes a raw SourceFeature.
    if covered <= EPS_M or (lo > EPS_M and hi < cut.length - EPS_M):
        return
    delta = [lo, cut.length - hi]
    signature = sorted((s["handles"], s["indices"]) for s in group)
    return {
        "boundary_id": "edge_" + digest([identity, signature])[:24],
        "points": [list(start), list(end)],
        "segments": group,
        "delta_m": delta,
        "offset_m": 0,
        "supported_m": covered,
        "extension_m": sum(max(0, d) for d in delta),
        "trim_m": sum(max(0, -d) for d in delta),
    }


def _choices(face, labels, axes, identity):
    # Scan each direction independently. A cut must separate strict label
    # supports, not just the midpoints of two ALIGNED/FIT baselines.
    groups = []
    for origin, direction, members in axes:
        boundary = _boundary(face, origin, direction, members, identity)
        if not boundary:
            continue
        for axis, boundaries in groups:
            if math.dist(axis, direction) <= PARALLEL_EPS:
                boundaries.append(boundary)
                break
        else:
            groups.append((direction, [boundary]))
    for axis, boundaries in groups:
        n = _normal(axis)
        start = boundaries[0]["points"][0]
        ordered = sorted(labels, key=lambda r: _project(r["point"], start, n))
        between = defaultdict(list)
        for boundary in boundaries:
            pos = boundary["points"][0]
            left = 0
            for row in ordered:
                signed = [
                    _project(pt, pos, n) for pt in row.get("baseline", [row["point"]])
                ]
                if max(signed) < -EPS_M:
                    left += 1
                elif min(signed) <= EPS_M:
                    break
            else:
                between[left].append(boundary)
        cuts, seams, alternatives = [], [], []
        for rank, (a, b) in enumerate(pairwise(ordered), 1):
            options = sorted(between[rank], key=lambda r: -r["supported_m"])
            if a["floors"] == b["floors"]:
                seams.extend(options)  # no internal wall or split at equal levels
                continue
            if not options or (
                len(options) > 1
                and options[0]["supported_m"] - options[1]["supported_m"] <= EPS_M
            ):
                break
            # Longest measured common run is a proposal only. Do not silently
            # choose between equally supported lines or competing directions.
            cuts.append(options[0])
            alternatives.extend(options[1:])
        else:
            if cuts:
                yield {
                    "cuts": cuts,
                    "seams": seams,
                    "alternatives": alternatives,
                    "labels": ordered,
                }


def _marks(result, lookup, matrix, field):
    from .cad_buildings import _labels

    marks = []
    for eid in getattr(result, field + "_ids"):
        item = lookup[eid]
        attrs = item["attributes"]
        numbers, floors, _ = _labels(item["quote"])
        values = numbers if field == "number" else floors
        if len(values) != 1:
            return []
        mark = {
            "handle": item["key"],
            "layer": item["layer"],
            "point": project_xy(matrix, attrs["source_anchor"]),
            "alignment": attrs.get("text_alignment"),
            "quote": item["quote"],
            "number" if field == "number" else "floors": next(iter(values)),
        }
        if baseline := attrs.get("source_baseline"):
            mark["baseline"] = [project_xy(matrix, xy) for xy in baseline]
        marks.append(mark)
    return marks


def _proposals(parsed, reviews, matrix, evidence_id, sid, cid):
    items = parsed["items"]
    lookup = {evidence_id(i["key"]): i for i in items if i["quote"]}
    candidates = []
    for item in items:
        key = item["key"]
        result = reviews.get(key)
        if (
            not result
            or result.warnings != {"BUILDING_FLOOR_CONFLICT"}
            or result.closure
        ):
            continue
        labels = _marks(result, lookup, matrix, "floor")
        numbers = _marks(result, lookup, matrix, "number")
        if not labels or not numbers:
            continue
        rings = [
            [project_xy(matrix, p) for p in ring] for ring in item["geometry"]["rings"]
        ]
        face = Polygon(rings[0], rings[1:])
        marks = MultiPoint(
            [xy for m in [*labels, *numbers] for xy in m.get("baseline", [m["point"]])]
        )
        candidates.append((key, rings, face, labels, numbers, marks))
    if not candidates:
        return {}
    tree = STRtree([row[2] for row in candidates])
    kinds = parsed["cad_straight_paths"]
    definitions = parsed["cad_definitions"]
    eligible = {}
    checked = comparisons = 0
    matches = defaultdict(list)
    for insert in _placements(items, definitions):
        did = insert["definition_id"]
        if did not in eligible:
            paths = [p for p in definitions[did]["paths"] if p["handle"] in kinds]
            eligible[did] = paths, [p for path in paths for p in path["points"]]
        paths, points = eligible[did]
        if len(paths) < 2:
            continue
        checked += len(points)
        if checked > MAX_PROJECTED:
            raise EvidenceLimit
        hull = MultiPoint(
            [_place(p, insert["transform"], matrix) for p in points]
        ).convex_hull
        hits = tree.query(hull)
        comparisons += len(hits)
        if comparisons > MAX_PAIRS:
            raise EvidenceLimit
        axes = None
        for idx in hits:
            key, rings, face, labels, numbers, marks = candidates[idx]
            if len(matches[key]) > 1 or not hull.covers(marks):
                continue
            if axes is None:
                axes = _axes(_shared(paths, matrix, insert, kinds))
            checked += len(axes) * (len(labels) + sum(len(r) for r in rings))
            if checked > MAX_PROJECTED:
                raise EvidenceLimit
            for choice in _choices(face, labels, axes, (key, insert["insert_path"])):
                matches[key].append(
                    {
                        "source_version_id": sid,
                        "calibration_version_id": cid,
                        "handle": key,
                        "rings": rings,
                        "numbers": numbers,
                        "insert": insert.copy(),
                        **choice,
                    }
                )
                if len(matches[key]) > 1:
                    break
    return {key: group[0] for key, group in matches.items() if len(group) == 1}


def proposals(parsed, reviews, matrix, evidence_id, sid, cid):
    if (
        not matrix
        or not parsed.get("cad_straight_paths")
        or not any(r.warnings == {"BUILDING_FLOOR_CONFLICT"} for r in reviews.values())
    ):
        return {}
    try:
        proposals_by_key = _proposals(parsed, reviews, matrix, evidence_id, sid, cid)
    except (EvidenceLimit, GEOSException):
        # No partial search result may win by default.
        for result in reviews.values():
            if "BUILDING_FLOOR_CONFLICT" in result.warnings:
                result.warnings.add("BUILDING_ZONE_REVIEW_LIMIT")
        return {}
    for key, proposal in proposals_by_key.items():
        # Job-specific anchor UUIDs can change on a fresh review of the same
        # source. Bind the decision to immutable locators and geometry instead.
        proposal["basis_hash"] = digest(proposal)
        proposal["evidence_id"] = evidence_id(key)
        proposal["insert"]["evidence_id"] = evidence_id(proposal["insert"]["key"])
        for row in [*proposal["numbers"], *proposal["labels"]]:
            row["evidence_id"] = evidence_id(row["handle"])
    return proposals_by_key
