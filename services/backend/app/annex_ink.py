"""Place CAD annotations and curves in the licensed drawing set's review frame.

All matrices use ezdxf row vectors. A child acts first, then each parent,
then the approved XY calibration. No inferred height or wall participates.
"""

import math
from itertools import pairwise

from ezdxf.entities.boundary_paths import PolylinePath
from ezdxf.math import Matrix44, Vec3
from shapely.geometry import LineString, Polygon

from .adapters.dxf_instances import _placements
from .adapters.exterior_plan import _note, _project, _read_path, _similarity, _step
from .exterior_geometry import curve, flatten, length
from .site_ink import trace

PATH_TYPES = {"LINE", "ARC", "CIRCLE", "LWPOLYLINE", "HATCH"}
TEXT_TYPES = {"TEXT", "MTEXT"}


def compose(frame, transform):
    u, v = (transform.transform_direction(Vec3(a)) for a in [(1, 0), (0, 1)])
    if abs(u.z) + abs(v.z) > 1e-9:
        raise ValueError("기울어진 블록 · 평면 투영 보류")
    origin = _project(frame, transform.transform((0, 0, 0)))
    a, b, _, c, d = frame[:5]
    return [
        a * u.x + b * u.y,
        a * v.x + b * v.y,
        origin[0],
        c * u.x + d * u.y,
        c * v.x + d * v.y,
        origin[1],
        0,
        0,
        1,
    ]


def placements(doc, insert, remaining, ancestor=None, parent=None):
    block = doc.blocks.get(insert.dxf.name)
    if block is None or block.block.is_xref:
        return
    for cell, packed, _ in _placements(insert, remaining):
        local = Matrix44(packed)
        total = local @ ancestor if ancestor is not None else local
        step = _step(insert, block, cell, local)
        suffix = step["handle"] + (f"[{cell[0]},{cell[1]}]" if cell else "")
        place = {
            "drawing": "base",
            "path": parent["path"] + "/" + suffix if parent else suffix,
            "names": [*(parent["names"] if parent else []), insert.dxf.name],
            "chain": [*(parent["chain"] if parent else []), step],
        }
        yield block, total, place


def _metadata(entity):
    d = entity.dxf
    return {
        "handle": d.handle,
        "layer": d.layer,
        "kind": entity.dxftype(),
        "normal": list(
            d.get("extrusion", (0, 0, 1)) if d.is_supported("extrusion") else (0, 0, 1)
        ),
        "edges": [],
        "issues": [],
        "closed": False,
    }


def _shape(entity, m):
    if entity.dxftype() == "LEADER":
        if entity.dxf.path_type != 0:
            raise ValueError("곡선 인출선 · 직선으로 대체할 수 없습니다.")
        if not 2 <= len(entity.vertices) <= 2048:
            raise ValueError("인출선 꼭짓점 수 확인 필요")
        points = [_project(m, v) for v in entity.vertices]
        source = _metadata(entity)
        source["edges"] = [
            {"kind": "line", "start": p, "end": q}
            for p, q in pairwise(points)
            if p != q
        ]
        return source
    if entity.dxftype() == "LINE":
        # LINE coordinates are WCS even for a non-default extrusion.
        source = _metadata(entity)
        source["edges"] = [
            {
                "kind": "line",
                "start": _project(m, entity.dxf.start),
                "end": _project(m, entity.dxf.end),
            }
        ]
        return source
    sign = _similarity([m[0], m[3]], [m[1], m[4]])
    if entity.dxftype() in ("LWPOLYLINE", "HATCH"):
        return trace(entity, m, centerline_only=False)
    source = _metadata(entity)
    for closed, edges, _ in _read_path(entity, m, sign):
        source["closed"] = bool(closed)
        source["edges"] = [{**e, "kind": "arc"} for e in edges]
    return source


