"""Source paths for inspection only, decoded in the isolated DXF reader.

A boundary may be useful even when the fill cannot form a polygon. In
particular, keep independent starts and ends of hatch edges, including gaps.
Never close a chain based on endpoint proximity or orient it like a polygon.
"""

import math
from itertools import pairwise

import ezdxf
from ezdxf.entities.boundary_paths import ArcEdge, LineEdge, PolylinePath
from ezdxf.math import Vec3, bulge_to_arc

from .dxf import MAX_POINTS, Unsupported, circular_arc, drawing_units
from .dxf_hatch import MAX_LOOPS, limited_curve
from .dxf_instances import (
    MAX_DEFINITION_ENTITIES,
    MAX_DISPLAY_VERTICES,
    _finite,
    _metric_or_preview_tolerances,
    _vertices,
)


def _edge(points, curved=False):
    _finite(points)
    return {"points": [list(v) for v in points], "curved": curved}


def _polyline(vertices, closed, place, tolerance):
    if not 1 < len(vertices) <= MAX_POINTS:
        raise Unsupported("invalid vertex count")
    pairs = pairwise([*vertices, vertices[0]] if closed else vertices)
    for (x, y, bulge), (x2, y2, _) in pairs:
        start, end = Vec3(x, y), Vec3(x2, y2)
        if not bulge:
            yield _edge([place(start), place(end)])
            continue
        if start == end:
            raise Unsupported("invalid bulge")
        center, angle, _, radius = bulge_to_arc(start, end, bulge)
        arc = circular_arc(
            Vec3(center), radius, angle, 4 * math.atan(abs(bulge)), place, tolerance
        )
        if bulge < 0:
            arc.reverse()
        arc[0], arc[-1] = place(start), place(end)
        yield _edge(arc, True)


def _hatch(loop, place, tolerance):
    if isinstance(loop, PolylinePath):
        yield from _polyline(loop.vertices, loop.is_closed, place, tolerance)
        return
    for edge in loop.edges:
        if isinstance(edge, LineEdge):
            yield _edge([place(edge.start), place(edge.end)])
            continue
        if isinstance(edge, ArcEdge):
            sweep = math.radians((edge.end_angle - edge.start_angle) % 360)
            if not sweep and edge.end_angle != edge.start_angle:
                sweep = math.tau
            arc = circular_arc(
                Vec3(edge.center),
                edge.radius,
                math.radians(edge.start_angle),
                sweep,
                place,
                tolerance,
            )
        else:
            arc = [
                place(p)
                for p in limited_curve(edge.construction_tool().flattening(tolerance))
            ]
        if not edge.ccw:
            arc.reverse()
        yield _edge(arc, True)


def _paths(item, version, tolerance):
    kind = item.dxftype()
    closed = None
    warnings = []
    if kind == "HATCH":
        if not 0 < len(item.paths) <= MAX_LOOPS:
            raise Unsupported("hatch loop budget")
        ocs = item.ocs()

        def place(p):
            return ocs.to_wcs(Vec3(p[0], p[1], item.dxf.elevation.z))

        for index, loop in enumerate(item.paths):
            # An EdgePath has no explicit closed bit. Check its joins later.
            flag = bool(loop.is_closed) if isinstance(loop, PolylinePath) else None
            yield (
                index,
                flag,
                loop.source_boundary_objects,
                _hatch(loop, place, tolerance),
                [],
            )
        return
    if kind == "LWPOLYLINE" or (
        kind == "POLYLINE" and item.is_2d_polyline and not item.dxf.flags & 6
    ):
        closed = bool(item.is_closed)
        if kind == "LWPOLYLINE":
            z = item.dxf.elevation
            values = item.get_points("xyb")
        else:
            z = item.dxf.elevation.z
            values = [
                (v.dxf.location.x, v.dxf.location.y, v.dxf.bulge) for v in item.vertices
            ]
        ocs = item.ocs()

        def world(p):
            return ocs.to_wcs(Vec3(p[0], p[1], z))

        if item.has_width:
            warnings.append("폭이 있는 폴리선의 중심선입니다.")
        edges = _polyline(values, closed, world, tolerance)
    elif kind in {"LINE", "SPLINE", "ELLIPSE", "CIRCLE", "ARC", "POLYLINE"}:
        points, _, _ = _vertices(item, tolerance, {}, [], version)
        if len(points) < 2:
            raise Unsupported("empty curve")
        closed = (
            bool(item.is_closed)
            if kind == "POLYLINE"
            else kind == "CIRCLE" or bool(getattr(item, "closed", False))
        )
        if closed and points[-1] != points[0]:
            points.append(points[0])
        if kind == "POLYLINE":
            warnings.append("반입 판본의 폴리선 맞춤 표시입니다.")
        edges = [_edge(points, kind != "LINE")]
    else:
        return
    yield 0, closed, [], edges, warnings


