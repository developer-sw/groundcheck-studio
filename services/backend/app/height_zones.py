"""Reviewed footprint partitions and one watertight site-XYZ mesh per building."""

import math
import struct
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations, pairwise

from shapely import (
    LineString,
    Point,
    Polygon,
    constrained_delaunay_triangles,
    coverage_is_valid,
    orient_polygons,
    remove_repeated_points,
    union_all,
)
from shapely.errors import GEOSException
from shapely.ops import split

from .store import Problem, finite

# Only absorb floating point noise at a computed intersection. This is not a
# modelling snap distance, a drawing repair tolerance or a license to extend a line.
INTERSECTION_EPS_M = 1e-8
TRANSFER_EPS_M = 1e-4
MAX_ZONES = 64
MAX_POINTS = 20_000


def reject(message):
    raise Problem(422, "INVALID_HEIGHT_ZONES", message)


def _number(value):
    return type(value) in (int, float) and finite(value)


def _points(points):
    if not 2 <= len(points) <= MAX_POINTS or not all(
        len(p) == 2 and all(_number(x) for x in p) for p in points
    ):
        reject("유효한 평면 좌표와 점 개수를 확인하세요.")


def _polygon(rings):
    if not rings or sum(map(len, rings)) > MAX_POINTS:
        reject("폐합된 외곽이 필요합니다. 정점 수 제한도 확인하세요.")
    for ring in rings:
        _points(ring)
        if len(ring) < 4 or ring[0] != ring[-1]:
            reject("열린 구역 경계는 사용할 수 없습니다.")
    poly = Polygon(rings[0], rings[1:])
    if not poly.is_valid or poly.is_empty or poly.area <= 0:
        reject("자기교차, 내부 구멍 또는 면적이 없는 구역을 확인하세요.")
    return orient_polygons(remove_repeated_points(poly))


def _cut(footprint, points):
    _points(points)
    line = LineString(points)
    if not line.is_simple or line.is_ring or line.length <= INTERSECTION_EPS_M:
        reject("구역 경계는 교차하거나 닫히지 않는 선이어야 합니다.")
    xy = list(remove_repeated_points(line).coords)
    for i, j in [(0, 1), (-1, -2)]:
        # Inputs produced by polygon intersection may round just inside a wall.
        if Point(xy[i]).distance(footprint.boundary) <= INTERSECTION_EPS_M:
            delta = math.dist(xy[i], xy[j])
            xy[i] = tuple(
                a + 2 * INTERSECTION_EPS_M * (a - b) / delta
                for a, b in zip(xy[i], xy[j], strict=True)
            )
    line = LineString(xy)
    intersection = line.intersection(footprint)
    if (
        not isinstance(intersection, LineString)
        or intersection.length <= INTERSECTION_EPS_M
        or line.intersection(footprint.boundary).length > INTERSECTION_EPS_M
        or any(footprint.contains(Point(p)) for p in (xy[0], xy[-1]))
    ):
        reject("경계가 외곽에 닿지 않거나 외곽과 겹치거나 여러 구간으로 끊어집니다.")
    return line


def _partition(footprint, lines):
    if not 1 <= len(lines) < MAX_ZONES or sum(map(len, lines)) > MAX_POINTS:
        reject("층수 구역 개수 또는 경계 점 개수를 확인하세요.")
    cuts = [_cut(footprint, line) for line in lines]
    if any(a.intersection(b).intersects(footprint) for a, b in combinations(cuts, 2)):
        reject("건물 안에서 교차하거나 겹치는 경계가 있습니다.")
    pieces = [footprint]
    for cut in cuts:
        parts = [part for p in pieces for part in split(p, cut).geoms]
        if len(parts) != len(pieces) + 1:
            reject("경계 하나로 연속된 두 구역을 나눌 수 없습니다.")
        pieces = parts
    return [orient_polygons(p) for p in pieces], cuts


def partition(rings, lines):
    """Return closed polygon rings. Caller assigns zone IDs by original label containment."""
    try:
        pieces, _ = _partition(_polygon(rings), lines)
        return [
            [
                [list(p) for p in ring.coords]
                for ring in (part.exterior, *part.interiors)
            ]
            for part in pieces
        ]
    except GEOSException as exc:
        raise Problem(
            422, "INVALID_HEIGHT_ZONES", "경계의 교차와 폐합을 확인하세요."
        ) from exc