def _segments(polygon, point, direction, separation):
    # Intersect the infinite pattern in the hatch's own phase. Enumerating
    # from the object bounding box would shift the first and last stroke.
    ux, uy = direction
    nx, ny = -uy, ux
    x, y = point
    stride = abs(separation[0] * nx + separation[1] * ny)
    if stride < 1e-7:
        raise ValueError("해치 간격 판독 보류")
    uv = [
        ((a - x) * ux + (b - y) * uy, (a - x) * nx + (b - y) * ny)
        for a, b in polygon.exterior.coords
    ]
    along, across = zip(*uv, strict=True)
    low = math.ceil(min(across) / stride)
    high = math.floor(max(across) / stride)
    if high - low > 1024:
        raise ValueError("해치 패턴 한도 초과")
    lo, hi = min(along) - 1, max(along) + 1
    for j in range(low, high + 1):
        segment = LineString(
            [
                (x + u * ux + j * stride * nx, y + u * uy + j * stride * ny)
                for u in (lo, hi)
            ]
        ).intersection(polygon)
        for part in getattr(segment, "geoms", [segment]):
            if part.geom_type == "LineString" and part.length > 0:
                yield [list(part.coords[0]), list(part.coords[-1])]


def _strokes(entity, m, polygon):
    if entity.dxf.solid_fill:
        return []
    if not entity.pattern or len(entity.pattern.lines) > 16:
        raise ValueError("해치 패턴 정의 확인 필요")
    strokes = []
    ocs = entity.ocs()
    for family in entity.pattern.lines:
        if family.dash_length_items:
            raise ValueError("파선 해치 · 경계만 표시")

        def vector(v):
            q = ocs.to_wcs(Vec3(v))
            return m[0] * q.x + m[1] * q.y, m[3] * q.x + m[4] * q.y

        a, b = vector(Vec3.from_deg_angle(family.angle))
        z = math.hypot(a, b)
        xy = _project(m, ocs.to_wcs(Vec3(family.base_point)))
        for stroke in _segments(polygon, xy, (a / z, b / z), vector(family.offset)):
            if len(strokes) >= 2048:
                raise ValueError("해치 무늬 한도 초과")
            strokes.append(stroke)
    return strokes


def _ring_area(edges):
    # Shoelace with circular segment correction, translated close to zero.
    x, y = edges[0]["start"]
    terms = []
    for e in edges:
        a, b = e["start"]
        c, d = e["end"]
        terms.append((a - x) * (d - y) - (b - y) * (c - x))
        if "center" in e:
            w = e["sweep_rad"]
            terms.append(e["radius_m"] ** 2 * (w - math.sin(w)))
    return abs(math.fsum(terms)) * 0.5


def _label(entity, m, item):
    note = _note(entity, m)
    d = entity.dxf
    size = math.hypot(m[0], m[3])
    height = size * (d.height if entity.dxftype() == "TEXT" else d.char_height)
    direction = (
        entity.ocs().to_wcs(Vec3.from_deg_angle(d.rotation))
        if entity.dxftype() == "TEXT"
        else entity.get_text_direction()
    )
    angle = math.atan2(
        m[3] * direction.x + m[4] * direction.y, m[0] * direction.x + m[1] * direction.y
    )
    # A second independent text extent can be inferred from stored origin
    # and right/centre justification. It is not a measured glyph outline.
    extent = []
    if entity.dxftype() == "TEXT" and (
        (d.halign in (1, 2) and d.valign) or d.halign == 4
    ):
        x, y = note["insert"]
        a, b = note["point"]
        ux, uy = math.cos(angle), math.sin(angle)
        width = ((a - x) * ux + (b - y) * uy) * (2 if d.halign in (1, 4) else 1)
        if width > 0:
            extent = [
                [x + ux * i - uy * j, y + uy * i + ux * j]
                for i, j in [(0, 0), (width, 0), (width, height), (0, height)]
            ]
    item["label"] = {
        **note,
        "style": d.style or "STANDARD",
        "nominal_m": height,
        "angle_rad": angle,
        "extent": extent,
    }
    item["points"] = [note["point"]]
    item["notes"].append(
        "문자 정렬점 · 글꼴 범위는 근사입니다. 구조물 또는 설치점이 아닙니다."
    )


def _stroke(edge, start, end):
    """Butt ends and concentric offsets. Never Buffer/round a measured end."""
    if min(start, end) < 0 or max(start, end) <= 0:
        return None
    a, b = edge["start"], edge["end"]
    if edge["kind"] == "line":
        d = math.dist(a, b)
        if not d:
            return None
        u, v = (a[1] - b[1]) / d, (b[0] - a[0]) / d

        def point(p, w):
            return [p[0] + u * w * 0.5, p[1] + v * w * 0.5]

        ring = [point(a, start), point(b, end)]
        if end:
            ring.append(point(b, -end))
        if start:
            ring.append(point(a, -start))
        return ring
    if edge["kind"] != "arc" or start != end:
        return None
    c, r = edge["center"], edge["radius_m"]
    if start / 2 > r + 1.0e-10:
        return None

    def arc(offset):
        width = r + offset
        # At r == width/2 the inner edge consists of a single centre.
        if abs(width) <= 1.0e-10:
            return [c]

        def along(p):
            return [x + (y - x) * width / r for x, y in zip(c, p, strict=True)]

        return flatten(curve(along(a), along(b), c, edge["sweep_rad"]))

    return arc(start / 2) + arc(-start / 2)[::-1]


