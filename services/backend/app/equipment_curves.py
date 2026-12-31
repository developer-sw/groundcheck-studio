"""Bounded source-space strokes for machine and playground plans.

Precision is specified *after* the largest registered placement. A definition
can be reused under different signs, units and non-uniform scales.
"""

import math
from functools import lru_cache

import numpy as np
from ezdxf.math import Vec3

from .adapters.dxf import MAX_CURVE_SEGMENTS, MAX_POINTS, Unsupported
from .adapters.dxf_hatch import hatch_surfaces
from .adapters.dxf_instances import _vertices
from .equipment_hatch import decoration
from .site_editions import cad_reader

TOLERANCE_M = 0.000025


@lru_cache(maxsize=8)
def _bernstein(degree):
    t = np.linspace(0, 1, degree + 1)
    matrix = np.array(
        [
            [
                math.comb(degree, i) * x**i * (1 - x) ** (degree - i)
                for i in range(degree + 1)
            ]
            for x in t
        ]
    )
    return t, np.linalg.inv(matrix)


def _spans(entity):
    """Convert polynomial spans in homogeneous coordinates, preserving weights.

    De Boor evaluated on an unisolvent grid and then converted to Bézier
    coefficients. Translating away the first control reduces cancellation.
    The common, single clamped span already is a Bézier polygon.
    """
    spline = entity.construction_tool()
    degree = spline.degree
    if not 1 <= degree <= 7 or spline.count > MAX_CURVE_SEGMENTS + degree:
        raise Unsupported("spline degree or control budget")
    points = np.asarray(spline.control_points, dtype=float)
    u = np.asarray(spline.knots(), dtype=float)
    if (
        len(u) != len(points) + degree + 1
        or not np.isfinite(u).all()
        or (np.diff(u) < 0).any()
    ):
        raise Unsupported("invalid knot vector")
    first = points[0]
    cp = np.column_stack((points - first, np.ones(len(points))))
    if spline.is_rational:
        weights = np.asarray(spline.weights())
        if np.any(weights <= 0) or not np.isfinite(weights).all():
            raise Unsupported("nonpositive rational weight")
        cp *= weights[:, None]
    for k in range(degree, len(points)):
        if u[k] == u[k + 1]:
            continue
        part = cp[k - degree : k + 1]
        if u[k - degree] == u[k] and u[k + 1] == u[k + 1 + degree]:
            yield first, part
            continue
        grid, inv = _bernstein(degree)
        t = u[k] + grid * (u[k + 1] - u[k])
        work = np.broadcast_to(part, (degree + 1, *part.shape)).copy()
        for j in range(1, degree + 1):
            start = u[k - degree + j : k + 1]
            end = u[k + 1 : k + degree + 2 - j]
            weights = ((t[:, None] - start) / (end - start))[:, :, None]
            work[:, j:] += (1 - weights) * (work[:, j - 1 : -1] - work[:, j:])
        yield first, inv @ work[:, -1]


def _flatten(entity, tol):
    result = []
    for origin, span in _spans(entity):
        if not np.isfinite(span).all() or np.min(span[:, 3]) <= 0:
            raise Unsupported("invalid homogeneous control")
        pending = [span]
        while pending:
            part = pending.pop()
            points = part[:, :3] / part[:, 3:4]
            if not result:
                result.append(origin + points[0])
            elif math.dist(origin + points[0], result[-1]) > tol / 8:
                raise Unsupported("discontinuous spline")
            d = points[-1] - points[0]
            v = points[1:-1] - points[0]
            length = d @ d
            if length:
                v = v - np.clip(v @ d / length, 0, 1)[:, None] * d
            # A positive rational Bézier arc lies in its control hull.
            if ((v * v).sum(axis=1) > tol * tol).any():
                if len(pending) > 36:
                    raise Unsupported("spline subdivision depth")
                left, right = [part[0]], [part[-1]]
                while len(part) > 1:
                    part = (part[1:] + part[:-1]) / 2
                    left.append(part[0])
                    right.append(part[-1])
                pending.extend([np.array(right[::-1]), np.array(left)])
            else:
                result.append(origin + points[-1])
            if len(result) + len(pending) > MAX_CURVE_SEGMENTS + 1:
                raise Unsupported("spline segment budget")
    if len(result) < 2:
        raise Unsupported("empty spline")
    return result


