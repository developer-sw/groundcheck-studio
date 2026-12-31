"""Source-loop fills and patterned ink. Never close or union their outlines."""

import math
from itertools import islice

import shapely as sh
from ezdxf.math import Vec2
from ezdxf.render import hatching

from .adapters.dxf import Unsupported

MAX_LINES = 2048
MAX_FACES = 16000


def decoration(entity, surfaces, rings):
    """Index the exact boundary points (including islands) for solid ink.
    For patterns, use the DXF's already scaled, rotated and phased line
    families. Propagate unsupported strokes as notes, retaining the rings.
    """
    if entity.dxf.solid_fill:
        if entity.gradient is not None:
            return {"hatch_note": "그라데이션 · 원문 경계만 표시"}
        idx = {}
        for j, point in enumerate(p for ring in rings for p in ring):
            idx.setdefault(tuple(point), j)
        if len(idx) > MAX_FACES:
            return {"hatch_note": "채움 면 한도 · 원문 경계만 표시"}
        faces = []
        for face in surfaces:
            outer, *holes = face["rings"]
            triangles = sh.constrained_delaunay_triangles(sh.Polygon(outer, holes))
            for tri in triangles.geoms:
                faces.append([idx[q] for q in list(tri.exterior.coords)[:3]])
                if len(faces) > MAX_FACES:
                    return {"hatch_note": "채움 면 한도 · 원문 경계만 표시"}
        return {"faces": faces}

    try:
        if not entity.pattern or not 0 < len(entity.pattern.lines) <= 16:
            raise Unsupported("해치 무늬 정의 미확인")
        ocs = entity.ocs()
        z = entity.dxf.elevation.z

        def place(q):
            return list(ocs.to_wcs((q.x, q.y, z)))

        ink = []
        for base in hatching.pattern_baselines(entity, jiggle_origin=False):
            for face in surfaces:
                outline = [
                    [Vec2(ocs.from_wcs((x, y, ocs.uz.z * z))) for x, y in ring]
                    for ring in face["rings"]
                ]
                span = max(p.distance(outline[0][0]) for p in outline[0])
                if not math.isfinite(span) or span / abs(base.normal_distance) > 1024:
                    raise Unsupported("해치 간격 한도")
                for line in hatching.hatch_polygons(base, outline):
                    pattern = base.pattern_renderer(line.distance)
                    rows = pattern.render(line.start, line.end)
                    for a, b in islice(rows, MAX_LINES + 1):
                        if len(ink) >= MAX_LINES or a == b:
                            raise Unsupported("점 또는 고밀도 무늬")
                        ink.append([place(a), place(b)])
        if not ink:
            raise Unsupported("해치 선 없음")
    except (ArithmeticError, hatching.HatchingError, Unsupported) as exc:
        note = (
            str(exc) if isinstance(exc, Unsupported) else "해치 간격 또는 방향 미확인"
        )
        return {"hatch_note": note + " · 원문 경계만 표시"}
    return {"strokes": ink}