def _ribbon(item, scale, widths):
    source = item["source"]
    w = source.get("stroke_m")
    if w is None and "widths" not in item:
        return
    if len(source["edges"]) == 1 and not source["closed"]:
        ends = [w, w] if w is not None else [v * scale for v in widths[0]]
        ring = _stroke(source["edges"][0], *ends)
        if ring and Polygon(ring).is_valid:
            item["ribbon"] = {"ring": ring, "ends_m": ends}
            return
    item["notes"].append("원문 폭은 보존합니다. 이음부·반경·폭 확인 필요 · 중심선 표시")


def occurrence(entity, matrix, category, title, *, frame=None, drawing="base"):
    """Retain one record per source occurrence, not per unique XY sequence."""
    h = entity.dxf.handle
    item = {
        "drawing": drawing,
        "path": f"{frame['path']}/{h}" if frame else h,
        "title": title,
        "category": category,
        "notes": [],
        "links": [],
    }
    if frame:
        item["frame"] = frame["path"]
    if entity.get_reactors():
        item["reactors"] = list(entity.get_reactors())
    if entity.dxftype() in TEXT_TYPES:
        item["source"] = _metadata(entity)
        _label(entity, matrix, item)
        return item
    source = item["source"] = _shape(entity, matrix)
    edges = source["edges"]
    if not edges or any(
        math.dist(a["end"], b["start"]) > 1e-8 for a, b in pairwise(edges)
    ):
        raise ValueError("연속 평면 경계 미확인")
    if entity.dxftype() == "LWPOLYLINE":
        # Keep segment widths in drawing units as distinct from the distance
        # between two parallel paths or a symbol's display thickness.
        widths = [list(w) for w in entity.get_points("se")]
        if any(a or b for a, b in widths):
            item["widths"] = widths
        _ribbon(item, math.hypot(matrix[0], matrix[3]), widths)
        item["repeated"] = tuple(entity[0][:2]) == tuple(entity[-1][:2])
    points = [edges[0]["start"]]
    for edge in edges:
        points.extend(flatten(edge)[1:])
        if len(points) > 16384:
            raise ValueError("평면 표시점 한도 초과")
    item["points"] = points
    item["length_m"] = math.fsum(map(length, edges))
    if len(points) >= 4 and (source["closed"] or item.get("repeated")):
        if Polygon(points).is_valid and not any(
            e["kind"] == "tiny" and e.get("bulge") for e in edges
        ):
            item["area_m2"] = _ring_area(edges)
            if not source["closed"]:
                item["notes"].append(
                    "원문 첫점과 끝점 일치 · 폐합 플래그 꺼짐. 경로 면적만 대조합니다."
                )
        else:
            item["notes"].append("경계 유효성 확인 필요 · 면적 보류")
    if entity.dxftype() == "HATCH":
        loop = entity.paths[0]
        refs = list(loop.source_boundary_objects)
        fill = item["hatch"] = {
            "references": refs,
            "associative": bool(entity.dxf.associative),
            "boundary": "polyline" if isinstance(loop, PolylinePath) else "edges",
            "loop_flags": loop.path_type_flags,
            "pattern": entity.dxf.pattern_name or "SOLID",
            "reciprocal": False,
            "strokes": [],
        }
        if source["closed"] and "area_m2" in item:
            try:
                fill["strokes"] = _strokes(entity, matrix, Polygon(points))
            except ValueError as exc:
                item["notes"].append(str(exc))
    return item


def key(item):
    return item["drawing"] + "/" + item["path"]


def relate(a, b, reason, distance=None):
    for left, right in ((a, b), (b, a)):
        link = {"target": key(right), "relation": reason}
        if distance is not None:
            link["distance_m"] = distance
        if link not in left["links"]:
            left["links"].append(link)