def _ellipse(e, tol):
    # WCS major axis. The normal determines the sense of the minor axis.
    d = e.dxf
    axis = d.major_axis
    other = d.extrusion.normalize().cross(axis) * d.ratio
    span = d.end_param - d.start_param
    if not span or not 0 < d.ratio <= 1:
        raise Unsupported("degenerate ellipse")
    if span < 0:
        span %= math.tau
    n = max(3, math.ceil(span * math.sqrt(axis.magnitude / (8 * tol))))
    if n > MAX_CURVE_SEGMENTS or not 0 < span <= math.tau + 1e-10:
        raise Unsupported("ellipse parameter or segment budget")
    return [
        d.center + axis * math.cos(t) + other * math.sin(t)
        for t in np.linspace(d.start_param, d.start_param + span, n + 1)
    ]


def _poly_info(entity):
    # Vertex records retain the final, unused bulge of an open polyline.
    if entity.dxftype() == "POLYLINE":
        d = entity.dxf
        vertices = [
            [v.dxf.start_width, v.dxf.end_width, v.dxf.bulge] for v in entity.vertices
        ]
        return {
            "widths_bulges": vertices,
            "defaults": [d.default_start_width, d.default_end_width],
            "vertex_flags": [v.dxf.flags for v in entity.vertices],
            "tangents_deg": [v.dxf.get("tangent", None) for v in entity.vertices],
            "vertex_handles": [v.dxf.handle for v in entity.vertices],
            "flags": d.flags,
        }
    vertices = [list(p) for p in entity.get_points("seb")]
    if any(any(x) for x in vertices) or entity.dxf.const_width:
        return {"widths_bulges": vertices, "defaults": [entity.dxf.const_width] * 2}
    return {}


def read_parts(e, tol, reader_version):
    """Return parts, closure, grouped source properties and sparse evidence."""
    d = e.dxf
    kind = e.dxftype()
    if kind == "SPLINE":
        # Retain the distinction even if a converter supplied additional
        # control vertices for an original fit sequence.
        shape = (
            d.degree,
            len(e.knots),
            len(e.control_points),
            len(e.weights),
            len(e.fit_points),
            bool(d.flags & 2),
        )
        return [_flatten(e, tol)], bool(d.flags & 1), shape, {}
    if kind == "ELLIPSE":
        info = {"parameters": [d.start_param, d.end_param], "normal": list(d.extrusion)}
        return (
            [_ellipse(e, tol)],
            math.isclose(
                d.end_param - d.start_param, math.tau, abs_tol=1e-12, rel_tol=0
            ),
            None,
            info,
        )
    if kind == "HATCH":
        meta = {}

        def budget(count):
            if count > MAX_POINTS:
                raise ValueError("DXF_RESOURCE_LIMIT")

        if not math.isclose(abs(e.ocs().uz.z), 1, abs_tol=1e-12, rel_tol=0):
            raise Unsupported("tilted hatch")
        rings = []
        surfaces = hatch_surfaces(e, tol, meta, MAX_POINTS, budget, source_rings=rings)
        z = e.ocs().uz.z * d.elevation.z
        return (
            [[(x, y, z) for x, y in ring] for ring in rings],
            True,
            None,
            {
                "pattern": d.pattern_name or "SOLID",
                "depths": meta["boundary_depths"],
                **decoration(e, surfaces, rings),
                "boundary_refs": meta["source_boundary_handles"],
                "flags": d.hatch_style,
            },
        )
    if kind in ("TEXT", "MTEXT"):
        at = e.ocs().to_wcs(e.get_placement()[1]) if kind == "TEXT" else d.insert
        return [[at]], False, None, {"text": e.plain_text().strip()}
    if kind == "ARC" and (d.end_angle - d.start_angle) % 360 == 0:
        raise Unsupported("coincident arc angles")
    attrs = {}
    points, shape, _ = _vertices(e, tol, attrs, [], cad_reader(reader_version))
    closed = shape == "polygon"
    if closed and points and Vec3(points[-1]) != Vec3(points[0]):
        points.append(points[0])
    if len(points) < 2:
        raise Unsupported("not a drawable path")
    info = _poly_info(e) if kind in {"POLYLINE", "LWPOLYLINE"} else {}
    if "polyline_fit" in attrs:
        info["indices"] = attrs["polyline_fit"]["display_indices"]
    return [points], closed, None, info
