"""Project registered plan and detail boundaries; associate source symbols to labels."""

import itertools
import math
import re
from collections import Counter, defaultdict

from ezdxf.math import Matrix44
from shapely import Point, Polygon, union_all
from shapely.errors import GEOSException

from . import (
    route_plan,
    site_canopy,
    site_equipment,
    site_street,
    site_surfaces,
    street_book,
)
from .adapters.dxf import MAX_NESTING, MAX_POINTS, Unsupported
from .adapters.dxf_instances import MAX_INSTANCES, _placements, _vertices
from .adapters.exterior_plan import _step
from .site_editions import CURRENT, cad_reader
from .site_regions import SAGITTA_M, area
from .source_spatial import project_xy

_STROKES = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"}


def _project(m, p):
    return project_xy(m, [p[0], p[1]])


def _stroke(e, tolerance, reader_version=CURRENT, trace=None):
    pts, shape, _ = _vertices(
        e, tolerance, trace if trace is not None else {}, [], cad_reader(reader_version)
    )
    if shape == "polygon" and pts and pts[0] != pts[-1]:
        pts.append(pts[0])
    return pts


def _type(name):
    name = re.sub(r"\s+", "", name).lower()
    if "테이블" in name or "table" in name:
        return "table"
    if "보관소" in name or "재활용" in name:
        return "recycle"
    if "파고라" in name or "퍼걸러" in name or "pergola" in name:
        return "pergola"
    if "의자" in name or "bench" in name:
        return "bench"
    if "주차" in name or re.search(r"\bpark(?:ing)?\d*\b", name):
        return "parking"
    return None


def _details(doc, matrix, notes, reader_version):
    items = []
    for e in doc.modelspace().query("LWPOLYLINE POLYLINE"):
        layer = e.dxf.layer.casefold()
        if not ("상세" in layer and ("bound" in layer or "경계" in layer)):
            continue
        try:
            items.append(
                area(
                    e,
                    "facility",
                    "detail",
                    "상세 검토 구역",
                    matrix,
                    reader_version=reader_version,
                )
            )
        except (Unsupported, GEOSException):
            notes.append(f"상세 경계 {e.dxf.handle} 보류")
    return items


def _rows(doc):
    result = defaultdict(list)
    for layout in doc.layouts:
        if layout.name == "Model":
            continue
        texts = list(layout.query("TEXT"))
        for label in texts:
            key = _type(label.dxf.text)
            if not key:
                continue
            x, y, _ = label.dxf.insert
            row = [
                t
                for t in texts
                if t.dxf.insert.x > x
                and abs(t.dxf.insert.y - y) < label.dxf.height * 0.5
                and t.dxf.text.strip().isdigit()
            ]
            if row:
                cell = min(row, key=lambda v: v.dxf.insert.x)
                result[key].append(
                    (
                        label.dxf.text.strip(),
                        int(cell.dxf.text),
                        label.dxf.handle,
                        cell.dxf.handle,
                    )
                )
    return result


def _definition(
    block, tolerance, seen=(), *, reader_version=CURRENT, notes=None, skipped=None
):
    """Evaluate nested symbol strokes once before placement and thin only display paths."""
    if block.name in seen or len(seen) >= MAX_NESTING:
        raise ValueError("DXF_RESOURCE_LIMIT")
    count = 0
    for item in block:
        if item.dxftype() == "INSERT":
            child = item.block()
            if not child or child.block.is_xref:
                if skipped is not None:
                    skipped.add(item.dxf.handle)
                continue
            for cell, m, _ in _placements(item, MAX_INSTANCES):
                transform = Matrix44(m)
                for path, info in _definition(
                    child,
                    tolerance,
                    (*seen, block.name),
                    reader_version=reader_version,
                    notes=notes,
                    skipped=skipped,
                ):
                    count += len(path)
                    if count > MAX_POINTS:
                        raise ValueError("DXF_RESOURCE_LIMIT")
                    yield (
                        list(transform.transform_vertices(path)),
                        {
                            **info,
                            "chain": [_step(item, child, cell, m), *info["chain"]],
                        },
                    )
        elif item.dxftype() in _STROKES:
            try:
                pts = _stroke(item, tolerance, reader_version)
            except Unsupported as exc:
                if skipped is not None:
                    skipped.add(item.dxf.handle)
                if reader_version != 1 and notes is not None:
                    notes.append(
                        f"시설 정의 {block.name}/{item.dxf.handle} 판독 보류 · {exc}"
                    )
                continue
            count += len(pts)
            if count > MAX_POINTS:
                raise ValueError("DXF_RESOURCE_LIMIT")
            if len(pts) > 1:
                yield (
                    pts,
                    {
                        "handle": item.dxf.handle,
                        "kind": item.dxftype(),
                        "layer": item.dxf.layer,
                        "chain": [],
                        "closed": bool(getattr(item, "is_closed", False)),
                    },
                )
        elif skipped is not None:
            # Unknown children may extend beyond a visible rectangle.
            skipped.add(item.dxf.handle)


