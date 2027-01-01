"""Non-quantifying ground evidence projected from directed, placed hatch loops.

Legacy study meshes participate in approved reviews. Keep them byte-for-byte
and derive a separate layer for precise picking and detailed issue.
"""

from functools import reduce
from itertools import pairwise

import shapely as sh

from . import surface_grid, surface_patterns
from .exterior_geometry import curve, flatten, length, overlaps
from .site_editions import evidence_digest as _digest
from .site_regions import coordinates, read_region
from .source_boundary import SourceBoundary
from .street_book import paper_hatches
from .street_ink import CHORD, JOIN, Source, Span

EDITION = "surfaces/2"
KINDS = {"water", "paving"}


def empty():
    return {
        "edition": EDITION,
        "sagitta_m": CHORD,
        "faces": [],
        "held": [],
        "fixture_paths": [],
        "paper_hatches": [],
    }


def _edge(data):
    a, b = data[:2], data[2:4]
    if len(data) == 7:
        return {"kind": "arc", **curve(a, b, data[4:6], data[6])}
    return {"kind": "line" if a != b else "zero", "start": a, "end": b}


def _ring(ent, path):
    return {
        "kind": ent.dxftype(),
        "layer": ent.dxf.layer,
        "normal": list(ent.dxf.extrusion),
        "handle": ent.dxf.handle,
        "closed": True,
        "issues": [],
        "edges": [_edge(e) for e in path],
    }


def _polygon(edges):
    points = []
    for edge in edges:
        points.extend(flatten(edge, CHORD)[:-1])
        if len(points) > 50000:
            raise ValueError("포장·수경 정점 한도 초과")
    shape = sh.Polygon(points)
    if not shape.is_valid or shape.area <= 0:
        raise ValueError("원선 재교차 또는 퇴화 경계")
    return shape


def _face(ent, area, matrix):
    if area["repaired"] or not area["area_m2"]:
        raise ValueError("면적 보정 또는 미확정 · 기존 표시만 유지")
    source = area.get("source_boundary")
    if source is None:
        source = read_region(ent, matrix, trace=SourceBoundary(matrix)).source_boundary
    if source["reason"]:
        raise ValueError(source["reason"])
    rings = [_ring(ent, path) for path in source["paths"]]
    # Included loops already encode Ignore/Outer/Normal parity. No closing
    # chord or make_valid here, even when a previous display was repaired.
    parts = [_polygon(rings[j]["edges"]) for j in source["included"]]
    shape = reduce(sh.symmetric_difference, parts)
    if (
        shape.is_empty
        or not shape.is_valid
        or abs(shape.area - area["area_m2"]) > (CHORD * shape.length + 1e-8)
    ):
        raise ValueError("곡선 원문과 상세 면을 대조하세요.")
    notes = []
    try:
        pattern = surface_patterns.strokes(ent, matrix, shape)
    except (ValueError, ArithmeticError, sh.errors.GEOSException) as exc:
        pattern = []
        notes.append(str(exc) if isinstance(exc, ValueError) else "무늬 판독 보류")
    return shape, {
        "path": area["path"],
        "kind": area["kind"],
        "rings": rings,
        "included": source["included"],
        "style": ent.dxf.hatch_style,
        "pattern": ent.dxf.pattern_name or "SOLID",
        "polygons": coordinates(shape),
        "area_m2": area["area_m2"],
        "mesh_m2": shape.area,
        "height_m": None,
        "strokes": pattern,
        "outlines": [],
        "notes": notes,
    }


def _street_edges(street):
    rows = {q["source"]["handle"]: q["source"] for q in street["sources"]}
    for feature in street["features"]:
        for part in feature["parts"]:
            for q in part["edges"] + part["braces"]:
                h, j = q["handle"], q["edge"]
                source = Source(h, j, rows[h]["edges"][j])
                yield "base/" + h, Span(source, q["t0"], q["t1"]).geometry()


def _shared(face, previous):
    """Slice at the limits of real overlap, retaining ownership on each span."""
    path = face["path"]
    for loop in face["included"]:
        for i, edge in enumerate(face["rings"][loop]["edges"]):
            if length(edge) <= JOIN:
                continue
            runs = [
                (match["start"], match["stop"], owner)
                for owner, other in previous
                for match in overlaps(edge, other)
                if match["offset_m"] <= JOIN
            ]
            stops = sorted({0.0, 1.0, *(x for a, b, _ in runs for x in (a, b))})
            for a, b in pairwise(stops):
                if (b - a) * length(edge) <= JOIN:
                    continue
                claim = next((h for u, v, h in runs if u <= a and b <= v), None)
                part = Span(Source(path, i, edge), a, b)
                face["outlines"].append(
                    {
                        "loop": loop,
                        "edge": i,
                        "t0": a,
                        "t1": b,
                        "points": flatten(part.geometry(), CHORD),
                        **({"shared": claim} if claim else {}),
                    }
                )
            previous.append(("base/" + path, edge))


def _preview_bounds(shape, fixtures):
    """Symbols crossing an explicit face must be above the fill, never burnt into ground below it."""
    sh.prepare(shape)
    for item in fixtures:
        if item["kind"] in ("play", "exercise"):
            continue
        if any(
            len(p) >= 2 and shape.intersects(sh.LineString(p)) for p in item["lines"]
        ):
            yield item["path"]


