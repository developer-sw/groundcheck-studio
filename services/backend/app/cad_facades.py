"""Read-only facade examples. Intersect source runs with current exterior walls.

All positions are site XY in metres. A crossing line, label or hatch is not
evidence of a window. Even an eligible band describes a plan, not an elevation.
"""

import math
from dataclasses import dataclass
from itertools import pairwise

from shapely import Point, Polygon, orient_polygons

from .building_height import resolve_building
from .cad_height_lines import (
    MAX_PROJECTED,
    EvidenceLimit,
    _at,
    _place,
    _placements,
    _project,
)
from .store import digest

EPS = 1e-7
MIN_RUN = 1e-4
MAX_GAP = 0.02
MIN_ASPECT = 3.5
MIN_OVERLAP = 0.5
PARALLEL = math.sin(math.radians(0.2))


def _unit(a, b):
    d = math.dist(a, b)
    return [(b[i] - a[i]) / d for i in (0, 1)]


def _usable(t):
    # Reject singular, extreme or out-of-plane placements. Reflection and
    # ordinary anisotropic scales are valid and can reverse the source order.
    sx, sy = math.hypot(t[0], t[1]), math.hypot(t[4], t[5])
    return (
        all(math.isfinite(x) for x in t)
        and min(sx, sy) > 1e-9
        and max(sx, sy) < 1e9
        and max(sx, sy) / min(sx, sy) < 100
        and abs(t[0] * t[5] - t[1] * t[4]) > 1e-6 * sx * sy
        and max(abs(t[2]) / sx, abs(t[6]) / sy) <= EPS
    )


@dataclass
class Wall:
    index: int
    a: list
    b: list
    tangent: list
    normal: list


def _walls(face):
    # Exterior in CCW order: its right normal points out even after mirroring.
    for i, (a, b) in enumerate(pairwise(orient_polygons(face).exterior.coords)):
        if math.dist(a, b) >= MIN_RUN:
            t = _unit(a, b)
            yield Wall(i, list(a), list(b), t, [t[1], -t[0]])


def _support(a, t, length, wall):
    if abs(t[0] * wall.normal[0] + t[1] * wall.normal[1]) > PARALLEL:
        return
    left, right = sorted(_project(p, a, t) for p in (wall.a, wall.b))
    lo, hi = max(0, left), min(length, right)
    if hi - lo < MIN_RUN:
        return
    # Perpendicular distance from an original point to the wall. Check
    # both ends to avoid admitting a long diverging edge by its midpoint.
    gaps = [_project(wall.a, _at(a, t, s), wall.normal) for s in (lo, hi)]
    if max(map(abs, gaps)) > MAX_GAP:
        return
    return lo, hi, wall


def _front(points, walls, face):
    if len(points) < 4 or points[0] != points[-1]:
        return
    poly = Polygon(points)
    if not poly.is_valid or not face.contains(poly.representative_point()):
        return
    edges = list(pairwise(points))
    longest = max(math.dist(a, b) for a, b in edges)
    if longest < MIN_RUN:
        return
    # Require one continuous long edge and a shallow closed profile on its
    # interior side. A corner, another wall or an unrelated line cannot fill
    # the missing part of the run.
    options = []
    for i, (a, b) in enumerate(edges):
        width = math.dist(a, b)
        if width < 0.98 * longest:
            continue
        t = _unit(a, b)
        axis = int(abs(t[1]) > abs(t[0]) + EPS)
        if t[axis] < 0:
            a, b = b, a
            t = [-t[0], -t[1]]
        lateral = [_project(p, a, [t[1], -t[0]]) for p in points]
        if width < MIN_ASPECT * (max(lateral) - min(lateral)):
            continue
        spans = []
        for wall in walls:
            run = _support(a, t, width, wall)
            if (
                run
                and _project(poly.representative_point().coords[0], a, wall.normal) < 0
            ):
                spans.append(run)
        spans.sort(key=lambda s: s[0])
        if sum(hi - lo for lo, hi, _ in spans) < MIN_OVERLAP * width:
            continue
        breaks = []
        for j, (u, v) in enumerate(edges):
            if j in {i, (i - 1) % len(edges), (i + 1) % len(edges)}:
                continue
            if math.dist(u, v) <= EPS or abs(_project(u, v, t)) > PARALLEL * math.dist(
                u, v
            ):
                continue
            pos = (_project(u, a, t) + _project(v, a, t)) / 2
            if EPS < pos < width - EPS:
                breaks.append(pos)
        options.append((a, t, axis, width, sorted(set(breaks)), spans))
    return options[0] if len(options) == 1 else None


def _levels(entity):
    zones = entity.get("height_zones")
    if zones:
        return [
            (
                Polygon(z["rings"][0], z["rings"][1:]),
                z["zone_id"],
                zones["base_m"],
                z["floors"],
                z["floor_height_m"],
            )
            for z in zones["zones"]
        ]
    resolved = resolve_building(entity)
    floors = next(
        (
            p["value"]
            for p in entity["properties"]
            if p["key"] == "floor_count" and p["state"] == "known"
        ),
        None,
    )
    if not resolved["height_m"] or not floors or floors <= 0:
        return []
    return [
        (
            None,
            None,
            resolved["base_m"] or 0,
            int(floors),
            resolved["height_m"] / floors,
        )
    ]


