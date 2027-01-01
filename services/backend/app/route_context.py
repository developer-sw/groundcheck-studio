"""Read-only plan relationships. Proximity and shared centres are not pedestrian widths."""

import math
import re

import shapely as sh

from .exterior_geometry import flatten
from .street_ink import JOIN, _require


def _link(item, target, relation, distance=None):
    link = {"target": target, "relation": relation}
    if distance is not None:
        link["distance_m"] = distance
    if link not in item["links"]:
        item["links"].append(link)


def _axis(label, candidate, road):
    """Section perpendicular to text orientation, never a certified road width."""
    a = label["label"]["angle_rad"]
    x, y = label["label"]["point"]
    u, v = -math.sin(a), math.cos(a)
    d = road.length + candidate["closing_length_m"]
    probe = sh.LineString([(x - d * u, y - d * v), (x + d * u, y + d * v)])
    polygon = sh.Polygon([*road.coords, *candidate["boundary"]["points"]])
    if not polygon.is_valid or not polygon.contains(sh.Point(x, y)):
        return
    for part in sh.get_parts(probe.intersection(polygon)):
        if part.geom_type == "LineString" and part.distance(sh.Point(x, y)) < JOIN:
            return part.length


def _connections(row, lines, catalog, idx, budgets):
    label = row["label"]
    p = sh.Point(label["point"])
    near = []
    for j in idx.query(p, predicate="dwithin", distance=18):
        item = catalog[j]
        if item["role"] in ("marking", "placed"):
            continue
        gap = p.distance(lines[j])
        near.append((gap, int(j)))
    budgets[0] += len(near)
    _require(budgets[0] < 500000)
    for gap, j in sorted(near)[:4]:
        path = catalog[j]
        _link(path, "base/" + row["path"], label["text"] + " · 문자 정렬점과 원선", gap)
        _link(row, "base/" + path["path"], path["title"] + " · 문자 정렬점에서", gap)


def _radii(annex, paths):
    radial = []
    for f in annex.street["features"]:
        if f["kind"] != "radial_canopy":
            continue
        used = {(r["handle"], r["edge"]) for b in f["parts"] for r in b["edges"]}
        for ref in annex.street["sources"]:
            s = ref["source"]
            for n, e in enumerate(s["edges"]):
                if (s["handle"], n) in used and "center" in e:
                    radial.append((f["path"], e["center"]))
    _require(len(radial) * len(paths) <= 2000000)
    for path in paths:
        edges = path["source"]["edges"]
        if (
            path["role"] not in ("paving", "placed")
            or len(edges) != 1
            or edges[0]["kind"] != "line"
        ):
            continue
        a, b = edges[0]["start"], edges[0]["end"]
        if math.dist(a, b) <= JOIN:
            continue
        for tag, c in radial:
            offset = abs(
                (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            ) / math.dist(a, b)
            if offset < JOIN:
                path["title"] = "배치 방사선" if path.get("frame") else "포장 방사선"
                _link(
                    path, "facility/" + tag, "파고라 원호 중심을 지나는 연장선", offset
                )
                path["notes"].append(
                    "방사선 길이입니다. 통행 가능 폭은 별도 확인이 필요합니다."
                )
                break


def connect(plan, annex, guide):
    paths = plan["paths"]
    _radii(annex, paths)
    curves = [
        sh.LineString([p for slot in row["runs"] for p in slot["points"]])
        for row in paths
    ]
    idx = sh.STRtree(curves)
    catalog = {p["path"]: j for j, p in enumerate(paths)}
    budgets = [0]
    for row in annex.items.values():
        if row["drawing"] != "base" or not row.get("label"):
            continue
        caption = re.sub(r"\s+", "", row["label"]["text"])
        if not guide.search(caption):
            continue
        _connections(row, curves, paths, idx, budgets)
        if not re.search("도로|road", caption, re.IGNORECASE):
            continue
        for candidate in plan["closures"]:
            i = catalog[candidate["road"]]
            d = _axis(row, candidate, curves[i])
            if d is not None:
                rel = f"문자 직각 단면 약 {d:.4f} m · 결합 후보, 유효 폭 미확정"
                _link(paths[i], "base/" + row["path"], caption + " · " + rel)
                _link(row, "base/" + paths[i]["path"], rel)
    for f in annex.surfaces["faces"]:
        f.setdefault("links", [])
        perimeter = sh.MultiLineString([s["points"] for s in f["outlines"]])
        for j in idx.query(perimeter, predicate="dwithin", distance=0.0001):
            p = paths[j]
            _link(p, "base/" + f["path"], "포장·수경 원선 접점 후보")
            _link(f, "base/" + p["path"], p["title"] + " · 접점 후보")
        for item in annex.street["features"]:
            parts = sh.MultiLineString(
                [e["points"] for part in item["parts"] for e in part["edges"]]
            )
            gap = perimeter.distance(parts)
            if gap <= 0.25:
                _link(
                    f,
                    "facility/" + item["path"],
                    item["annotation"]["text"] + " · 표시 경계 근접",
                    gap,
                )


def relate_green(faces, greens):
    if not faces:
        return
    traces = []
    for entry in greens:
        if entry["drawing"] != "green":
            continue
        edges = entry["source"]["edges"]
        if edges and all("end" in e and "major" not in e for e in edges):
            traces.append(
                (entry["path"], sh.LineString([p for e in edges for p in flatten(e)]))
            )
    _require(len(faces) * len(traces) <= 200000)
    for face in faces:
        perimeter = sh.MultiLineString([s["points"] for s in face["outlines"]])
        for h, line in traces:
            dist = perimeter.distance(line)
            if dist <= 0.25:
                _link(face, "green/" + h, "녹지 경계 근접 · 표시 경로", dist)
