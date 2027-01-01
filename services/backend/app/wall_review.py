"""Read-only links between the adopted shell and its plan evidence.

Stations on a seam are measured from its saved first point, in metres.
Neither proximity to a line nor an illustrative finish changes the solid.
"""

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import pairwise

from .building_line_geometry import MAX_PAIRS
from .cad_height_lines import EvidenceLimit, _project
from .detail_facades import displayed
from .height_zones import TRANSFER_EPS_M
from .source_spatial import project_xy
from .store import Problem, digest

EDITION = "wall-review-v1"
NEAR_M = 0.02
ANGLE_DEG = 0.2
# Suppress arithmetic noise in coincident stations only. Physical gaps, even
# shorter than the transfer tolerance, must remain separate selectable spans.
NOISE_M = 1e-9
MAX_STOREYS = 20_000


def _references(wall, paths):
    a, b = wall
    length = math.dist(a, b)
    if length <= NOISE_M:
        return
    u = [(y - x) / length for x, y in zip(a, b, strict=True)]
    normal = [-u[1], u[0]]
    for path in paths:
        for edge in path["edges"]:
            points = edge["points"]
            if edge["curved"] or len(points) != 2:
                continue
            p, q = points
            along = abs(_project(q, p, u))
            if along <= NOISE_M:
                continue
            angle = math.degrees(math.atan2(abs(_project(q, p, normal)), along))
            offset = max(abs(_project(v, a, normal)) for v in points)
            if angle > ANGLE_DEG or offset > NEAR_M:
                continue
            left, right = sorted(_project(v, a, u) for v in points)
            start, end = max(left, 0), min(right, length)
            if end - start > NOISE_M:
                yield {
                    "path_id": path["id"],
                    "edge": edge["index"],
                    "state": "direct" if offset <= TRANSFER_EPS_M else "near",
                    "start_m": start,
                    "end_m": end,
                    "offset_m": offset,
                    "angle_deg": angle,
                }


def partition(wall, paths):
    """Take the union of supports. HATCH overlaps do not add extra metres."""
    refs = list(_references(wall, paths))
    events = defaultdict(Counter)
    length = math.dist(*wall)
    for item in refs:
        events[item["start_m"]][item["state"]] += 1
        events[item["end_m"]][item["state"]] -= 1
    active = Counter()
    spans = []
    for start, end in pairwise(sorted({0.0, length, *events})):
        active.update(events[start])
        if end - start <= NOISE_M:
            continue
        state = next((k for k in ("direct", "near") if active[k]), "gap")
        if spans and spans[-1]["state"] == state:
            spans[-1]["end_m"] = end
        else:
            spans.append(
                {
                    "start_m": spans[-1]["end_m"] if spans else 0.0,
                    "end_m": end,
                    "state": state,
                }
            )
    if spans:
        spans[-1]["end_m"] = length
    return refs, spans


def _seams(data, paths):
    levels = {
        z["zone_id"]: data["base_m"] + z["floors"] * z["floor_height_m"]
        for z in data.get("zones", [])
    }
    for item in data.get("boundaries", []):
        zones = item["zone_ids"]
        tops = [levels[z] for z in zones]
        if tops[0] == tops[1]:
            continue
        refs, spans = partition(item["points"], paths)
        if spans:
            yield {
                "boundary_id": item["boundary_id"],
                "wall": item["points"],
                "zones": zones,
                "tops_m": tops,
                "references": refs,
                "spans": spans,
            }


def _delta(a, b):
    return [v - w for v, w in zip(a, b, strict=True)]


def _corners(outline, paths):
    """A return, its projection and the end of an adjacent front are distinct.

    Orienting a polygon for wall normals may reverse its vertex order. Match
    each complete edge back to its two original vertices instead of relabelling
    an oriented or cleaned ring as raw evidence.
    """
    points = outline["points"]
    curved = set(outline["curved_edges"])
    ends = [
        (i, (i + 1) % len(points))
        for i in range(len(points) - int(not outline["closed"]))
        if i not in curved
        and math.dist(points[i], points[(i + 1) % len(points)]) > NOISE_M
    ]
    fronts = [
        (path, link)
        for path in paths
        if path["role"] == "front"
        for link in path["supports"]
    ]
    for path in paths:
        if path["role"] == "hatch":
            continue
        for index, link in enumerate(path["supports"]):
            if max(map(abs, link["offsets_m"])) <= TRANSFER_EPS_M:
                continue
            pts = path["edges"][link["edge"]]["points"]
            if len(pts) != 2:
                continue
            candidates = [
                (i, j)
                for pair in ends
                for i, j in (pair, pair[::-1])
                if math.dist(points[i], link["wall"][0]) <= TRANSFER_EPS_M
                and math.dist(points[j], link["wall"][1]) <= TRANSFER_EPS_M
                and max(math.dist(pts[0], points[i]), math.dist(pts[1], points[j]))
                <= NEAR_M
            ]
            if len(candidates) != 1:
                continue
            ids = candidates[0]
            # Use the actual free end of the perpendicular front and the
            # same original corner. Do not extend the clipped wall link.
            near = []
            for other, side in fronts:
                if (
                    abs(
                        sum(
                            x * y
                            for x, y in zip(link["normal"], side["normal"], strict=True)
                        )
                    )
                    > 0.1
                ):
                    continue
                for at, vertex in enumerate(ids):
                    q = points[vertex]
                    if min(math.dist(q, v) for v in side["wall"]) > TRANSFER_EPS_M:
                        continue
                    edge = other["edges"][side["edge"]]
                    point = min(edge["points"], key=lambda v: math.dist(q, v))
                    near.append(
                        {
                            "path_id": other["id"],
                            "edge": side["edge"],
                            "at": at,
                            "point": point,
                            "delta_m": _delta(point, q),
                        }
                    )
            yield {
                "path_id": path["id"],
                "edge": link["edge"],
                "support": index,
                "indices": list(ids),
                "delta_m": [
                    _delta(p, points[i]) for p, i in zip(pts, ids, strict=True)
                ],
                "fronts": near,
            }