def read(base, matrix, areas, street, fixtures=(), facility=None):
    result = empty()
    if facility is not None:
        result["paper_hatches"] = list(paper_hatches(facility, street["books"]))
    previous = list(_street_edges(street))
    size = checks = 0
    origin = next(
        (surface_grid.center(a["polygons"]) for a in areas if a["kind"] == "site"), None
    )
    staged = []
    conflicts = set()
    for area in areas:
        if area["drawing"] != "base" or area["kind"] not in KINDS:
            continue
        path = area["path"]
        try:
            shape, face = _face(base.entitydb[path], area, matrix)
            face["grid"] = surface_grid.encode(face["polygons"], origin)
            n = sum(len(q["edges"]) for q in face["rings"])
            checks += n * (len(previous) + n + sum(count for _, _, count in staged))
            if checks > 2000000:
                raise ValueError("공유 구간 대조 한도 초과")
            for other, peer, _ in staged:
                if shape.intersects(other) and shape.intersection(other).area > 1e-8:
                    conflicts.update((path, peer["path"]))
            staged.append((shape, face, n))
        except (ValueError, ArithmeticError, sh.errors.GEOSException) as exc:
            if str(exc) == "DXF_RESOURCE_LIMIT":
                raise
            reason = str(exc) if isinstance(exc, ValueError) else "상세 면 판독 보류"
            result["held"].append({"path": path, "reason": reason})
    for _, face, _ in staged:
        if face["path"] in conflicts:
            result["held"].append(
                {
                    "path": face["path"],
                    "reason": "다른 포장·수경 면과 중복 · 적용 범위 확인 필요",
                }
            )
            continue
        _shared(face, previous)
        size += 2 * len(face["strokes"]) + sum(
            len(x["points"]) for x in face["outlines"]
        )
        if size > 200000:
            raise ValueError("DXF_RESOURCE_LIMIT")
        result["faces"].append(face)
    if result["faces"]:
        patches = sh.union_all(
            [shape for shape, f, _ in staged if f["path"] not in conflicts]
        )
        result["fixture_paths"] = list(_preview_bounds(patches, fixtures))
    return result


def finish(plan):
    return {**plan, "content_sha256": _digest(plan)}


def complete(layers):
    plan = (layers.get("annex") or {}).get("surfaces")
    if not isinstance(plan, dict) or plan.get("edition") != EDITION:
        return False
    try:
        expected = {
            a["path"]: a
            for a in layers.get("areas", [])
            if a["drawing"] == "base" and a["kind"] in KINDS
        }
        if plan.get("content_sha256") != _digest(plan) or plan["sagitta_m"] != CHORD:
            return False
        for face in plan["faces"]:
            original = expected.pop(face["path"])
            if (
                face["kind"] != original["kind"]
                or face["height_m"] is not None
                or face["area_m2"] != original["area_m2"]
                or not face["polygons"]
                or not face["grid"]["triangles"]
                or any(
                    t["handle"] != face["path"] or not t["closed"]
                    for t in face["rings"]
                )
            ):
                return False
        for hold in plan["held"]:
            expected.pop(hold["path"])
        allowed = {
            f["path"]
            for f in layers.get("fixtures", [])
            if f["kind"] not in ("play", "exercise")
        }
        rows = {
            r["name"]["handle"]
            for b in layers["annex"]["street"]["books"]
            for r in b["rows"]
        }
        return (
            not expected
            and set(plan["fixture_paths"]) <= allowed
            and all(item["cell"] in rows for item in plan["paper_hatches"])
        )
    except (TypeError, KeyError, IndexError, ValueError):
        return False


def water_evidence(annex, facility):
    """Promote the two model-space originals only after unique tip containment.

    The paper schedule and paper hatch stay in their own layout. A leader
    supplies a connection, not an independent water area or another unit.
    """
    faces = {f["path"]: f for f in annex.surfaces["faces"] if f["kind"] == "water"}
    seen = set()
    for book in annex.street["books"]:
        for row in book["rows"]:
            for ref in row["facilities"]:
                path, label = ref["path"], ref.get("arrow")
                if ref["type"] != "water" or path not in faces or not label:
                    continue
                key = (path, label["leader"], label["label"])
                if key in seen:
                    continue
                seen.add(key)
                linked = []
                for h, cat, name in [
                    (label["leader"], "direction", "수경 인출선"),
                    (label["label"], "label", "수경 명칭"),
                ]:
                    entry = annex.placed(
                        facility.entitydb[h],
                        annex.matrix,
                        cat,
                        name + " · " + label["text"],
                        drawing="facility",
                    )
                    if not entry:
                        continue
                    if cat == "direction":
                        if entry["points"][0] != label["tip"]:
                            annex.warnings.add(
                                h + " · 인출점과 등록 원선의 시작점 불일치"
                            )
                            continue
                        entry["notes"].append(
                            "시작점이 수면을 가리킵니다. 선형과 지시 위치만 복원했습니다."
                        )
                    item = annex.add(entry)
                    face = faces[path]
                    face.setdefault("links", []).append(
                        {"target": "facility/" + h, "relation": name}
                    )
                    item["links"].append(
                        {"target": "base/" + path, "relation": "인출점이 속한 수면"}
                    )
                    linked.append(item)
                if len(linked) == 2:
                    for a, b in (linked, linked[::-1]):
                        a["links"].append(
                            {"target": "facility/" + b["path"], "relation": b["title"]}
                        )