def _dimensions(block, tolerance, reader_version, notes):
    skipped = set()
    paths = list(
        _definition(
            block,
            tolerance,
            reader_version=reader_version,
            notes=notes,
            skipped=skipped,
        )
    )
    if not paths:
        return None
    pts = [v for ps, _ in paths for v in ps]
    x0, x1 = min(p.x for p in pts), max(p.x for p in pts)
    y0, y1 = min(p.y for p in pts), max(p.y for p in pts)
    if not x1 > x0 or not y1 > y0:
        return None
    ranked = sorted(
        paths,
        key=lambda row: sum(a.distance(b) for a, b in itertools.pairwise(row[0])),
        reverse=True,
    )
    display = []
    budget = 420
    for path, info in ranked[:48]:
        if len(path) > budget:
            continue
        display.append((path, info))
        budget -= len(path)
    complete = len(display) == len(paths) and not skipped
    return [(x0 + x1) / 2, (y0 + y1) / 2, 0], x1 - x0, y1 - y0, display, complete


def _symbols(
    base,
    frame,
    detail,
    tolerance,
    reader_version,
    notes,
    evidence,
    frames,
    *,
    equipment=False,
):
    definitions = {}
    placed = []
    for e in base.modelspace().query("INSERT"):
        name, layer = e.dxf.name, e.dxf.layer
        kind = _type(name) or _type(layer)
        if equipment and not kind:
            kind = site_equipment.equipment_kind(
                layer
            ) or site_equipment.equipment_kind(name)
        block = e.block()
        if (
            not block
            or block.block.is_xref
            or not (
                kind
                or "시설" in layer
                or re.search(r"계획[-_](?:plan|hatch)", layer, re.IGNORECASE)
            )
        ):
            continue
        if name not in definitions:
            definitions[name] = _dimensions(block, tolerance, reader_version, notes)
        if not definitions[name] and kind not in site_equipment.KINDS:
            continue
        # A hatch-only / collinear symbol need not have a two-dimensional
        # overview. Its evidence pass owns the final display bounds.
        center, w, d, paths, complete = definitions[name] or (
            block.block.dxf.base_point,
            0,
            0,
            [],
            False,
        )
        for cell, values, origin in _placements(e, MAX_INSTANCES - len(placed)):
            t = Matrix44(values)
            xy = _project(frame, t.transform(center))

            def direction(axis, transform=t):
                v = transform.transform_direction(axis)
                return frame[0] * v.x + frame[1] * v.y, frame[3] * v.x + frame[4] * v.y

            u, v = direction((1, 0, 0)), direction((0, 1, 0))
            item = {
                "path": e.dxf.handle + (f"[{cell[0]},{cell[1]}]" if cell else ""),
                "label": name.rsplit("$0$", 1)[-1],
                "kind": kind,
                "xy": xy,
                "origin": _project(frame, origin),
                "angle_deg": math.degrees(math.atan2(u[1], u[0])),
                "width_m": w * math.hypot(*u),
                "depth_m": d * math.hypot(*v),
                "reflected": u[0] * v[1] - u[1] * v[0] < 0,
                "inside_detail": bool(detail.covers(Point(xy))),
                "lines": [
                    [_project(frame, t.transform(p)) for p in line] for line, _ in paths
                ],
            }
            if frames is not None and kind in (None, "pergola") and complete:
                # A tilted plate can have a rectangular projection. Do not
                # turn that projection into evidence of a horizontal frame.
                z = [t.transform(p).z for line, _ in paths for p in line]
                if (max(z) - min(z)) * math.hypot(frame[0], frame[3]) <= 1e-7:
                    fit = site_canopy.footprint(
                        base, item["lines"], [info for _, info in paths]
                    )
                    if fit:
                        frames[item["path"]] = fit
            if evidence is not None:
                evidence.symbol(
                    item["path"],
                    layer,
                    _step(e, block, cell, values),
                    [info for _, info in paths],
                )
            placed.append((name, layer, item))
    return placed


