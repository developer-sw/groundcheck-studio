"""Measure placed plan strokes. A wall link has no power to author a wall."""

import math
from collections import defaultdict
from itertools import pairwise

import numpy as np
from shapely import LineString, MultiPoint, Polygon

from . import cad_facades as facade
from .cad_height_lines import EvidenceLimit, _at, _place, _project
from .height_zones import TRANSFER_EPS_M
from .store import digest

# Bound pair comparisons separately from DXF reader and placement budgets.
MAX_PAIRS = 2_000_000
MAX_EDGES = 30_000


def placed_path(raw, identity, transform, matrix):
    """Keep every source edge independent, including coincident endpoints."""
    edges = [
        {
            "index": pos,
            "points": [_place(p, transform, matrix) for p in edge["points"]],
            "curved": edge["curved"],
        }
        for pos, edge in enumerate(raw["edges"])
    ]
    start = edges[0]["points"][0]
    # A closed polyline has an explicit edge back to its first vertex.
    # Preserve the input endpoint, even for a final bulge and repeated point.
    last = (
        0
        if raw["closed"]
        and raw["kind"] in {"LWPOLYLINE", "POLYLINE", "HATCH"}
        and len(edges) > 1
        else -1
    )
    end = edges[-1]["points"][last]
    original = [raw["edges"][0]["points"][0], raw["edges"][-1]["points"][last]]
    warnings = list(raw["warnings"])
    # Apply only the linear parts to the original displacement. Subtracting
    # large translated coordinates would lose a nearly closed path's gap.
    delta = [b - a for a, b in zip(*original, strict=True)]
    dx, dy = [sum(delta[i] * transform[i * 4 + j] for i in range(3)) for j in (0, 1)]
    gap = math.hypot(matrix[0] * dx + matrix[1] * dy, matrix[3] * dx + matrix[4] * dy)
    if raw["closed"] is False and raw["kind"] != "LINE":
        warnings.append(
            "열린 원선입니다. 끝점 간격과 무관하게 폐합 변을 추가하지 않습니다."
        )
    if any(e["curved"] for e in edges):
        warnings.append("곡선은 분할해 표시합니다. 현을 외벽 지지선으로 쓰지 않습니다.")
    chains = [e["points"] for e in edges]
    if any(math.dist(a[-1], b[0]) > facade.EPS for a, b in pairwise(chains)) or (
        raw["kind"] == "HATCH" and raw["closed"] is None and gap > facade.EPS
    ):
        warnings.append("연결되지 않는 끝점이 있습니다. 간격을 보정하지 않았습니다.")
    elif not LineString([start, *(p for chain in chains for p in chain[1:])]).is_simple:
        warnings.append("자기 교차 또는 중복 구간이 있습니다. 면 채택은 보류합니다.")
    if any(
        math.dist(a, b) < facade.MIN_RUN for chain in chains for a, b in pairwise(chain)
    ):
        warnings.append("매우 짧거나 겹치는 정점이 있습니다. 원문 순서를 보존합니다.")
    return {
        **raw,
        "id": "stroke-" + digest([*identity, raw["handle"], raw["loop"]])[:32],
        "role": "hatch" if raw["kind"] == "HATCH" else "interior",
        "edges": edges,
        "ends": [start, end],
        "definition_ends": original,
        "gap_m": gap,
        "warnings": warnings,
        "supports": [],
    }


