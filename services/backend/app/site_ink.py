"""Layered plan evidence for picking. Never changes the adopted site reader.

Preserve even a rejected closing bulge. A hatch, its source and a companion
outline are separate readings, not extra beds or a licence to translate them.
"""

import math
from itertools import pairwise

from ezdxf.entities.boundary_paths import EllipseEdge, PolylinePath
from ezdxf.math import Vec3

from .adapters.exterior_plan import _boundary
from .boundary_math import JOIN_EPS
from .exterior_geometry import MATCH_M, at, curve
from .site_editions import PLAN_VIEW
from .source_boundary import MAX_EDGES
from .source_spatial import project_xy

MAX_REFERENCES = 4096
MAX_TRACE_EDGES = 40_000


def _ellipse(center, major, ratio, start, sweep):
    """Only a complete ellipse. The two axes retain the OCS orientation."""
    if (
        not math.isclose(abs(sweep), math.tau, rel_tol=0, abs_tol=1e-9)
        or not 0 < ratio <= 1
    ):
        raise ValueError("열린 타원 또는 축비를 확인하세요.")
    u, v = major
    if not math.hypot(u, v):
        raise ValueError("타원 주축 길이를 확인하세요.")
    point = [
        center[0] + u * math.cos(start) - v * ratio * math.sin(start),
        center[1] + v * math.cos(start) + u * ratio * math.sin(start),
    ]
    return {
        "kind": "ellipse",
        "start": point,
        "end": point,
        "center": center,
        "major": major,
        "minor": [-v * ratio, u * ratio],
        "ratio": ratio,
        "start_rad": start,
        "sweep_rad": sweep,
    }


def _poly(points, closed, xy, sign, scale, issues):
    if len(points) > MAX_EDGES:
        raise ValueError("원문 검토 구간 한도 초과")
    for p, q in pairwise(points + points[: int(closed)]):
        chord = math.dist(p[:2], q[:2])
        bulge = float(p[2])
        # Measure before translating/scaling: sub-ulp differences can
        # disappear (or be magnified) when projected in floating point.
        if chord * scale <= JOIN_EPS:
            yield {
                "kind": "zero" if chord == 0 else "tiny",
                "chord_units": chord,
                "start": xy(p[:2]),
                "end": xy(q[:2]),
                "bulge": bulge,
            }
        elif bulge:
            # The chord normal in source coordinates avoids recovering a
            # tiny angle as a difference of nearly perpendicular angles.
            dx, dy = q[0] - p[0], q[1] - p[1]
            offset = (1 / bulge - bulge) / 4
            center = xy(
                (
                    p[0] + dx / 2 - dy * offset,
                    p[1] + dy / 2 + dx * offset,
                )
            )
            if (
                max(math.ulp(c) for c in (*p[:2], *q[:2])) * abs(offset) * scale
                > MATCH_M
            ):
                issues.append(
                    "미세 굽음 · 끝점 정밀도에 민감한 원호 중심, 유효 구간과 현을 확인하세요."
                )
            yield {
                **curve(xy(p[:2]), xy(q[:2]), center, 4 * sign * math.atan(bulge)),
                "kind": "arc",
                "chord_units": chord,
                "bulge": bulge,
            }
        else:
            yield {
                "kind": "line",
                "start": xy(p[:2]),
                "end": xy(q[:2]),
                "chord_units": chord,
            }