def _bind(placed, doc, matrix, frames, detail, rows):
    """Infer a role for a repeated anonymous block only from local leader support."""
    labels = list(doc.modelspace().query("TEXT"))
    links = defaultdict(list)
    arrows = defaultdict(list)
    anchors = site_canopy.text_anchors(labels) if frames is not None else {}
    if labels:
        for lead in doc.modelspace().query("LEADER"):
            if len(lead.vertices) < 2:
                continue
            text = min(labels, key=lambda t: t.dxf.insert.distance(lead.vertices[-1]))
            if frames is not None:
                caption = site_canopy.local_caption(lead.vertices[-1], anchors)
                if caption is not None and _type(caption.dxf.text) == "pergola":
                    text = caption
                elif _type(text.dxf.text) == "pergola":
                    continue
            label = text.dxf.text.strip()
            kind = _type(label)
            if kind not in {"bench", "pergola"}:
                continue
            tip = _project(matrix, lead.vertices[0])
            near = []
            for name, layer, symbol in placed:
                if symbol["kind"] and symbol["kind"] != kind:
                    continue
                basis = symbol
                if frames is not None and kind == "pergola":
                    fit = frames.get(symbol["path"])
                    if not fit:
                        continue
                    basis = fit[0]
                w, d = basis["width_m"], basis["depth_m"]
                x, y = [a - b for a, b in zip(tip, basis["xy"], strict=True)]
                a = math.radians(basis["angle_deg"])
                u, v = (
                    x * math.cos(a) + y * math.sin(a),
                    y * math.cos(a) - x * math.sin(a),
                )
                if abs(u) <= w / 2 and abs(v) <= d / 2:
                    near.append((name, symbol["path"]))
            if len(near) == 1:
                name, path = near[0]
                links[name].append((label, lead.dxf.handle, text.dxf.handle))
                if frames is not None and kind == "pergola":
                    arrows[name].append(
                        site_canopy.annotation(path, lead, text, anchors, tip)
                    )
    fixtures = []
    for name, layer, item in placed:
        refs = links[name]
        if refs and len({t[0] for t in refs}) == 1:
            item.update(kind=_type(refs[0][0]), label=refs[0][0])
        if not item["kind"]:
            if "시설" not in layer:
                continue
            item["kind"] = "other"
            item["label"] = layer.rsplit("$0$", 1)[-1]
        if frames is not None and item["kind"] == "pergola":
            site_canopy.annotate(
                item,
                frames.get(item["path"]),
                detail,
                arrows[name],
                rows.get("pergola", ()),
            )
        fixtures.append(item)
    return fixtures, links


def _compare(fixtures, rows, links, notes):
    for key, role in (
        ("table", "야외 테이블"),
        ("bench", "의자"),
        ("pergola", "파고라"),
        ("recycle", "재활용보관소"),
    ):
        group = [x for x in fixtures if x["kind"] == key]
        if not group:
            continue
        inside = sum(x["inside_detail"] for x in group)
        evidence = rows.get(key, [])
        if len(evidence) > 1:
            evidence = [e for e in evidence if any(x["label"] == e[0] for x in group)]
        stated = "표 수량 미확인"
        if len(evidence) == 1:
            role, quantity, h1, h2 = evidence[0]
            stated = f"표 {quantity} ({h1}/{h2})"
        notes.append(
            f"{role} {len(group)}곳 · 상세 안 {inside}곳 · 밖 {len(group) - inside}곳 · {stated}. 배치 중심 기준으로 대조했습니다."
        )
        if key == "recycle":
            counts = Counter(
                int(m[1])
                for x in group
                if (m := re.search(r"보관소\s*(\d+)", x["label"]))
            )
            if sum(counts.values()) == len(group):
                terms = " + ".join(f"{counts[t]}×{t}" for t in sorted(counts))
                notes.append(
                    f"보관소 형식별 가설 {terms} = {sum(t * n for t, n in counts.items())}세트. 형식과 세트 환산은 미확정이며 위치를 복제하지 않습니다."
                )
    parking = [x for x in fixtures if x["kind"] == "parking"]
    if parking:
        notes.append(
            f"주차 기호 {len(parking)}개 · 반사 배치 {sum(x['reflected'] for x in parking)}개. 총 주차 가능 대수는 미확인입니다."
        )
    if links:
        notes.append(
            "익명 시설 블록은 시설계획도 지시선과 문자로 추정합니다. "
            + " · ".join(
                f"{t[0]} {t[1]}/{t[2]}" for refs in links.values() for t in refs
            )
        )