def _stack(row, path, band, piece, withheld, labels):
    a, b = piece["wall"]
    length = math.dist(a, b)
    if length <= NOISE_M:
        raise Problem(422, "INVALID_GEOMETRY", "마감 지지 구간의 길이를 확인하세요.")
    tangent = _delta(b, a)
    u = [x / length for x in tangent]
    nx, ny = piece["normal"]
    state = displayed(piece, withheld)
    linked = []
    for i, link in enumerate(path["supports"]):
        if link["zone_id"] != piece["zone_id"] or link["floors"] != piece["floors"]:
            continue
        if math.dist(link["normal"], piece["normal"]) > TRANSFER_EPS_M:
            continue
        left, right = sorted(_project(q, a, u) for q in link["wall"])
        if min(right, length) - max(0, left) <= NOISE_M:
            continue
        if max(abs(_project(q, a, [nx, ny])) for q in link["wall"]) <= TRANSFER_EPS_M:
            linked.append(i)
    key = [
        EDITION,
        row["entity_id"],
        row["version_id"],
        path["id"],
        band["band_id"],
        piece["piece_id"],
    ]
    result = {
        "path_id": path["id"],
        "band_id": band["band_id"],
        "piece_id": piece["piece_id"],
        "wall": piece["wall"],
        "zone_id": piece["zone_id"],
        "normal": piece["normal"],
        "hand": 1 if tangent[1] * nx - tangent[0] * ny > 0 else -1,
        "label_axis": band["axis"],
        "supports": linked,
        "levels": [
            {
                "id": "storey-" + digest([*key, i + 1])[:32],
                "floor": i + 1,
                "bottom_m": piece["base_m"] + i * piece["floor_height_m"],
                "top_m": piece["base_m"] + (i + 1) * piece["floor_height_m"],
                "display": "withheld"
                if i < withheld
                else ("assumed" if state else "held"),
            }
            for i in range(piece["floors"])
        ],
    }
    candidates = labels.get(band.get("floor_handle"), [])
    if len(candidates) == 1:
        label = candidates[0]
        axis = 0 if band["axis"] == "X" else 1
        stations = [p[axis] for p in band["points"]]
        lo, hi = min(stations), max(stations)
        result.update(label_handle=label["handle"], label_floors=label["floors"])
        if hi - lo > NOISE_M:
            result["label_fraction"] = (label["point"][axis] - lo) / (hi - lo)
    return result


@dataclass
class Budget:
    """One allowance for all placements in a request, including repeated blocks."""

    pairs: int = MAX_PAIRS
    storeys: int = MAX_STOREYS

    def reserve(self, paths, hz, raw, bands):
        links = sum(len(p["supports"]) for p in paths)
        edges = sum(len(p["edges"]) for p in paths)
        work = edges * len(hz.get("boundaries", []))
        if raw:
            work += links * (len(raw["points"]) + links)
        fronts = [
            p for p in paths if p["role"] == "front" and p.get("band_id") in bands
        ]
        floors = 0
        for path in fronts:
            pieces = bands[path["band_id"]]["pieces"]
            work += len(path["supports"]) * len(pieces)
            floors += sum(p["floors"] for p in pieces)
        if work > self.pairs or floors > self.storeys:
            raise EvidenceLimit
        self.pairs -= work
        self.storeys -= floors
        return fronts


def inspect(row, entity, facade, raw, bands, budget):
    paths = row["paths"]
    hz = entity.get("height_zones") or {}
    fronts = budget.reserve(paths, hz, raw, bands)
    labels = defaultdict(list)
    for note in row["floor_labels"]:
        labels[note["handle"]].append(note)
    withheld = max([0, *(n["withheld_floors"] for n in facade.get("pilotis", []))])
    result = {
        "edition": EDITION,
        "thresholds": {
            "direct_m": TRANSFER_EPS_M,
            "near_m": NEAR_M,
            "angle_deg": ANGLE_DEG,
        },
        "seams": list(_seams(hz, paths)),
        "corners": [],
        "stacks": [
            _stack(row, path, bands[path["band_id"]], piece, withheld, labels)
            for path in fronts
            for piece in bands[path["band_id"]]["pieces"]
        ],
    }
    if raw:
        matrix = row["source"]["matrix"]
        result["outline"] = {
            **raw,
            "points": [list(project_xy(matrix, p)) for p in raw["points"]],
        }
        result["corners"] = list(_corners(result["outline"], paths))
    return result
