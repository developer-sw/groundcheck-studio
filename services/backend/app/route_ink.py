"""Read-only circulation linework. Keep intervals in their original direction.

Only finite common domains have a shared paint owner. Tiny vertices, terminal
bulges and alternate source references stay in the inspection record.
"""

import math
from itertools import pairwise

import shapely as sh

from .annex_ink import _metadata, _ring_area, _shape
from .equipment_curves import read_parts
from .exterior_geometry import length, overlaps
from .source_spatial import project_xy
from .street_ink import CHORD, JOIN, Source, Span, _require


def _samples(ent, m, version):
    a, b, _, d, e = m[:5]
    # Largest singular value bounds error in the registered frame.
    scale = (math.hypot(a + e, b - d) + math.hypot(a - e, b + d)) / 2
    parts, closed, _, _ = read_parts(ent, CHORD / scale, version)
    (points,) = parts
    return [project_xy(m, [p[0], p[1]]) for p in points], closed


def _ellipse(ent, m, points):
    # Preserve partial arcs and the WCS axes. Keep a right-handed frame, so
    # a reverse normal or a reflected placement reverses the signed sweep.
    d = ent.dxf
    v = d.extrusion.normalize()
    if math.hypot(v.x, v.y) > 1e-9:
        raise ValueError("경사 타원의 평면 원선 보류")

    def axis(p):
        return [m[0] * p.x + m[1] * p.y, m[3] * p.x + m[4] * p.y]

    major = axis(d.major_axis)
    minor = axis(v.cross(d.major_axis) * d.ratio)
    sign = 1 if major[0] * minor[1] > major[1] * minor[0] else -1
    sweep = d.end_param - d.start_param
    return {
        "kind": "ellipse",
        "start": points[0],
        "end": points[-1],
        "center": project_xy(m, [d.center.x, d.center.y]),
        "major": major,
        "minor": [sign * x for x in minor],
        "ratio": d.ratio,
        "start_rad": d.start_param * sign,
        "sweep_rad": (sweep if sweep > 0 else sweep % math.tau) * sign,
    }


def read(ent, m, path, role, title, version):
    kind = ent.dxftype()
    row = {
        "path": path,
        "role": role,
        "title": title,
        "runs": [],
        "links": [],
        "notes": [],
    }
    if kind == "LWPOLYLINE" and not ent.closed and len(ent):
        row["unused_end_bulge"] = float(ent[-1][4])
    if kind in {"POLYLINE", "ELLIPSE", "SPLINE"}:
        points, closed = _samples(ent, m, version)
        ink = _metadata(ent)
        if kind == "ELLIPSE":
            ink["edges"] = [_ellipse(ent, m, points)]
        ink["closed"] = closed
        row["source"] = ink
        row["runs"] = [{"edge": 0, "points": points, "t0": 0, "t1": 1}]
        row["length_m"] = None
        row["notes"].append("곡선·적합 정점의 표시 경로 · 해석 연장 미산정")
        return row
    if kind == "ARC" and (ent.dxf.end_angle - ent.dxf.start_angle) % 360 == 0:
        raise ValueError("동일각 원호 · 전원과 영각을 판별할 수 없습니다.")
    if (
        kind == "LINE"
        and abs(ent.dxf.start.z - ent.dxf.end.z) * math.hypot(m[0], m[3]) > JOIN
    ):
        raise ValueError("높이가 다른 선 · 평면 경로 보류")
    src = row["source"] = _shape(ent, m)
    edges = src["edges"]
    if not edges or any(
        math.dist(a["end"], b["start"]) > JOIN for a, b in pairwise(edges)
    ):
        raise ValueError("연속된 평면 원선 미확인")
    if any(e["kind"] in {"tiny", "zero"} and e.get("bulge") for e in edges):
        raise ValueError("극소 현의 원호 해석 보류")
    if any(e.get("major") for e in edges):
        raise ValueError("해치 안의 타원 원선 · 별도 판독 필요")
    _require(len(edges) <= 2048)
    row["length_m"] = math.fsum(map(length, edges))
    if row["length_m"] <= JOIN:
        raise ValueError("도면 정밀도 이하의 경로")
    return row


def _extent(edge):
    if "center" in edge:
        x, y = edge["center"]
        r = edge["radius_m"]
        return sh.box(x - r, y - r, x + r, y + r)
    return sh.box(*edge["start"], *edge["end"])


