"""Associate by finite traces, not by an insertion point inside a tower."""

import math
from collections import defaultdict
from itertools import combinations, product

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from .exterior_distance import NOISE_M, GapBudget
from .exterior_geometry import INDEX_M, MATCH_M, delta, flatten, length, overlaps

# Inclusion is only a discovery window. The measured gap is always retained.
NEAR_M = 1.0
JOIN_M = 0.02
MAX_CANDIDATES = 150_000
ENDPOINTS = ("start", "end")


def _related(distance, by_projection):
    return {
        "distance_m": distance,
        "reason": "projection"
        if by_projection
        else "crosses"
        if distance == 0
        else "near"
        if distance <= NEAR_M + NOISE_M
        else "linked",
    }


def _tangents(indices, paths):
    """Discover individual straight to circular transitions, preserving both IDs."""
    lines = [i for i in indices if paths[i]["kind"] == "LINE"]
    arcs = [i for i in indices if paths[i]["kind"] == "ARC"]
    if len(lines) * len(arcs) > MAX_CANDIDATES:
        raise ValueError("DXF_RESOURCE_LIMIT")
    for i, j in product(lines, arcs):
        line, arc = (paths[q]["edges"][0] for q in (i, j))
        size = length(line)
        if size <= MATCH_M:
            continue
        ux, uy = (v / size for v in delta(line["end"], line["start"]))
        for a, b in product(ENDPOINTS, repeat=2):
            if math.dist(line[a], arc[b]) > MATCH_M:
                continue
            dx, dy = delta(arc[b], arc["center"])
            if abs(dx * ux + dy * uy) / arc["radius_m"] > 1e-5:
                continue
            yield (
                i,
                j,
                line["end" if a == "start" else "start"],
                arc["end" if b == "start" else "start"],
                ux,
                uy,
            )


def _profiles(indices, paths, eid, tree, budget):
    tangents = list(_tangents(indices, paths))
    if len(tangents) ** 2 > MAX_CANDIDATES:
        raise ValueError("DXF_RESOURCE_LIMIT")
    for a, b in combinations(tangents, 2):
        if a[0] == b[0] or a[1] == b[1] or abs(a[4] * b[5] - a[5] * b[4]) > 1e-5:
            continue
        axis = 1 if abs(a[5]) >= abs(a[4]) else 0
        lines = [paths[t[0]]["edges"][0] for t in (a, b)]
        low = max(min(e[k][axis] for k in ENDPOINTS) for e in lines)
        high = min(max(e[k][axis] for k in ENDPOINTS) for e in lines)
        if high - low <= MATCH_M:
            continue
        if abs(a[2][1 - axis] - b[2][1 - axis]) <= MATCH_M:
            continue
        sides = []
        for i, j, outer, other, _, _ in sorted((a, b), key=lambda t: t[2][1 - axis]):
            connections = []
            for part, point in (("line", outer), ("arc", other)):
                pt = Point(point)
                for idx in sorted(
                    tree.query(
                        pt, predicate="dwithin", distance=JOIN_M + INDEX_M + NOISE_M
                    )
                ):
                    path = paths[idx]
                    if idx in (i, j) or path["kind"] == "HATCH":
                        continue
                    near = budget.closest(path, point)
                    distance = math.dist(point, near)
                    if distance > JOIN_M + NOISE_M:
                        continue
                    gap = min(
                        math.dist(e[k], point) for e in path["edges"] for k in ENDPOINTS
                    )
                    connections.append(
                        {
                            "part": part,
                            "path_id": path["id"],
                            "point": point,
                            "nearest": list(near),
                            "gap_m": distance,
                            "vertex_gap_m": gap,
                        }
                    )
            sides.append(
                {
                    "line": paths[i]["id"],
                    "arc": paths[j]["id"],
                    "connections": connections,
                }
            )
        yield {
            "entity_id": eid,
            "axis": "Y" if axis else "X",
            "sides": sides,
            "straight_range": [low, high],
        }


def _green_matches(picked, green):
    """Intersect analytical finite domains. A nearby leader is not support."""
    rows, boxes, matches = [], [], []
    from shapely.geometry import box

    def extent(edge):
        if "center" in edge:
            x, y = edge["center"]
            r = edge["radius_m"]
            return box(x - r, y - r, x + r, y + r)
        return LineString([edge["start"], edge["end"]]).envelope

    for row in green:
        for i, edge in enumerate(row["edges"]):
            boxes.append(extent(edge))
            rows.append((row, i, edge))
    tree = STRtree(boxes)
    left = MAX_CANDIDATES
    linked = {}
    for path in picked:
        for j, edge in enumerate(path["edges"]):
            search = extent(edge).buffer(MATCH_M).envelope
            indices = sorted(tree.query(search))
            left -= len(indices)
            if left < 0:
                raise ValueError("DXF_RESOURCE_LIMIT")
            for idx in indices:
                row, i, target = rows[idx]
                for match in overlaps(edge, target):
                    linked[row["id"]] = row
                    matches.append(
                        {
                            "base_id": path["id"],
                            "base_edge": j,
                            "green_id": row["id"],
                            "green_edge": i,
                            **match,
                        }
                    )
    return linked, matches


