"""Compare two centres of a single *placed* CAD tree, in project metres.

The caller resolves project membership, source versions and accepted moves.
No transient selection, viewer transform, symbol size or perspective mesh is a
source of measured crown width, ground elevation or pedestrian clearance.
"""

import math
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely as shp
from shapely.affinity import translate
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon

from . import boundary_math, boundary_review, physical_walk, sun_study
from .solar_geometry import EPS_M, SolarModel, _direction, _polygon, _xy
from .store import Problem


def _gap(x):
    # Numerical coincidence only. No design minimum is implied.
    return 0.0 if abs(x) <= EPS_M else x


def _radius(tree, key="width_m"):
    d = tree.get(key)
    return d / 2 if type(d) in (int, float) and math.isfinite(d) and d > 0 else None


def _signed(point, shape):
    d = point.distance(shape.boundary)
    return _gap(-d if shape.contains(point) else d)


def _arc_distance(point, arcs):
    """Local even/odd diagnostic for one unrepaired chain of circular edges.

    Coordinates are translated to the query point. Try other ray directions
    at shared ends or tangencies. Never guess a side from an ambiguous ray.
    """
    if not arcs:
        return None
    x, y = point.coords[0]
    edges = []
    nearest = math.inf
    for cx, cy, u, v, sweep in arcs:
        dx, dy = cx - x, cy - y
        radius, start = math.hypot(u, v), math.atan2(v, u)
        if radius <= EPS_M:
            return None
        if sweep < 0:
            start += sweep
        sweep = abs(sweep)
        a = math.atan2(-dy, -dx)
        if (a - start) % math.tau <= sweep:
            nearest = min(nearest, abs(math.hypot(dx, dy) - radius))
        for t in (start, start + sweep):
            nearest = min(
                nearest,
                math.hypot(dx + radius * math.cos(t), dy + radius * math.sin(t)),
            )
        edges.append((dx, dy, radius, start, sweep))
    if nearest <= EPS_M:
        return 0.0

    for angle in (0, math.pi / 2, math.pi / 5, math.pi / 7):
        c, s = math.cos(angle), math.sin(angle)
        inside = False
        for dx, dy, radius, start, sweep in edges:
            x0, y0 = c * dx + s * dy, c * dy - s * dx
            if x0 + radius < 0 or abs(y0) > radius + EPS_M:
                continue
            start -= angle
            if abs(abs(y0) - radius) <= EPS_M or any(
                abs(y0 + radius * math.sin(t)) <= EPS_M for t in (start, start + sweep)
            ):
                break
            axis = math.asin(-y0 / radius)
            for t in (axis, math.pi - axis):
                if (t - start) % math.tau < sweep and x0 + radius * math.cos(t) > 0:
                    inside = not inside
        else:
            return -nearest if inside else nearest
    return None


def _disk_edge(a, b, radius):
    """Signed area swept out along one edge clipped to a concentric disk.

    The radial projection of each outside part follows an arc. Inside parts
    follow the original chord. Distances along the edge use a unit tangent to
    avoid cancellation in the intersection discriminant for long source lines.
    """
    x, y = a
    dx, dy = b[0] - x, b[1] - y
    length = math.hypot(dx, dy)
    if not length:
        return 0.0
    u, v = dx / length, dy / length
    offset = x * v - y * u
    if not offset:
        return 0.0
    start = x * u + y * v
    end = start + length
    chord = math.sqrt(max(0, (radius + abs(offset)) * (radius - abs(offset))))
    left, right = max(start, -chord), min(end, chord)

    def arc(lo, hi):
        angle = math.atan2(offset * (hi - lo), offset**2 + lo * hi)
        return radius**2 * angle / 2

    if left >= right:
        return arc(start, end)
    return arc(start, left) + offset * (right - left) / 2 + arc(right, end)


def _overlap(point, shape, distance, radius):
    """Exact circular crown against the stored CAD polygons, including holes."""
    if radius is None:
        return None
    area = math.pi * radius**2
    if distance >= radius:
        return 0.0
    if distance <= -radius:
        return area
    origin = np.asarray(point.coords[0])
    parts = []
    for polygon in shp.get_parts(shp.orient_polygons(shape)):
        for ring in (polygon.exterior, *polygon.interiors):
            path = (shp.get_coordinates(ring) - origin).tolist()
            parts.extend(_disk_edge(a, b, radius) for a, b in pairwise(path))
    return min(area, max(0.0, math.fsum(parts)))