def _validated_parts(footprint, data):
    zones, boundaries = data["zones"], data["boundaries"]
    if (
        not 2 <= len(zones) <= MAX_ZONES
        or len(boundaries) != len(zones) - 1
        or len({z["zone_id"] for z in zones}) != len(zones)
        or len({b["boundary_id"] for b in boundaries}) != len(boundaries)
    ):
        reject("중복된 구역 또는 경계 ID, 누락된 구역을 확인하세요.")
    if sum(len(r) for z in zones for r in z["rings"]) > MAX_POINTS:
        reject("층수 구역의 총 정점 수 제한을 초과했습니다.")
    pieces, cuts = _partition(footprint, [b["points"] for b in boundaries])
    parts = [_polygon(z["rings"]) for z in zones]
    if not coverage_is_valid(parts):
        reject("구역이 겹치거나 공유 변이 일치하지 않습니다.")
    merged = union_all(parts)
    # Two independently closed solids on opposite sides of a hairline gap
    # can each pass the edge count and numeric area tests. Require one shell
    # with the original courtyards before classifying any wall as exterior.
    if not isinstance(merged, Polygon) or len(merged.interiors) != len(
        footprint.interiors
    ):
        reject(
            "분할한 구역은 원래 내부 구멍만 있는 하나의 연속된 외곽을 이루어야 합니다."
        )
    area_eps = INTERSECTION_EPS_M * footprint.length
    if merged.difference(footprint).area > area_eps:
        reject("층수 구역이 외곽을 벗어났습니다.")
    if footprint.difference(merged).area > area_eps:
        reject("높이 구역 사이에 빈틈이 있습니다.")
    if merged.symmetric_difference(footprint).area > area_eps:
        reject("구역 합집합이 건물 외곽과 다릅니다.")
    for poly in parts:
        point = poly.representative_point()
        match = next((p for p in pieces if p.contains(point)), None)
        if (
            match is None
            or poly.symmetric_difference(match).area > area_eps
            or poly.boundary.hausdorff_distance(match.boundary) > INTERSECTION_EPS_M
        ):
            reject("검토한 분할선과 실제 구역 형상이 다릅니다.")
        pieces.remove(match)
    return parts, cuts


def _wall(a, b, low, high, levels):
    """Triangulate only the exposed strip. Split its vertical ends at incident
    roof levels so a step meeting the exterior cannot leave a T-junction."""
    at_a = [(*a, z) for z in sorted(levels[a] | {low}) if low <= z <= high]
    at_b = [(*b, z) for z in sorted(levels[b] | {low}) if low <= z <= high]
    i = j = 0
    while i + 1 < len(at_a) or j + 1 < len(at_b):
        yield at_a[i]
        yield at_b[j]
        if j + 1 == len(at_b) or (
            i + 1 < len(at_a) and at_a[i + 1][2] < at_b[j + 1][2]
        ):
            i += 1
            yield at_a[i]
        else:
            j += 1
            yield at_b[j]


def _faces(parts, tops, cuts, data, base):
    edges = {}
    levels = defaultdict(set)
    groups = defaultdict(list)
    ids = [zone["zone_id"] for zone in data["zones"]]
    for i, part in enumerate(parts):
        for triangle in orient_polygons(constrained_delaunay_triangles(part)).geoms:
            face = triangle.exterior.coords[:3]
            groups["roof", ids[i], None].extend((*p, tops[i]) for p in face)
            groups["floor", ids[i], None].extend((*p, base) for p in reversed(face))
        for ring in (part.exterior, *part.interiors):
            for a, b in pairwise(ring.coords):
                edges[a, b] = i
                levels[a].add(tops[i])

    for (a, b), i in edges.items():
        other = edges.get((b, a))
        if other is None:
            groups["exterior", ids[i], None].extend(_wall(a, b, base, tops[i], levels))
        elif i < other:
            matches = [
                boundary["boundary_id"]
                for boundary, line in zip(data["boundaries"], cuts, strict=True)
                if all(line.distance(Point(p)) <= INTERSECTION_EPS_M for p in (a, b))
            ]
            if len(matches) != 1:
                reject("단차면의 원래 경계가 불분명합니다.")
            boundary = next(
                row for row in data["boundaries"] if row["boundary_id"] == matches[0]
            )
            if "zone_ids" in boundary and sorted(boundary["zone_ids"]) != sorted(
                [ids[i], ids[other]]
            ):
                reject("높이 경계의 인접 구역이 실제 분할과 다릅니다.")
            if tops[i] == tops[other]:
                continue
            # Orient the strip using the taller part's outward-facing edge.
            if tops[i] < tops[other]:
                a, b, i, other = b, a, other, i
            groups["step", ids[i], matches[0]].extend(
                _wall(a, b, tops[other], tops[i], levels)
            )
    return [
        {
            "kind": kind,
            "zone_id": zone,
            "boundary_id": boundary,
            "vertices": [list(p) for p in pts],
        }
        for (kind, zone, boundary), pts in groups.items()
    ]