def _line_index(paths):
    remaining, shapes = 750_000, []
    for path in paths:
        points = []
        for e in path["edges"]:
            p = flatten(e, INDEX_M)
            remaining -= len(p)
            if remaining < 0:
                raise ValueError("DXF_RESOURCE_LIMIT")
            points.extend(p)
        shapes.append(LineString(points))
    return shapes, STRtree(shapes)


def associate(base, green, buildings):
    paths = base["paths"]
    geometries, tree = _line_index(paths)
    path_index = {p["id"]: i for i, p in enumerate(paths)}
    footprints = {b.get("outline_handle") for b in buildings}
    proposals = []
    budget = GapBudget()
    shells = {}
    related, assigned, labels = defaultdict(list), defaultdict(list), defaultdict(list)
    if len(buildings) * (len(base["tiles"]) + len(base["notes"])) > MAX_CANDIDATES:
        raise ValueError("DXF_RESOURCE_LIMIT")
    remaining = MAX_CANDIDATES
    for b in buildings:
        eid = b["entity_id"]
        rings = b["geometry"]["rings"]
        shell = Polygon(rings[0], rings[1:])
        extensions = unary_union(
            [
                Polygon(r[0], r[1:])
                for p in b.get("projection_parts", [])
                for r in [p["rings"]]
            ]
        )
        shells[eid] = shell
        # Account for the maximum sag on either side of each index chord.
        nearby = tree.query(
            shell, predicate="dwithin", distance=NEAR_M + INDEX_M + NOISE_M
        )
        remaining -= len(nearby)
        if remaining < 0:
            raise ValueError("DXF_RESOURCE_LIMIT")

        distances = {
            int(i): budget.distance(paths[i], geometries[i], shell)
            for i in nearby
            if paths[i]["handle"] not in footprints
        }
        indices = {i for i, gap in distances.items() if gap <= NEAR_M + NOISE_M}
        if b.get("pilotis"):
            for profile in _profiles(sorted(indices), paths, eid, tree, budget):
                proposals.append(profile)
                for side in profile["sides"]:
                    indices.update(
                        path_index[c["path_id"]] for c in side["connections"]
                    )
        for i in sorted(indices):
            gap = distances.get(i)
            if gap is None:
                gap = budget.distance(paths[i], geometries[i], shell)
            projected = not extensions.is_empty and (
                budget.distance(paths[i], geometries[i], extensions) <= NEAR_M + NOISE_M
            )
            related[i].append({"entity_id": eid, **_related(gap, projected)})
        for tile in base["tiles"]:
            area = Polygon(tile["corners"])
            gap = shell.distance(area)
            if gap <= NEAR_M + NOISE_M:
                projected = (
                    not extensions.is_empty
                    and area.distance(extensions) <= NEAR_M + NOISE_M
                )
                assigned[tile["id"]].append(
                    {"entity_id": eid, **_related(gap, projected)}
                )
        for note in base["notes"]:
            pt = Point(note["point"])
            gap = shell.distance(pt)
            if gap <= (10 if b.get("pilotis") else NEAR_M) + NOISE_M:
                labels[note["id"]].append(
                    {
                        "entity_id": eid,
                        "distance_m": gap,
                        "reason": "text" if gap > 0 else "crosses",
                    }
                )
    picked = [{**paths[i], "relations": rel} for i, rel in sorted(related.items())]
    linked, matches = _green_matches(picked, green.get("paths", []))
    by_base = {row["id"]: row for row in picked}
    matches_by_target = defaultdict(set)
    for m in matches:
        matches_by_target[m["green_id"]].update(
            r["entity_id"] for r in by_base[m["base_id"]]["relations"]
        )
    green_shapes, _ = _line_index(linked.values())
    for row, shape in zip(linked.values(), green_shapes, strict=True):
        picked.append(
            {
                **row,
                "relations": [
                    {
                        "entity_id": eid,
                        "distance_m": budget.distance(row, shape, shells[eid]),
                        "reason": "partial",
                    }
                    for eid in sorted(matches_by_target[row["id"]])
                ],
            }
        )
    return {
        "paths": picked,
        "tiles": [
            {**x, "relations": assigned[x["id"]]}
            for x in base["tiles"]
            if x["id"] in assigned
        ],
        "notes": [
            {**n, "relations": labels[n["id"]]}
            for n in base["notes"]
            if n["id"] in labels
        ],
        "profiles": proposals,
        "matches": matches,
        "xrefs": green.get("xrefs", []),
        "warnings": base.get("warnings", []) + green.get("warnings", []),
    }