def _plots(layers):
    for area in layers["areas"]:
        if area["kind"] == "site":
            continue
        # Recombine split parts by source, never by species or display name.
        shape = shp.union_all([Polygon(p[0], p[1:]) for p in area["polygons"]])
        if area.get("repaired"):
            # CAD may contain self-contact or intersecting rings. Review the
            # split display contours; never overwrite the original area.
            area = {**area, "label": area["label"] + " · 경계 보정 검토"}
        yield area, shape
    for item in layers.get("fixtures", []):
        # A closed *symbol* stroke is not a surveyed obstacle footprint.
        if item["inside_detail"] or item["kind"] in ("parking", "other"):
            continue
        rings = [
            Polygon(line)
            for line in item["lines"]
            if len(line) >= 4 and line[0] == line[-1]
        ]
        shapes = [poly for poly in rings if poly.is_valid and poly.area > 0]
        if shapes:
            yield (
                {
                    "drawing": "facility",
                    "path": item["path"],
                    "kind": "fixture_symbol",
                    "label": item["label"] + " · 닫힌 기호",
                },
                shp.union_all(shapes),
            )


@dataclass
class Passage:
    """Surveyed straight approach. Trunk section uses offsets from the tree.

    A centreline inferred from paving or a gap in a facade is insufficient.
    All obstacles here are sections at the same verified reference height.
    """

    entrance: list
    end: list
    walkway: Polygon
    trunk: Polygon
    height_m: float | None
    evidence_ids: list[str]
    obstacles: tuple = ()


def _strips(seg, t, extent, walkway, free):
    center = Point(physical_walk.point_at(seg, t))
    line = LineString([physical_walk.point_at(seg, t, w) for w in (-extent, extent)])
    corridor = next(
        (g for g in shp.get_parts(line.intersection(walkway)) if g.covers(center)),
        None,
    )
    if corridor is None:
        return []
    _, dx, dy, *_ = seg
    result = []
    for strip in shp.get_parts(free.intersection(corridor)):
        if strip.geom_type == "LineString" and not strip.is_empty:
            offsets = [
                (y - center.y) * dx - (x - center.x) * dy for x, y in strip.coords
            ]
            result.append((min(offsets), max(offsets)))
    return sorted(result)


def passage_width(xy, passage):
    """Use E08's continuous bottleneck evaluation, without a database write."""

    def held(*reasons):
        return {"width_m": None, "xy": None, "missing": list(reasons)}

    if not passage:
        return held(
            "출입구 유효 구간과 연결점",
            "확인된 보행면 경계",
            "기준 높이에서의 줄기·장애물 폭",
        )
    if not passage.evidence_ids or not _xy(passage.end) or len(passage.entrance) != 2:
        return held("출입구 유효 구간과 연결점의 원문 근거")
    if passage.height_m is None or not math.isfinite(passage.height_m):
        return held("장애물 단면의 기준 높이")
    walk = passage.walkway
    if not walk or not walk.is_valid or not passage.trunk or not passage.trunk.is_valid:
        return held("확인된 보행면과 줄기 단면")
    entrance = LineString(passage.entrance)
    start = entrance.centroid.coords[0]
    path = LineString([start, passage.end])
    if not walk.covers(path) or not path.length or not entrance.length:
        return held("유효 출입 구간과 연결된 보행 중심선")
    stem = translate(passage.trunk, *xy)
    free = walk.difference(shp.union_all([stem, *passage.obstacles]))
    edges = physical_walk.ring_edges(shp.geometry.mapping(walk))
    edges += physical_walk.ring_edges(shp.geometry.mapping(free))
    extent = walk.length + 1
    best = (entrance.length, list(start))
    for seg in physical_walk.subdivisions(start, passage.end, edges):
        cuts = [_strips(seg, t, extent, walk, free) for t in (0.25, 0.75)]
        width, shape = physical_walk.bottleneck(seg, *cuts)
        if width is None:
            return held("통행띠가 갈라지는 구간의 추가 단면")
        if width < best[0]:
            where = shape["coordinates"]
            if shape["type"] == "polyline":
                where = list(LineString(where).centroid.coords[0])
            best = (width, where)
    return {"width_m": best[0], "xy": best[1], "missing": []}


def _unknown(reason):
    return {"state": "unknown", "hit": None, "ties": [], "passed": [], "reason": reason}