def read_plan(
    base,
    facility,
    matrix,
    notes,
    *,
    reader_version=CURRENT,
    evidence=None,
    render=True,
    annex=None,
):
    tolerance = 0.015 / math.hypot(matrix[0], matrix[3])
    items = _details(facility, matrix, notes, reader_version)
    if evidence is not None:
        evidence.details(facility, base, items)
    detail = union_all(
        [Polygon(p[0], p[1:]) for item in items for p in item["polygons"]]
    )
    frames = {} if render else None
    if annex is not None:
        books = list(street_book.books(facility, _definition, annex.street["warnings"]))
        annex.street["books"] = books
        rows = street_book.measured_rows(books, _type)
    else:
        rows = _rows(facility)
    placed = _symbols(
        base,
        matrix,
        detail,
        tolerance,
        reader_version,
        notes,
        evidence,
        frames,
        equipment=annex is not None,
    )
    fixtures, links = _bind(placed, facility, matrix, frames, detail, rows)
    if annex is not None:
        equipment = {
            i["path"]: i for i in fixtures if i["kind"] in site_equipment.KINDS
        }
        annex.equipment = site_equipment.read_equipment(
            base, facility, matrix, equipment, items, reader_version
        )
        drawn = {u["path"] for u in annex.equipment["units"] if "bounds" in u}
        for key, fixture in equipment.items():
            if key not in drawn:
                notes.append(f"기구 {key} 원선 미확인 · 표시 보류")
                fixtures.remove(fixture)
        notes.extend(annex.equipment["warnings"])
    if evidence is not None:
        ids = {item["path"] for item in fixtures}
        evidence.symbols = [q for q in evidence.symbols if q["path"] in ids]
    _compare(fixtures, rows, links, notes)
    lines = []
    levels = []
    candidates = []
    for e in base.modelspace():
        layer = e.dxf.layer.upper()
        typ = e.dxftype()
        try:
            if typ in {"POLYLINE", "LWPOLYLINE"} and "구역계" in layer:
                candidates.append(
                    area(
                        e,
                        "base",
                        "site",
                        "작업 경계 후보",
                        matrix,
                        reader_version=reader_version,
                    )
                )
            elif typ == "HATCH" and (
                "수경" in layer or "PAVE" in layer or "포장" in layer
            ):
                kind = "water" if "수경" in layer else "paving"
                items.append(
                    area(
                        e,
                        "base",
                        kind,
                        "수경" if kind == "water" else "포장",
                        matrix,
                        reader_version=reader_version,
                    )
                )
            elif typ in _STROKES and ("계획" in layer or "동선" in layer):
                source = {}
                pts = [
                    _project(matrix, p)
                    for p in _stroke(e, tolerance, reader_version, source)
                ]
                if len(pts) > 1:
                    lines.append(
                        {
                            "path": e.dxf.handle,
                            "kind": "paving" if "PAVE" in layer else "route",
                            "points": pts,
                            **(
                                {"fit": source["polyline_fit"]}
                                if "polyline_fit" in source
                                else {}
                            ),
                        }
                    )
            elif typ == "TEXT" and re.fullmatch(
                r"[+-]\d+(?:\.\d+)?", e.dxf.text.strip()
            ):
                position = e.ocs().to_wcs(e.dxf.insert)
                levels.append(
                    {
                        "path": e.dxf.handle,
                        "xy": _project(matrix, position),
                        "label": e.dxf.text.strip(),
                        "inside": False,
                    }
                )
        except (Unsupported, GEOSException) as exc:
            why = (
                f" · {exc}"
                if reader_version != 1 and isinstance(exc, Unsupported)
                else ""
            )
            notes.append(f"기준도 {e.dxf.handle} 형상 검토 필요{why}")
    if candidates:
        site = min(candidates, key=lambda a: a["display_m2"])
        shell = union_all([Polygon(p[0], p[1:]) for p in site["polygons"]])
        # Take the inner scope only for nested limits. Two sampled curves
        # may differ by at most the sum of their sagitta bounds.
        nested = all(
            union_all([Polygon(p[0], p[1:]) for p in other["polygons"]])
            .buffer(2 * SAGITTA_M)
            .covers(shell)
            for other in candidates
            if other is not site
        )
        if nested:
            items.append(site)
            for t in levels:
                t["inside"] = bool(shell.covers(Point(t["xy"])))
            notes.append(
                f"구역계 후보 {len(candidates)}개 중 안쪽 경계 {site['path']} 적용. 경계가 겹치는 부분은 표시용 면으로 검토합니다."
            )
        else:
            notes.append("작업 구역 후보가 분리되어 내부 표고 판정을 보류합니다.")
    summary = Counter(t["label"] for t in levels if t["inside"])
    notes.append(
        f"표고 형식 {len(levels)}개 · 삽입점 기준 내부 {sum(summary.values())}개 "
        + " · ".join(f"{k} {n}개" for k, n in sorted(summary.items()))
        + ". 표고 지시점과 실측 기준면은 미확인입니다. 상대 0m를 유지합니다."
    )
    notes.append(
        "상세 경계는 재료 면적에 합산하지 않습니다. 시설의 긴 선 중심 평면 요약은 실제 높이·마감의 근거가 아닙니다."
    )
    if annex is not None:
        site_street.read(annex.street, base, facility, matrix, fixtures, items, _type)
        annex.surfaces = site_surfaces.read(
            base, matrix, items, annex.street, fixtures, facility
        )
        site_surfaces.water_evidence(annex, facility)
        annex.routes = route_plan.read(annex, base, lines, fixtures, reader_version)
    return {"areas": items, "fixtures": fixtures, "lines": lines, "levels": levels}