def _hatch_matches(paths):
    # Only compare actual straight edge pairs, never connect disconnected rings.
    hatches = [
        (path["id"], e)
        for path in paths
        if path["role"] == "hatch"
        for e in path["edges"]
        if not e["curved"]
    ]
    if not hatches:
        return
    remaining = MAX_EDGES
    targets = np.asarray([e["points"] for _, e in hatches])
    for path in paths:
        if path["role"] == "hatch":
            continue
        for edge in path["edges"]:
            if edge["curved"]:
                continue
            p = np.asarray(edge["points"])
            forward = np.sum((targets - p) ** 2, axis=2).max(axis=1)
            reverse = np.sum((targets - p[::-1]) ** 2, axis=2).max(axis=1)
            scores = np.minimum(forward, reverse)
            # A shared endpoint can give several equally good comparisons.
            # Keep alternatives within the source resolution and use a stable
            # order only for display, never to assign ownership to a hatch.
            best = math.sqrt(scores.min())
            indexes = np.flatnonzero(scores <= (best + facade.EPS) ** 2)
            remaining -= len(indexes) - 1
            if remaining < 0:
                raise EvidenceLimit
            matches = []
            for i in indexes:
                gap = math.sqrt(scores[i])
                path_id, other = hatches[i]
                matches.append(
                    {
                        "path_id": path_id,
                        "edge": other["index"],
                        "reversed": bool(reverse[i] < forward[i]),
                        "deviation_m": gap,
                        "relation": (
                            "coincident"
                            if gap <= facade.EPS
                            else "near"
                            if gap <= TRANSFER_EPS_M
                            else "different"
                        ),
                    }
                )
            matches.sort(key=lambda m: (m["deviation_m"], m["path_id"], m["edge"]))
            edge["match"] = matches[0]
            if len(matches) > 1:
                edge["alternatives"] = matches[1:]


def _links(path, walls, levels, projections):
    """Split before assigning a height. Return the overlaps on this stroke only."""
    for edge in path["edges"]:
        if edge["curved"]:
            continue
        a, b = edge["points"]
        length = math.dist(a, b)
        if length < facade.MIN_RUN:
            continue
        t = facade._unit(a, b)
        spans = sorted(
            (s for w in walls if (s := facade._support(a, t, length, w))),
            key=lambda s: s[:2],
        )
        if any(u[1] > v[0] + facade.EPS for u, v in pairwise(spans)):
            path["warnings"].append("같은 변에 여러 외벽이 대응해 투영을 보류합니다.")
            continue
        for lo, hi, wall, pair, _, level in facade.supported_intervals(
            a, t, spans, levels, projections, path["warnings"]
        ):
            _, zone, base, floors, height = level
            source = [_at(a, t, lo), _at(a, t, hi)]
            yield {
                "edge": edge["index"],
                "wall_index": wall.index,
                "source": source,
                "wall": pair,
                "normal": wall.normal,
                "offsets_m": [
                    _project(q, p, wall.normal)
                    for p, q in zip(source, pair, strict=True)
                ],
                "length_m": math.dist(*pair),
                "zone_id": zone,
                "base_m": base,
                "top_m": base + floors * height,
                "floors": floors,
                "storey_m": height,
            }


def _slender(path):
    # Use only the distribution of actual plan vertices. No trial closure.
    if path["kind"] not in {"LWPOLYLINE", "POLYLINE"} or len(path["edges"]) < 3:
        return False
    if any(e["curved"] for e in path["edges"]):
        return False
    hull = MultiPoint(
        [p for edge in path["edges"] for p in edge["points"]]
    ).minimum_rotated_rectangle
    if not isinstance(hull, Polygon):
        return False
    lengths = [math.dist(a, b) for a, b in pairwise(hull.exterior.coords)]
    return min(lengths) > facade.MIN_RUN and max(lengths) >= facade.MIN_ASPECT * min(
        lengths
    )


