"""Read closed planar CAD contours without substituting triangulated display area.

The analytic area adds each signed arc segment to the chord polygon. HATCH edge
directions are read in OCS. Only the display copy goes through make_valid.
"""

from dataclasses import dataclass
from math import atan, ceil, cos, dist, fsum, hypot, isclose, pi, sin, sqrt, tau

from ezdxf.entities.boundary_paths import ArcEdge, LineEdge, PolylinePath
from ezdxf.lldxf.const import (
    POLYLINE_SPLINE_FIT_VERTICES_ADDED,
    VTX_SPLINE_VERTEX_CREATED,
)
from shapely import Geometry, Polygon, make_valid, union_all

from .adapters.dxf import Unsupported
from .adapters.dxf_fit import display_vertices
from .site_editions import BOUNDARY, CURRENT, FITTED
from .source_boundary import SourceBoundary
from .source_spatial import project_xy

SAGITTA_M = 0.002
JOIN_M = 1e-6
MAX_CONTOUR_POINTS = 100_000


@dataclass
class Region:
    shape: Geometry
    area: float | None
    repaired: bool
    source_arcs: list[list[float]] | None = None
    source_boundary: dict | None = None


def _cross(a, b):
    return a[0] * b[1] - b[0] * a[1]


def _delta(a, b):
    return a[0] - b[0], a[1] - b[1]


def _curve(center, u, v, start, sweep):
    # Radius bounds the norm of the second derivative of this ellipse.
    radius = max(hypot(*u), hypot(*v))
    count = max(2, ceil(abs(sweep) * max(8 / pi, sqrt(radius / (8 * SAGITTA_M)))))
    if count > MAX_CONTOUR_POINTS:
        raise ValueError("DXF_RESOURCE_LIMIT")
    points = []
    for i in range(count + 1):
        a = start + sweep * i / count
        points.append([center[j] + u[j] * cos(a) + v[j] * sin(a) for j in (0, 1)])
    return points, _cross(u, v) * (sweep - sin(sweep)) / 2


def _bulge(a, b, value, trace=None):
    if not value or a == b:
        if trace:
            if value:
                trace.hold("길이가 0인 현의 원호 방향과 반경을 정할 수 없습니다.")
            trace.add([*a, *b])
        return [a, b], 0
    dx, dy = _delta(b, a)
    f = (1 / value - value) / 4
    center = [(a[0] + b[0]) / 2 - f * dy, (a[1] + b[1]) / 2 + f * dx]
    if trace:
        trace.add([*a, *b, *center, 4 * atan(value)])
    u = _delta(a, center)
    points, correction = _curve(center, u, (-u[1], u[0]), 0, 4 * atan(value))
    points[0], points[-1] = a, b
    return points, correction


def _edges(path, point, sign, source_arcs=None, trace=None):
    for edge in path.edges:
        a, b = point(edge.real_start_point), point(edge.real_end_point)
        if isinstance(edge, LineEdge):
            if trace:
                trace.add([*a, *b])
            yield [a, b], 0
        elif isinstance(edge, ArcEdge):
            center = point(edge.center)
            u = _delta(a, center)
            arc = ((edge.end_angle - edge.start_angle) % 360 or 360) * pi / 180
            sweep = sign * (arc if edge.ccw else -arc)
            if trace:
                trace.add([*a, *b, *center, sweep])
            if source_arcs is not None:
                source_arcs.append([*center, *u, sweep])
            pts, corr = _curve(center, u, (-u[1], u[0]), 0, sweep)
            pts[0], pts[-1] = a, b
            yield pts, corr
        else:
            raise Unsupported("검토가 필요한 HATCH 경계 곡선")


def _segments(vertices, point, sign, trace=None):
    # Bind each bulge to its original outgoing chord, including null chords.
    for left, right in zip(vertices, vertices[1:] + vertices[:1], strict=True):
        yield _bulge(point(left), point(right), sign * left[2], trace)


def _contour(segments):
    points = []
    chords = []
    for part, correction in segments:
        if points and dist(points[-1], part[0]) > JOIN_M:
            raise Unsupported("서로 이어지지 않는 HATCH 경계")
        if not points:
            points.append(part[0])
        chords.append(
            _cross(_delta(part[0], points[0]), _delta(part[-1], points[0])) / 2
            + correction
        )
        points.extend(part[1:])
        if len(points) > MAX_CONTOUR_POINTS:
            raise ValueError("DXF_RESOURCE_LIMIT")
    if len(points) < 4 or dist(points[0], points[-1]) > JOIN_M:
        raise Unsupported("폐합되지 않은 경계")
    points[-1] = points[0]
    return Polygon(points), abs(fsum(chords))


def parts(shape):
    if isinstance(shape, Polygon):
        return [shape] if not shape.is_empty and shape.area > 0 else []
    return [p for child in getattr(shape, "geoms", ()) for p in parts(child)]


def coordinates(shape):
    return [
        [[list(p) for p in ring.coords] for ring in (p.exterior, *p.interiors)]
        for p in parts(shape)
        # Omit numerical slivers below a square micrometre from display only.
        if p.area >= 1e-12
    ]


def _combine(rings, style=0):
    normalized = []
    repaired = False
    for p, area in rings:
        if not p.is_valid:
            repaired = True
            p = union_all(parts(make_valid(p)))
        if p.is_empty:
            raise Unsupported("면이 없는 경계")
        normalized.append((p, area))
    result = Polygon()
    area = 0.0
    ambiguous = False
    for p, a in sorted(normalized, key=lambda item: -item[0].area):
        if result.covers(p):
            if style != 2:
                result = result.difference(p)
                area -= a
        elif result.intersection(p).area > 0:
            ambiguous = True
            result = result.union(p)
        elif style != 1 or not any(
            other != p and other.covers(p) for other, _ in normalized
        ):
            result = result.union(p)
            area += a
    if result.is_empty:
        raise Unsupported("빈 영역")
    return Region(result, None if ambiguous else area, repaired or ambiguous)