def _outline(item):
    """Return WCS control vertices in entity order, before display cleanup."""
    if item.dxftype() == "LWPOLYLINE":
        values = item.get_points("xyb")
        z = item.dxf.elevation
    elif (
        item.dxftype() == "POLYLINE" and item.is_2d_polyline and not item.dxf.flags & 6
    ):
        values = [
            (p.dxf.location.x, p.dxf.location.y, p.dxf.bulge) for p in item.vertices
        ]
        z = item.dxf.elevation.z
    else:
        return
    if not 1 < len(values) <= MAX_POINTS:
        return
    ocs = item.ocs()
    vertices = [ocs.to_wcs(Vec3(x, y, z)) for x, y, _ in values]
    _finite(vertices)
    return {
        "points": [[v.x, v.y] for v in vertices],
        "closed": bool(item.is_closed),
        "curved_edges": [
            i
            for i, v in enumerate(values)
            if v[2] and (item.is_closed or i + 1 < len(values))
        ],
    }


def read(source, version, definitions, *, outlines=None):
    doc = ezdxf.readfile(source, errors="strict")
    _, factor = drawing_units(doc.header.get("$INSUNITS", 0))
    tolerance, _ = _metric_or_preview_tolerances(doc, factor)
    count = total = 0
    found = {}
    for block in doc.blocks:
        did = block.block_record_handle
        if block.is_any_layout or did not in definitions:
            continue
        paths, held = [], []
        for item in block:
            count += 1
            if count > MAX_DEFINITION_ENTITIES:
                raise ValueError("DXF_RESOURCE_LIMIT")
            try:
                for loop, closed, handles, chain, warnings in _paths(
                    item, version, tolerance
                ):
                    edges = []
                    for edge in chain:
                        total += len(edge["points"])
                        if total > MAX_DISPLAY_VERTICES:
                            raise ValueError("DXF_RESOURCE_LIMIT")
                        if len(edge["points"]) < 2:
                            raise Unsupported("empty edge")
                        edges.append(edge)
                    if edges:
                        paths.append(
                            {
                                "handle": item.dxf.handle,
                                "layer": item.dxf.layer,
                                "kind": item.dxftype(),
                                "loop": loop,
                                "closed": closed,
                                "boundary_handles": list(handles),
                                "edges": edges,
                                "warnings": warnings,
                            }
                        )
            except (Unsupported, ezdxf.DXFError, ArithmeticError, IndexError):
                held.append(item.dxf.handle)
        found[did] = {"block": block.block.dxf.handle, "paths": paths, "held": held}
    if outlines is None:
        return found
    raw = {}
    # Only literal model-space handles may be read this way. A definition
    # vertex without its complete INSERT chain is not a world-space corner.
    owner = doc.modelspace().block_record_handle
    for handle in outlines:
        item = doc.entitydb.get(handle)
        if item is None or item.dxf.owner != owner:
            continue
        try:
            line = _outline(item)
        except (Unsupported, ezdxf.DXFError, ArithmeticError, IndexError):
            continue
        if line:
            total += len(line["points"])
            if total > MAX_DISPLAY_VERTICES:
                raise ValueError("DXF_RESOURCE_LIMIT")
            raw[handle] = line
    return {"blocks": found, "outlines": raw}