def trace(entity, matrix, *, centerline_only=True):
    attrs = entity.dxf
    normal = attrs.extrusion
    scale = math.hypot(matrix[0], matrix[3])
    frame_sign = 1 if matrix[0] * matrix[4] > matrix[1] * matrix[3] else -1
    sign = frame_sign if normal.z >= 0 else -frame_sign
    issues = []
    result = {
        "handle": attrs.handle,
        "kind": entity.dxftype(),
        "layer": attrs.layer,
        "normal": list(normal),
        "edges": [],
        "closed": False,
        "issues": issues,
    }
    ocs = entity.ocs()

    def xy(p):
        v = ocs.to_wcs(Vec3(p))
        return project_xy(matrix, [v.x, v.y])

    def axis(p):
        return [matrix[0] * p.x + matrix[1] * p.y, matrix[3] * p.x + matrix[4] * p.y]

    def curves():
        if abs(normal.x) + abs(normal.y) > 1e-9 or abs(normal.z) < 1e-10:
            raise ValueError("기울어진 평면의 투영 보류")
        if entity.dxftype() == "LWPOLYLINE":
            if attrs.const_width:
                result["stroke_m"] = attrs.const_width * scale
            elif centerline_only and any(a or b for a, b in entity.get_points("se")):
                issues.append("가변 폭 · 중심선만 대조합니다.")
            if not entity.closed:
                issues.append("원문에 폐합 표시가 없습니다.")
            yield from _poly(
                list(entity.get_points("xyb")), entity.closed, xy, sign, scale, issues
            )
        elif entity.dxftype() == "ELLIPSE":
            # ELLIPSE axes are WCS. A reversed normal changes traversal,
            # not the centre or the major axis.
            yield _ellipse(
                project_xy(matrix, [attrs.center.x, attrs.center.y]),
                axis(attrs.major_axis),
                attrs.ratio,
                sign * attrs.start_param,
                sign * (attrs.end_param - attrs.start_param),
            )
        elif entity.dxftype() == "HATCH" and len(entity.paths) == 1:
            loop = entity.paths[0]
            if isinstance(loop, PolylinePath):
                if not loop.is_closed:
                    issues.append("열린 해치 외곽")
                yield from _poly(
                    list(loop.vertices), loop.is_closed, xy, sign, scale, issues
                )
            elif len(loop.edges) == 1 and isinstance(loop.edges[0], EllipseEdge):
                edge = loop.edges[0]
                start, end = edge.start_param, edge.end_param
                if not edge.ccw:
                    start, end = end, start
                yield _ellipse(
                    xy(edge.center),
                    axis(ocs.to_wcs(Vec3(edge.major_axis))),
                    edge.ratio,
                    sign * start,
                    sign * (end - start),
                )
            else:
                for segment in _boundary(loop, xy, sign):
                    yield {**segment, "kind": "arc" if "center" in segment else "line"}
        else:
            raise ValueError("복합 루프 또는 미지원 원선 · 채택 표시와 분리")

    edges = result["edges"]
    try:
        for edge in curves():
            if len(edges) >= MAX_EDGES:
                raise ValueError("원문 검토 구간 한도 초과")
            if edge["kind"] == "zero" and edge.get("bulge"):
                issues.append(f"{len(edges)}번 현 길이 0 · bulge 유지, 원호 생성 보류")
            elif edge["kind"] == "tiny" and edge.get("bulge"):
                issues.append(
                    f"{len(edges)}번 극소 현 · 수치 신뢰 한계 미만, 원호 해석 보류"
                )
            edges.append(edge)
        result["closed"] = (
            (entity.dxftype() != "LWPOLYLINE" or entity.closed)
            and not (
                entity.dxftype() == "HATCH"
                and len(entity.paths) == 1
                and isinstance(entity.paths[0], PolylinePath)
                and not entity.paths[0].is_closed
            )
            and bool(edges)
            and all(
                math.dist(a["end"], b["start"]) <= MATCH_M
                for a, b in pairwise(edges + edges[:1])
            )
        )
        if not result["closed"]:
            issues.append("원선 연결 미확인 · 자동 폐합하지 않음")
    except (TypeError, ValueError, ArithmeticError, AttributeError) as exc:
        edges.clear()
        issues.append(
            str(exc) if isinstance(exc, ValueError) else "지원하지 않는 경계 요소"
        )
    return result