def read_region(entity, matrix, *, reader_version=CURRENT, trace=None):
    """Model-space area in project metres, retaining source winding and holes."""
    typ = entity.dxftype()
    normal = entity.dxf.extrusion
    if abs(normal.x) + abs(normal.y) > 1e-9:
        raise Unsupported("기울어진 OCS 평면은 별도 검토가 필요합니다.")
    det = matrix[0] * matrix[4] - matrix[1] * matrix[3]
    sign = 1 if det * normal.z > 0 else -1

    def point(p):
        return project_xy(matrix, [p[0] if normal.z >= 0 else -p[0], p[1]])

    if typ == "ELLIPSE":
        if not isclose(
            entity.dxf.end_param - entity.dxf.start_param, tau, abs_tol=1e-8
        ):
            raise Unsupported("열린 타원")
        c = entity.dxf.center
        center = project_xy(matrix, [c.x, c.y])

        def project_axis(axis):
            return _delta(project_xy(matrix, [c.x + axis.x, c.y + axis.y]), center)

        major = project_axis(entity.dxf.major_axis)
        minor = project_axis(entity.minor_axis)
        ring, _ = _curve(center, major, minor, 0, tau)
        ring[-1] = ring[0]
        result = _combine([(Polygon(ring), pi * abs(_cross(major, minor)))])
        if trace:
            trace.start()
            trace.add([*center, *major, *minor])
            result.source_boundary = trace.summary(repaired=result.repaired)
        return result
    if typ == "HATCH":
        rings = []
        # A local parity check is defined only for a single circular chain.
        # Bound the side data per shape. Non-uniform calibration turns circles
        # into ellipses, for which a point/radius check would be misleading.
        arcs = None
        for path in entity.paths:
            if trace:
                trace.start()
            if isinstance(path, PolylinePath):
                if not path.is_closed:
                    raise Unsupported("열린 HATCH 경계")
                seq = _segments(list(path.vertices), point, sign, trace)
            else:
                if (
                    len(entity.paths) == 1
                    and 0 < len(path.edges) <= 512
                    and all(isinstance(edge, ArcEdge) for edge in path.edges)
                    and isclose(
                        hypot(matrix[0], matrix[3]), hypot(matrix[1], matrix[4])
                    )
                    and abs(matrix[0] * matrix[1] + matrix[3] * matrix[4])
                    <= abs(det) * 1e-10
                ):
                    arcs = []
                seq = _edges(path, point, sign, arcs, trace)
            rings.append(_contour(seq))
        result = _combine(rings, entity.dxf.hatch_style)
        if result.repaired:
            result.source_arcs = arcs
        if trace:
            result.source_boundary = trace.summary(
                repaired=result.repaired, style=entity.dxf.hatch_style
            )
        return result
    if typ == "LWPOLYLINE":
        vertices = list(entity.get_points("xyb"))
        closed = entity.closed
    elif typ == "POLYLINE" and entity.is_2d_polyline:
        if reader_version >= FITTED:
            samples = display_vertices(entity, {}, MAX_CONTOUR_POINTS)
            if samples and not entity.is_closed:
                raise Unsupported("열린 맞춤선 · 면 판정 보류")
            records = samples or entity.vertices
        else:
            # The archived area reader used flag 8 even when the stroke
            # reader for the same edition still included the control cage.
            fitted = entity.dxf.flags & POLYLINE_SPLINE_FIT_VERTICES_ADDED
            records = [
                p
                for p in entity.vertices
                if not fitted or p.dxf.flags & VTX_SPLINE_VERTEX_CREATED
            ]
        vertices = [(p.dxf.location.x, p.dxf.location.y, p.dxf.bulge) for p in records]
        closed = entity.is_closed
    else:
        raise Unsupported("평면 경계가 아닙니다.")
    if not closed and (
        not vertices or dist(point(vertices[0]), point(vertices[-1])) > JOIN_M
    ):
        raise Unsupported("열린 경계")
    if trace:
        trace.start()
        if not closed:
            trace.hold("원문에 폐합 표시가 없습니다. 자동으로 닫아 판정하지 않습니다.")
    result = _combine([_contour(_segments(vertices, point, sign, trace))])
    if trace:
        result.source_boundary = trace.summary(repaired=result.repaired)
    return result


def area(
    source,
    drawing,
    kind,
    label,
    matrix,
    *,
    refs=(),
    qty=None,
    unit=None,
    spec=None,
    height=None,
    reader_version=CURRENT,
):
    trace = SourceBoundary(matrix) if reader_version >= BOUNDARY else None
    shape = read_region(source, matrix, reader_version=reader_version, trace=trace)
    return {
        "path": source.dxf.handle,
        "drawing": drawing,
        "kind": kind,
        "label": label,
        "polygons": coordinates(shape.shape),
        "area_m2": shape.area,
        "display_m2": shape.shape.area,
        "quantity": qty,
        "unit": unit,
        "spec": spec,
        "height_m": height,
        "refs": list(dict.fromkeys(refs)),
        "repaired": shape.repaired,
        **({"source_boundary": shape.source_boundary} if shape.source_boundary else {}),
        **({"source_arcs": shape.source_arcs} if shape.source_arcs else {}),
    }


def strip_curves(layers):
    """Keep diagnostic arcs in the parser cache, out of site and GLB payloads."""
    return {
        **layers,
        "areas": [
            {
                k: v
                for k, v in area.items()
                if k not in ("source_arcs", "source_boundary")
            }
            for area in layers["areas"]
        ],
    }
