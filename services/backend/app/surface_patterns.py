"""Project CAD hatch families in their own phase, then trim them to the filled set."""

import math

import shapely as sh
from ezdxf.math import Vec3

from .source_spatial import project_xy


def _intervals(dashes, lo, hi):
    if not dashes:
        yield lo, hi
        return
    period = math.fsum(map(abs, dashes))
    if period < 1e-8 or (hi - lo) * len(dashes) > period * 100000:
        raise ValueError("해치 반복 한도 초과")
    first = math.floor(lo / period)
    last = math.ceil(hi / period)
    for k in range(first, last):
        start = k * period
        for d in dashes:
            end = start + abs(d)
            if d > 0 and min(end, hi) - max(start, lo) > 1e-7:
                yield max(lo, start), min(hi, end)
            start = end


def strokes(entity, m, shape):
    """A negative offset reverses the row order, not the dash direction."""
    if entity.dxf.solid_fill:
        return []
    if not entity.pattern or not 0 < len(entity.pattern.lines) <= 256:
        raise ValueError("해치 패턴 정의 확인 필요")
    ocs = entity.ocs()

    def vector(v):
        q = ocs.to_wcs(Vec3(v))
        return m[0] * q.x + m[1] * q.y, m[3] * q.x + m[4] * q.y

    result = []
    xmin, ymin, xmax, ymax = shape.bounds
    corners = [(x, y) for x in (xmin, xmax) for y in (ymin, ymax)]
    budget = 10000
    for family in entity.pattern.lines:
        a, b = vector(Vec3.from_deg_angle(family.angle))
        z = math.hypot(a, b)
        u, v = a / z, b / z
        base = ocs.to_wcs(Vec3(family.base_point))
        px, py = project_xy(m, [base.x, base.y])
        dx, dy = vector(family.offset)
        step = u * dy - v * dx
        if abs(step) < 1e-8 or len(family.dash_length_items) > 128:
            raise ValueError("패턴 간격과 파선 정보 확인 필요")
        dashes = [d * z for d in family.dash_length_items]
        if 0 in dashes:
            raise ValueError("점 기호가 포함된 패턴 · 원선 경계만 표시")
        rows = [((y - py) * u - (x - px) * v) / step for x, y in corners]
        first, last = math.ceil(min(rows)), math.floor(max(rows))
        budget -= last - first + 1
        if budget < 0:
            raise ValueError("해치 선군 한도 초과")
        for row in range(first, last + 1):
            x, y = px + row * dx, py + row * dy
            limits = [(p - x) * u + (q - y) * v for p, q in corners]

            def point(t, x=x, y=y, u=u, v=v):
                return [x + u * t, y + v * t]

            guide = sh.LineString([point(min(limits) - 1), point(max(limits) + 1)])
            for part in sh.get_parts(guide.intersection(shape)):
                if not isinstance(part, sh.LineString) or part.length < 1e-7:
                    continue
                ends = [part.coords[0], part.coords[-1]]
                lo, hi = sorted((p - x) * u + (q - y) * v for p, q in ends)
                for start, end in _intervals(dashes, lo, hi):
                    result.append([point(start), point(end)])
                    if len(result) > 20000:
                        raise ValueError("해치 무늬 한도 초과")
    return result