def supported_intervals(origin, tangent, spans, levels, projections, warnings):
    """Clip the measured run to the approved shell, including changes in height."""
    for lo, hi, wall in spans:
        # Linear reference on the original band. Map the clipped abscissa
        # back onto the exact exterior edge, never a parallel proxy wall.
        r = _project(wall.a, origin, tangent)
        factor = _project(wall.b, wall.a, tangent) / math.dist(wall.a, wall.b)

        def at(s, wall=wall, r=r, factor=factor):
            return _at(wall.a, wall.tangent, (s - r) / factor)

        events = {lo, hi}
        for shape in [*[s[0] for s in levels if s[0] is not None], *projections]:
            for point in shape.exterior.coords:
                position = _project(point, origin, tangent)
                if (
                    lo < position < hi
                    and abs(_project(point, wall.a, wall.normal)) <= EPS
                ):
                    events.add(position)
        for start, end in pairwise(sorted(events)):
            if end - start < MIN_RUN:
                continue
            mid = (start + end) / 2
            probe = Point(_at(at(mid), wall.normal, -EPS))
            if any(p.covers(probe) for p in projections):
                warnings.append("블록 밖 돌출부에 대응하는 외관은 보류합니다.")
                continue
            hits = [v for v in levels if v[0] is None or v[0].covers(probe)]
            if len(hits) != 1:
                warnings.append("외벽의 높이 구역을 하나로 특정하지 못했습니다.")
                continue
            yield start, end, wall, [at(start), at(end)], at(mid), hits[0]


def _pieces(band, origin, tangent, spans, levels, projections):
    if not levels:
        band["warnings"].append("층수 또는 높이 근거가 부족해 표시를 보류합니다.")
        return
    if any(a[1] > b[0] + EPS for a, b in pairwise(spans)):
        band["warnings"].append("여러 외벽의 투영 범위가 겹쳐 대응이 모호합니다.")
        return
    if len(spans) > 1:
        band["warnings"].append("모서리에서 벽별로 표시를 분리합니다.")
    for start, end, wall, points, midpoint, (
        _,
        zone,
        base,
        count,
        height,
    ) in supported_intervals(
        origin, tangent, spans, levels, projections, band["warnings"]
    ):
        mid = (start + end) / 2
        band["pieces"].append(
            {
                "piece_id": "wall-"
                + digest([band["band_id"], wall.index, zone, start, end])[:24],
                "zone_id": zone,
                "wall": points,
                "normal": wall.normal,
                "start_m": start,
                "end_m": end,
                "base_m": base,
                "floors": count,
                "floor_height_m": height,
                "gap_m": _project(midpoint, _at(origin, tangent, mid), wall.normal),
            }
        )
    supported = sum(v["end_m"] - v["start_m"] for v in band["pieces"])
    if band["source_width_m"] - supported > EPS:
        band["warnings"].append(
            "실제 외벽이 지지하는 구간만 표시하고 나머지는 보류합니다."
        )
    if any(abs(v["gap_m"]) > EPS for v in band["pieces"]):
        band["warnings"].append(
            "원본과 외벽 사이 간격이 있어 표시만 외벽에 투영했습니다."
        )
    if len({v["zone_id"] for v in band["pieces"]}) > 1:
        band["warnings"].append("한 원본을 현재 높이 경계에서 나눠 표시합니다.")


def _corner_references(band, origin, tangent, spans, others):
    """Identify a local return beside a short residual; never extend through it."""
    normal = spans[0][2].normal
    for lo, hi in ((0, spans[0][0]), (spans[-1][1], band["source_width_m"])):
        if hi - lo < MIN_RUN:
            continue
        for handle, points in others:
            if handle == band["handle"]:
                continue
            along = [_project(p, origin, tangent) for p in points]
            across = [_project(p, origin, normal) for p in points]
            width = max(along) - min(along)
            depth = max(across) - min(across)
            if (
                abs(min(along) - lo) <= MAX_GAP
                and abs(max(along) - hi) <= MAX_GAP
                and min(map(abs, across)) <= MAX_GAP
                and depth > width > EPS
            ):
                band["warnings"].append(
                    f"잔여 {hi - lo:.6f} m 옆 직교 방향 폐합선 {handle}의 폭은 {width:.6f} m, 깊이는 {depth:.6f} m입니다. 같은 외벽으로 연장하지 않습니다."
                )


def model_inserts(asset):
    definitions = {d["definition_id"]: d for d in asset["definitions"]}
    model = definitions[asset["model_definition_id"]]
    roots = []
    for ref in model["placements"]:
        key = ref["handle"]
        if "array_index" in ref:
            key += "@" + ",".join(map(str, ref["array_index"]))
        roots.append(
            {"key": key, "attributes": {**ref, "space": "model"}, "geometry": True}
        )
    return _placements(roots, definitions)