class _MoveSun(SolarModel):
    """Use the same GC-07 first intersections, but hold ambiguous contacts.

    The existing shadow viewer deliberately counts tangency as a hit. For a
    review decision on one point, tied, roof and vertex hits are inconclusive.
    """

    def __init__(self, entities, site):
        super().__init__(entities, site)
        self.corners = {
            (z.entity_id, z.zone_id): shp.get_coordinates(z.polygon) for z in self.zones
        }

    def review(self, points, azimuth, elevation):
        rows = self.trace(points, azimuth, elevation)
        for ray in rows:
            hit = ray["hit"]
            if not hit:
                continue
            vertices = self.corners[hit["entity_id"], hit["zone_id"]]
            if (
                ray["ties"]
                or abs(hit["roof_m"] - hit["ray_m"]) <= EPS_M
                or np.any(np.sum((vertices - hit["xy"]) ** 2, axis=1) <= EPS_M**2)
            ):
                ray.update(_unknown("BOUNDARY_CONTACT"))
        return rows

    def statuses(self, point, samples):
        """One receiver, many light vectors. Bound the same arrays as GC-07."""
        xy, reasons = self._points([point])
        if reasons[0]:
            return ["unknown"] * len(samples)
        directions = np.asarray([_direction(*a) for a in samples])
        slope = directions[:, 2]
        states = np.full(len(samples), "clear", dtype=object)
        states[slope <= 0] = "night"
        daylight = np.flatnonzero((slope > 0) & np.isfinite(slope))
        for i in range(0, len(daylight), self._batch):
            ids = daylight[i : i + self._batch]
            uv = directions[ids]
            _, first, ties = self._hits(xy, uv)
            for j, z in enumerate(self.zones):
                hits = np.flatnonzero(ties[:, j])
                if not len(hits):
                    continue
                at = xy + first[hits, None] * uv[hits, :2]
                vertices = self.corners[z.entity_id, z.zone_id]
                delta = at[:, None, :] - vertices
                corner = np.any(np.sum(delta**2, axis=2) <= EPS_M**2, axis=1)
                roof = np.abs(z.roof_m - first[hits] * uv[hits, 2]) <= EPS_M
                hold = corner | roof | (ties[hits].sum(axis=1) > 1)
                states[ids[hits]] = np.where(hold, "unknown", "blocked")
        return states.tolist()


