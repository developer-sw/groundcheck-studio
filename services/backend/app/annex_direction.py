"""Discover repeating strokes and their direction marks near plan annotations."""

from collections import defaultdict
from itertools import pairwise
from statistics import median

from shapely.geometry import MultiPoint, Point
from shapely.ops import unary_union

from .annex_ink import relate


def _runs(lines):
    """Group equal chords by orientation, midpoint station and measured pitch.

    This window is for discovery only. The original endpoints are neither
    moved nor joined. Hatch pattern edges are not counted as guide strokes.
    """
    profiles = defaultdict(list)
    for item, segment in lines:
        if item["source"]["kind"] != "LINE" or not 0.3 <= segment.length <= 5:
            continue
        a, b = item["points"]
        u = complex(*b) - complex(*a)
        if u.real < -1e-8 or abs(u.real) <= 1e-8 and u.imag < 0:
            u = -u
        u /= abs(u)
        rot = (complex(*a) + complex(*b)) / 2 / u
        k = (
            round(u.real, 6),
            round(u.imag, 6),
            round(rot.real, 4),
            round(segment.length, 5),
        )
        profiles[k].append((rot.imag, item))

    for family in profiles.values():
        if len(family) < 3:
            continue
        order = sorted(family, key=lambda p: p[0])
        start = 0
        while start <= len(order) - 3:
            pitch = order[start + 1][0] - order[start][0]
            if not 0.06 <= pitch <= 0.65:
                start += 1
                continue
            end = start + 2
            while (
                end < len(order)
                and abs(order[end][0] - order[end - 1][0] - pitch) < 0.002
            ):
                end += 1
            if end - start < 3:
                start += 1
                continue
            positions, items = zip(*order[start:end], strict=True)
            yield list(items), median(b - a for a, b in pairwise(positions))
            start = end


def directions(collector, label, records):
    point = Point(label["label"]["point"])
    near = [
        (i, g)
        for i, g in records
        if g.length <= 14
        and point.distance(g) < 12
        and "hatch" not in i["source"]["layer"].lower()
    ]
    if len(near) > 1500:
        collector.warnings.add(label["path"] + " · 반복선 탐색 한도 초과")
        return
    groups = list(_runs(near))
    footprints = [
        MultiPoint([p for r in items for p in r["points"]]).convex_hull
        for items, _ in groups
    ]
    indices = {k for k, b in enumerate(footprints) if point.distance(b) <= 2.0}
    # Allow a change of direction around a common landing.
    seeds = tuple(indices)
    indices.update(
        k
        for k, b in enumerate(footprints)
        if any(b.distance(footprints[j]) <= 1.5 for j in seeds)
    )
    if not indices:
        label["notes"].append("가까운 반복선 판독 보류")
        return
    used = set()
    label["runs"] = []
    for j in sorted(indices):
        strokes, pitch = groups[j]
        lengths = [i["length_m"] for i in strokes]
        label["runs"].append(
            {
                "paths": [i["path"] for i in strokes],
                "pitch_m": pitch,
                "length_m": median(lengths),
            }
        )
        for r in strokes:
            used.add(r["path"])
            r["category"] = "repeat"
            r["title"] = label["title"] + " · 반복선"
            r["notes"].append(
                f"같은 방향 {len(strokes)}선 · 간격 {pitch * 1000:.3f} mm · 단수·단높이 미확인"
            )
            relate(collector.add(r), label, "반복 구간과 표기")
    label["notes"].append(
        "반복선 수는 계단 단수가 아닙니다. 높이·도착층·지하 연결은 미확인입니다."
    )
    hull = unary_union([footprints[j] for j in sorted(indices)])
    close = [
        (i, s) for i, s in near if i["path"] not in used and s.distance(hull) <= 2.6
    ]
    # One hop beyond the edge of the repeated group captures the return
    # stroke around the landing. Do not walk arbitrary connected roads.
    first = [s for i, s in close if s.distance(hull) <= 0.4]
    if not first:
        return
    lines = unary_union(first)
    for row, s in close:
        if s.distance(lines) > 0.0001 and s.distance(hull) > 0.95:
            continue
        sym = row["source"]["layer"] == "0" or row["source"]["kind"] == "CIRCLE"
        row["category"] = "direction" if sym else "approach"
        row["title"] = label["title"] + (" · 방향 표시 후보" if sym else " · 인접 원선")
        row["notes"].append(
            "문자와 반복선에 가까운 원선 · 연결 여부와 통행 조건은 별도 확인"
        )
        relate(collector.add(row), label, "반복 구간에 인접", s.distance(hull))