def alignment(detail, base):
    """Corresponding controls in cyclic order, allowing reversed traversal.

    5 cm is a search window, not a snap or acceptance tolerance. Match
    vertices before comparing curvature, never by nominal area or label.
    """
    a, b = detail["edges"], base["edges"]
    n = len(a)
    if (
        not detail["closed"]
        or not base["closed"]
        or detail["issues"]
        or base["issues"]
        or len(b) != n
        or n < 3
        or n > 512
    ):
        return None
    window = 0.05
    candidates = []
    for start, item in enumerate(b):
        if math.dist(a[0]["start"], item["start"]) > window:
            continue
        for stride in (1, -1):
            indices = [(start + i * stride) % n for i in range(n)]
            offsets = []
            for e, j in zip(a, indices, strict=True):
                p, q = e["start"], b[j]["start"]
                if math.dist(p, q) > window:
                    break
                offsets.append([p[0] - q[0], p[1] - q[1]])
            if len(offsets) != n:
                continue
            edge_indices = indices if stride == 1 else indices[1:] + indices[:1]
            shift = [math.fsum(t) / n for t in zip(*offsets, strict=True)]
            mids = []
            for left, j in zip(a, edge_indices, strict=True):
                p = at(left, 0.5)
                q = at(b[j], 0.5)
                mids.append(math.dist(shift, [p[0] - q[0], p[1] - q[1]]))
            worst = mids.index(max(mids))
            candidates.append(
                {
                    "translation_m": shift,
                    "max_vertex_m": max(math.hypot(*p) for p in offsets),
                    "residual_m": max(math.dist(shift, p) for p in offsets),
                    "midpoint_m": mids[worst],
                    "worst_edge": worst,
                    "base_edge": edge_indices[worst],
                    "reversed": stride < 0,
                }
            )
    return candidates[0] if len(candidates) == 1 else None


class PlanReview:
    """Collect annotations during the existing isolated read of each drawing."""

    def __init__(self, matrix):
        self.matrix = matrix
        self.remaining = MAX_TRACE_EDGES
        self.areas = []
        self.symbols = []
        self.warnings = []

    def _add(self, value):
        size = sum(len(t["edges"]) for t in [value["source"], *value["hatches"]])
        if "base" in value:
            size += len(value["base"]["edges"])
        if self.remaining < size or len(self.areas) >= MAX_REFERENCES:
            if not self.warnings:
                self.warnings.append(
                    "원선 대조 한도 초과 · 나머지 원문은 기존 판본에서 확인하세요."
                )
            return False
        self.remaining -= size
        self.areas.append(value)
        return True

    def green(self, doc, areas):
        for area in areas:
            source = doc.entitydb.get(area["path"])
            if source is None:
                continue
            refs = [doc.entitydb.get(h) for h in area["refs"]]
            hatches = [
                trace(e, self.matrix)
                for e in refs[:8]
                if e is not None and e.dxftype() == "HATCH"
            ]
            value = {
                "drawing": area["drawing"],
                "path": area["path"],
                "source": trace(source, self.matrix),
                "hatches": hatches,
            }
            if area["repaired"]:
                value["reason"] = (
                    "자기 접촉 또는 형상 보정 · 표시 내부의 원문 판정 보류"
                )
            elif len(refs) > 8:
                value["reason"] = "다수 연계 · 앞 8개 참조만 원선 대조"
            if not self._add(value):
                break

    def details(self, doc, base, areas):
        lookup = {}
        layers = {doc.entitydb[a["path"]].dxf.layer.casefold() for a in areas}
        for e in base.modelspace().query("LWPOLYLINE"):
            if e.dxf.layer.casefold() in layers and e.closed and 3 <= len(e) <= 512:
                lookup.setdefault((e.dxf.layer.casefold(), len(e)), []).append(e)
        budget = MAX_TRACE_EDGES
        for a in areas:
            entity = doc.entitydb[a["path"]]
            primary = trace(entity, self.matrix)
            value = {
                "drawing": a["drawing"],
                "path": a["path"],
                "source": primary,
                "hatches": [],
            }
            pairs = []
            for e in lookup.get(
                (primary["layer"].casefold(), len(primary["edges"])), []
            ):
                budget -= len(e)
                if budget < 0:
                    break
                other = trace(e, self.matrix)
                fit = alignment(primary, other)
                if fit is not None:
                    pairs.append((other, fit))
            if len(pairs) == 1 and budget >= 0:
                value["base"], value["compare"] = pairs[0]
            else:
                value["reason"] = (
                    "건축 기준의 대응 외곽이 없거나 유일하게 판별되지 않았습니다."
                )
            if not self._add(value):
                break

    def symbol(self, path, layer, insert, children):
        if len(self.symbols) < MAX_REFERENCES:
            self.symbols.append(
                {"path": path, "layer": layer, "insert": insert, "children": children}
            )
        elif "기호 원문 한도 초과" not in self.warnings:
            self.warnings.append("기호 원문 한도 초과")

    def result(self):
        return {
            "edition": PLAN_VIEW,
            "areas": self.areas,
            "symbols": self.symbols,
            "warnings": self.warnings,
        }