def _adjacent(path, hatch_walls):
    # Evidence of a common plan interval is not evidence of a shared face.
    shared = defaultdict(float)
    for edge in path["edges"]:
        if edge["curved"]:
            continue
        a, b = edge["points"]
        length = math.dist(a, b)
        if length < facade.MIN_RUN:
            continue
        t = facade._unit(a, b)
        ranges = defaultdict(list)
        for identifier, wall in hatch_walls:
            span = facade._support(a, t, length, wall)
            if span is not None:
                lo, hi, _ = span
                if all(
                    abs(_project(_at(a, t, s), wall.a, wall.normal)) <= TRANSFER_EPS_M
                    for s in (lo, hi)
                ):
                    ranges[identifier].append((lo, hi))
        for identifier, spans in ranges.items():
            last = 0
            for lo, hi in sorted(spans):
                shared[identifier] += max(0, hi - max(lo, last))
                last = max(last, hi)
    if shared:
        top = max(shared.values())
        matches = [key for key, n in shared.items() if top - n <= facade.EPS]
        if len(matches) == 1:
            path["adjacent"] = {"path_id": matches[0], "length_m": top}
        else:
            path["warnings"].append(
                "공유 길이가 같은 해치가 여러 개여서 귀속을 보류합니다."
            )


def _hatch_walls(paths):
    for path in paths:
        if path["role"] != "hatch":
            continue
        for edge in path["edges"]:
            if edge["curved"] or math.dist(*edge["points"]) < facade.MIN_RUN:
                continue
            a, b = edge["points"]
            t = facade._unit(a, b)
            yield path["id"], facade.Wall(edge["index"], a, b, t, [t[1], -t[0]])


def analyze(entity, paths, bands, *, pair_budget=MAX_PAIRS):
    """Only an established display side defines the words front and opposite."""
    rings = entity["geometry"]["rings"]
    walls = list(facade._walls(Polygon(rings[0], rings[1:])))
    heights = entity.get("height_zones") or {}
    levels = facade._levels(entity)
    projections = [
        Polygon(s["rings"][0], s["rings"][1:])
        for s in heights.get("proposal", {}).get("projections", [])
    ]
    hatch_walls = list(_hatch_walls(paths))
    n = sum(len(p["edges"]) for p in paths)
    # Even a repeated point can contribute a hatch comparison. Do not
    # estimate the pair budget from the pruned set of usable walls only.
    hatch_edges = sum(len(p["edges"]) for p in paths if p["role"] == "hatch")
    cost = n * (len(walls) + len(hatch_walls) + hatch_edges + 1)
    if n > MAX_EDGES or cost > pair_budget:
        raise EvidenceLimit
    _hatch_matches(paths)
    front = [piece for band in bands.values() for piece in band["pieces"]]
    direction = front[0]["normal"] if front else None
    if direction and any(math.dist(direction, s["normal"]) > 0.1 for s in front):
        direction = None
    for path in paths:
        if path["role"] == "hatch":
            continue
        band = bands.get(path["handle"])
        if band:
            path["band_id"] = band["band_id"]
            if band["floors"]:
                path["role"] = "front"
        if levels:
            path["supports"] = list(_links(path, walls, levels, projections))
        if band or _slender(path):
            _adjacent(path, hatch_walls)
            if path["role"] != "front" and direction and path["supports"]:
                # The outline alone also supports small returns, internal lines
                # and open U shapes. Require a substantial adjacent boundary
                # before assigning a side. Otherwise keep the path selectable.
                runs = defaultdict(float)
                for part in path["supports"]:
                    runs[part["edge"], part["wall_index"]] += part["length_m"]
                main = max(
                    path["supports"], key=lambda s: runs[s["edge"], s["wall_index"]]
                )
                run = max(
                    math.dist(e["points"][0], e["points"][-1]) for e in path["edges"]
                )
                overlap = facade.MIN_OVERLAP * run
                if (
                    runs[main["edge"], main["wall_index"]] >= overlap
                    and path.get("adjacent", {}).get("length_m", 0) >= overlap
                ):
                    dot = sum(
                        a * b for a, b in zip(main["normal"], direction, strict=True)
                    )
                    if dot < -0.98:
                        path["role"] = "opposite"
                    elif abs(dot) < 0.1:
                        path["role"] = "side"
        path["warnings"] = list(dict.fromkeys(path["warnings"]))
    return cost