class TreeStudy:
    """One immutable scene plus the currently adopted positions of its trees."""

    def __init__(self, entities, layers, matrix):
        self.layers, self.matrix = layers, matrix
        self.trees = {tree["path"]: tree for tree in layers["trees"]}
        if len(self.trees) != len(layers["trees"]):
            raise ValueError("DUPLICATE_PLACEMENT")
        buildings = [e for e in entities if e["kind"] == "building"]
        self.walls = [
            (e["entity_id"], e["label"], _polygon(e["geometry"]["rings"]))
            for e in buildings
        ]
        if not self.walls:
            raise ValueError("MISSING_BUILDING")
        self.plots = list(_plots(layers))
        site = [
            p for a in layers["areas"] if a["kind"] == "site" for p in a["polygons"]
        ]
        self.sun = None
        try:
            self.sun = _MoveSun(buildings, site)
        except ValueError as error:
            if str(error) not in ("MISSING_SITE", "MISSING_HEIGHT", "NONZERO_BASE"):
                raise
            self.sun_missing = str(error)
        if self.sun:
            for eid, _, wall in self.walls:
                zones = [z.polygon for z in self.sun.zones if z.entity_id == eid]
                if (
                    shp.union_all(zones).symmetric_difference(wall).area
                    > EPS_M * wall.length
                ):
                    raise ValueError("ZONE_COVERAGE")

    def nearest(self, point):
        rows = [
            (_signed(point, outline), eid, name, outline)
            for eid, name, outline in self.walls
        ]
        minimum = min(row[0] for row in rows)
        return [
            {
                "entity_id": eid,
                "label": label,
                "xy": list(shp.shortest_line(point, outline.boundary).coords[-1]),
                "distance_m": distance,
            }
            for distance, eid, label, outline in sorted(rows)
            if distance <= minimum + EPS_M
        ]

    def _plots_at(self, point, radius):
        rows = []
        seen = set()
        distances = [(_signed(point, shape), area, shape) for area, shape in self.plots]
        xy = point.coords[0]
        for distance, area, shape in sorted(distances, key=lambda row: row[0]):
            source = area.get("source_boundary")
            reading = boundary_math.locate(source, xy, EPS_M) if source else None
            # Keep the closest boundary per kind plus every containment or
            # crown contact. Do not silently drop disconnected source parts.
            # A source-only containment must not disappear merely because
            # a different bed of the same kind is closer.
            different = reading and boundary_review.disagrees(reading[0], distance)
            if (
                area["kind"] in seen
                and distance > (radius or 0) + EPS_M
                and not different
            ):
                continue
            seen.add(area["kind"])
            row = {
                **{key: area[key] for key in ("drawing", "path", "kind", "label")},
                "distance_m": distance,
                "overlap_m2": _overlap(point, shape, distance, radius),
            }
            if reading:
                row["boundary_review"] = boundary_review.explain(
                    source, reading, xy, distance, area["polygons"]
                )
            elif area.get("repaired"):
                arcs = area.get("source_arcs", [])
                row["boundary_review"] = {
                    "source_arc_count": len(arcs),
                    "source_distance_m": _arc_distance(point, arcs),
                }
            rows.append(row)
        return rows

    def _reading(self, tree, xy, passage):
        point = Point(xy)
        walls = self.nearest(point)
        d = walls[0]["distance_m"]
        radius = _radius(tree) if d > 0 else None
        symbol = _radius(tree, "symbol_m") if d > 0 else None
        neighbors = []
        for path, other in self.trees.items():
            if path == tree["path"]:
                continue
            distance = math.dist(xy, other["xy"])
            r = _radius(other)
            neighbors.append(
                {
                    "species": other["species"],
                    "path": path,
                    "distance_m": distance,
                    "crown_gap_m": _gap(distance - radius - r)
                    if radius and r
                    else None,
                }
            )
        neighbors.sort(key=lambda row: (row["distance_m"], row["path"]))
        reasons = []
        if d <= 0:
            reasons.append("수목 중심이 건물 외곽에 닿거나 내부에 있습니다.")
        return {
            "xy": list(xy),
            "walls": walls,
            "crown_gap_m": _gap(d - radius) if radius else None,
            "symbol_gap_m": _gap(d - symbol) if symbol else None,
            "plots": self._plots_at(point, radius),
            "neighbors": [
                row
                for i, row in enumerate(neighbors)
                if i < 3 or (row["crown_gap_m"] is not None and row["crown_gap_m"] <= 0)
            ],
            "passage": passage_width(xy, passage),
            "daily": [],
            "blocked_reasons": reasons,
        }

    def compare(self, path, target_xy, light, days=(), *, passage=None):
        tree = self.trees[path]
        if not _xy(target_xy) or not _xy(tree["xy"]) or len(days) > 3:
            raise ValueError("MOVE_INPUT")
        points = [tree["xy"], target_xy]
        rows = [self._reading(tree, p, passage) for p in points]
        if self.sun and light:
            az, el, _, _ = sun_study.angles(light, self.layers, self.matrix)
            rays = self.sun.review(points, az, el)
        else:
            rays = [
                _unknown(self.sun_missing if not self.sun else "LIGHT_MISSING")
                for _ in rows
            ]
        for row, ray in zip(rows, rays, strict=True):
            row["ray"] = _unknown("ON_BUILDING") if row["blocked_reasons"] else ray
        if self.sun and light and light["mode"] == "date":
            for day in days:
                _, _, _, angles = sun_study.angles(
                    {**light, "day": day}, self.layers, self.matrix
                )
                statuses = [
                    self.sun.statuses(row["xy"], angles)
                    if not row["blocked_reasons"]
                    else ["unknown"] * len(angles)
                    for row in rows
                ]
                for row, values in zip(rows, statuses, strict=True):
                    counts = Counter(values)
                    entry = {
                        k: counts[k] for k in ("clear", "blocked", "night", "unknown")
                    }
                    entry.update(day=day, opened=[], closed=[])
                    for minute, (prior, current) in enumerate(
                        zip(statuses[0], values, strict=True), 480
                    ):
                        if prior == "blocked" and current == "clear":
                            entry["opened"].append(minute)
                        if prior == "clear" and current == "blocked":
                            entry["closed"].append(minute)
                    row["daily"].append(entry)
        return {"before": rows[0], "after": rows[1]}


def compare(entities, layers, matrix, path, target_xy, light, days=(), *, passage=None):
    try:
        return TreeStudy(entities, layers, matrix).compare(
            path, target_xy, light, days, passage=passage
        )
    except (
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        OverflowError,
        GEOSException,
    ) as exc:
        raise Problem(
            422,
            "TREE_REVIEW_INPUT",
            "도면 판본·배치 경로·외곽과 높이 구역, 광원과 좌표를 확인하세요.",
        ) from exc