def _painted(annex):
    for name, item in annex.items.items():
        if item["drawing"] == "base":
            for e in item["source"]["edges"]:
                if e["kind"] in {"line", "arc"}:
                    yield name, e
    for s in annex.surfaces["faces"]:
        for j in s["included"]:
            for e in s["rings"][j]["edges"]:
                yield "base/" + s["path"], e
    sources = {s["source"]["handle"]: s["source"] for s in annex.street["sources"]}
    for f in annex.street["features"]:
        for part in f["parts"]:
            for run in part["edges"] + part["braces"]:
                h, j = run["handle"], run["edge"]
                edge = Source(h, j, sources[h]["edges"][j])
                yield (
                    "facility/" + f["path"],
                    Span(edge, run["t0"], run["t1"]).geometry(),
                )


def _intervals(source, selected):
    matches = []
    e = source.info
    for name, prior in selected:
        if prior.get("kind") == "zero":
            continue
        for m in overlaps(e, prior):
            if m["offset_m"] <= JOIN:
                matches.append((m["start"], m["stop"], name))
    stops = sorted({0.0, 1.0, *(v for a, b, _ in matches for v in (a, b))})
    for a, b in pairwise(stops):
        if (b - a) * length(e) <= JOIN:
            continue
        owners = list(
            dict.fromkeys(h for start, end, h in matches if start <= a and end >= b)
        )
        run = Span(source, a, b).record()
        del run["handle"]
        if owners:
            run["shared"] = owners
        yield run


def partition(paths, annex):
    """Index bounds, then test the analytical finite curves, never their chords."""
    records = []
    painted = list(_painted(annex))
    for p in paths:
        if p["runs"]:
            continue
        for i, e in enumerate(p["source"]["edges"]):
            if length(e) > JOIN:
                records.append((p, Source(p["path"], i, e)))
    fixed = len(painted)
    index = painted + [("base/" + s.handle, s.info) for _, s in records]
    _require(len(index) <= 45000)
    tree = sh.STRtree([_extent(e) for _, e in index])
    visits = 0
    count = sum(len(r["points"]) for p in paths for r in p["runs"])
    for pos, (p, s) in enumerate(records, fixed):
        box = _extent(s.info)
        a, b, c, d = box.bounds
        near = tree.query(sh.box(a - JOIN, b - JOIN, c + JOIN, d + JOIN))
        visits += len(near)
        _require(visits < 4000000)
        selected = [index[i] for i in sorted(near) if i < pos]
        for run in _intervals(s, selected):
            count += len(run["points"])
            _require(count <= 300000)
            p["runs"].append(run)
    _require(count <= 300000)


def _bridge(road, border):
    main = road["source"]["edges"]
    rest = border["source"]["edges"]
    if road["source"]["closed"] or len(main) < 2:
        return
    a, b = main[0]["start"], main[-1]["end"]
    if math.dist(a, b) <= JOIN:
        return
    for j, e in enumerate(rest):
        forward = math.dist(b, e["start"]) <= JOIN and math.dist(a, e["end"]) <= JOIN
        reverse = math.dist(b, e["end"]) <= JOIN and math.dist(a, e["start"]) <= JOIN
        if not (forward or reverse) or e["kind"] not in ("line", "arc"):
            continue
        # The return edge must continue an actual shared finite run. An
        # unrelated feature joining the two endpoints is not sufficient.
        shared = [
            (m, k)
            for m, k in (
                (main[-1], j - 1 if forward else j + 1),
                (main[0], j + 1 if forward else j - 1),
            )
            if 0 <= k < len(rest) or border["source"]["closed"]
        ]
        if not any(
            s["offset_m"] <= JOIN
            and min(length(t), length(rest[k % len(rest)])) - s["length_m"] <= JOIN
            for t, k in shared
            for s in overlaps(t, rest[k % len(rest)])
        ):
            continue
        bridge = Span(Source(border["path"], j, e))
        if reverse:
            bridge = bridge.reverse()
        closing = bridge.record()
        points = [p for run in road["runs"] for p in run["points"][:-1]] + closing[
            "points"
        ][:-1]
        if len(points) < 3:
            continue
        poly = sh.Polygon(points)
        if not poly.is_valid or poly.area <= JOIN**2:
            continue
        area = _ring_area([*main, bridge.geometry()])
        if abs(poly.area - area) > CHORD * poly.length + 1e-8:
            continue
        yield {
            "status": "comparison",
            "road": road["path"],
            "boundary": closing,
            "closing_length_m": length(e),
            "area_m2": area,
            "display_m2": poly.area,
        }


def proposals(paths):
    roads = [
        row for row in paths if row["role"] == "road" and row["length_m"] is not None
    ]
    borders = [
        row for row in paths if row["role"] == "border" and row["length_m"] is not None
    ]
    budget = sum(len(p["source"]["edges"]) for p in borders) * len(roads)
    _require(budget <= 2000000)
    for row in roads:
        candidates = [slot for b in borders for slot in _bridge(row, b)]
        if len(candidates) == 1:
            yield candidates[0]
        elif candidates:
            row["notes"].append("맞닿는 구역계가 여럿이라 결합 보류")