def _check_mesh(faces, origin):
    # Check in the same local Float32 representation used by GLB; collapsing
    # distinct vertices would invalidate otherwise watertight double-precision faces.
    packed = {}
    edges = Counter()
    for face in faces:
        for p in face["vertices"]:
            key = tuple(p)
            if key not in packed:
                delta = tuple(a - b for a, b in zip(p, origin, strict=True))
                if max(map(abs, delta)) >= 3e38:
                    reject("입체 좌표가 표시 범위를 초과했습니다.")
                single = struct.unpack("<3f", struct.pack("<3f", *delta))
                if math.dist(delta, single) > TRANSFER_EPS_M:
                    reject("표시 좌표에서 허용 정밀도를 유지할 수 없습니다.")
                packed[key] = single
        it = iter(face["vertices"])
        for a, b, c in zip(it, it, it, strict=True):
            p, q, r = (packed[tuple(v)] for v in (a, b, c))
            edges.update(((p, q), (q, r), (r, p)))
            if face["kind"] in ("roof", "floor"):
                cross = (q[0] - p[0]) * (r[1] - p[1]) - (r[0] - p[0]) * (q[1] - p[1])
                if cross == 0 or (cross > 0) != (face["kind"] == "roof"):
                    reject("실수 정밀도에서 구역 면이 퇴화하거나 뒤집힙니다.")
    if len(set(packed.values())) != len(packed) or any(
        n != 1 or edges[b, a] != 1 for (a, b), n in edges.items()
    ):
        reject("입체의 열린 모서리, 중복면 또는 퇴화한 단차가 있습니다.")


def build_mesh(entity):
    """Generate the same site-space triangle groups for Studio and fixed GLBs."""
    data = entity["height_zones"]
    base = data["base_m"]
    if not _number(base):
        reject("공통 표시 기준면을 지정하세요.")
    rings = entity["geometry"]["rings"]
    try:
        parts, cuts = _validated_parts(_polygon(rings), data)
        tops = []
        shared_heights = {}
        volume = 0.0
        for zone, poly in zip(data["zones"], parts, strict=True):
            count, storey = zone["floors"], zone["floor_height_m"]
            if "area_m2" in zone and not math.isclose(
                poly.area,
                zone["area_m2"],
                rel_tol=0,
                abs_tol=INTERSECTION_EPS_M * poly.length,
            ):
                reject("검토한 구역 면적과 저장할 형상이 다릅니다.")
            if (
                type(count) is not int
                or count <= 0
                or not _number(storey)
                or storey <= 0
            ):
                reject("각 구역은 양의 정수 층수와 양의 층고가 필요합니다.")
            # Different storey edits can express exactly the same roof level.
            # Share that binary height, never merge distinct levels by tolerance.
            # Keep the original product for existing, unambiguous snapshots.
            level = Decimal(str(storey)) * count
            height = shared_heights.setdefault(level, count * storey)
            if not finite(height) or not finite(base + height) or base + height <= base:
                reject("구역의 높이를 확인하세요.")
            tops.append(base + height)
            volume += poly.area * height
        faces = _faces(parts, tops, cuts, data, base)
        _check_mesh(faces, (*rings[0][0], base))
        return {"faces": faces, "volume_m3": volume}
    except (GEOSException, OverflowError) as exc:
        raise Problem(
            422, "INVALID_HEIGHT_ZONES", "분할선과 각 구역의 형상을 확인하세요."
        ) from exc