def placements(asset, index, matrix):
    definitions = {d["definition_id"]: d for d in asset["definitions"]}
    selected = {}
    budget = 0
    for insert in model_inserts(asset):
        did = insert["definition_id"]
        if did not in index or not _usable(insert["transform"]):
            continue
        if did not in selected:
            handles = set(index[did]["closed"])
            selected[did] = [
                p for p in definitions[did]["paths"] if p["handle"] in handles
            ]
        for path in selected[did]:
            budget += len(path["points"])
            if budget > MAX_PROJECTED:
                raise EvidenceLimit
            points = [_place(p, insert["transform"], matrix) for p in path["points"]]
            yield insert, index[did]["block_handle"], path["handle"], points


def band_id(entity_id, insert, handle):
    return (
        "band-"
        + digest([entity_id, insert["insert_path"], insert["definition_id"], handle])[
            :24
        ]
    )


def building(entity, paths, labels, anchor):
    eid = entity["entity_id"]
    result = {"entity_id": eid, "bands": [], "warnings": []}
    rings = entity["geometry"]["rings"]
    face = Polygon(rings[0], rings[1:])
    walls = list(_walls(face))
    long_edge = max(
        pairwise(face.minimum_rotated_rectangle.exterior.coords),
        key=lambda ab: math.dist(*ab),
    )
    long_axis = _unit(*long_edge)
    zones = entity.get("height_zones", {})
    proof = zones.get("proposal", {})
    traced = proof.get("insert", {}).get("insert_path")
    groups = {}
    by_instance = {}
    for insert, block, handle, points in paths:
        if traced and insert["insert_path"] != traced:
            continue
        path = tuple(insert["insert_path"])
        by_instance.setdefault(path, []).append((handle, points))
        front = _front(points, walls, face)
        if not front:
            continue
        origin, t, axis, width, turns, spans = front
        if abs(long_axis[0] * t[0] + long_axis[1] * t[1]) < 0.98:
            continue
        normal = spans[0][2].normal
        key = (path, axis, normal[1 - axis] > 0)
        band = {
            "band_id": band_id(eid, insert, handle),
            "insert_handle": insert["handle"],
            "definition_id": insert["definition_id"],
            "block_handle": block,
            "handle": handle,
            "evidence_id": anchor(insert["key"]),
            "axis": "XY"[axis],
            "source_width_m": width,
            "points": points,
            "breaks_m": turns,
            "floor_handle": "",
            "floors": 0,
            "pieces": [],
            "warnings": [],
        }
        groups.setdefault(key, []).append((band, origin, t, spans))
    levels = _levels(entity)
    projections = [
        Polygon(s["rings"][0], s["rings"][1:]) for s in proof.get("projections", [])
    ]
    qualified = []
    for key, rows in groups.items():
        axis = key[1]
        rows.sort(key=lambda r: r[1][axis])
        ordered = sorted(labels, key=lambda m: m["point"][axis])
        if len(rows) != len(ordered):
            continue
        if all(
            -0.05
            <= _project(label["point"], origin, t) / band["source_width_m"]
            <= 1.05
            for (band, origin, t, _), label in zip(rows, ordered, strict=True)
        ):
            supported = sum(hi - lo for _, _, _, spans in rows for lo, hi, _ in spans)
            qualified.append((key, ordered, supported))
    qualified.sort(key=lambda q: -q[2])
    # Only the better-supported row may be illustrated. A second placement
    # or comparable rows on opposite walls leave the attribution unresolved.
    active, marks = None, []
    if qualified and (
        len(qualified) == 1
        or (
            len({k[0] for k, _, _ in qualified}) == 1
            and qualified[0][2] > 1.1 * qualified[1][2]
        )
    ):
        active, marks, _ = qualified[0]
    for key in sorted(groups, key=lambda k: k != active):
        for i, (band, origin, t, spans) in enumerate(groups[key]):
            result["bands"].append(band)
            if key != active:
                band["warnings"].append(
                    "반대편보다 지지 길이가 짧고 해당 면의 용도와 반복 층수는 미확인이어서 보류합니다."
                    if active and active[0] == key[0]
                    else "층수 표기와 한 면의 띠 순서를 고유하게 연결할 수 없어 보류합니다."
                )
                continue
            mark = marks[i]
            band.update(floor_handle=mark["handle"], floors=mark["floors"])
            if not 0 <= _project(mark["point"], origin, t) <= band["source_width_m"]:
                band["warnings"].append(
                    "층수 정렬점이 띠 끝 밖에 있어 같은 동의 표기 순서로 대응했습니다."
                )
            _pieces(band, origin, t, spans, levels, projections)
            _corner_references(band, origin, t, spans, by_instance[key[0]])
    if not result["bands"]:
        result["warnings"].append(
            "원본에서 외벽과 평행한 닫힌 띠의 지지 근거를 찾지 못했습니다."
        )
    if levels and not zones and resolve_building(entity)["base_m"] is None:
        result["warnings"].append("하단 표고 미확인으로 구조 표시 기준면을 사용합니다.")
    result["warnings"].append(
        "창호·난간·마감과 반복 층은 예시입니다. 근거 없는 면은 표시하지 않습니다."
    )
    return result
