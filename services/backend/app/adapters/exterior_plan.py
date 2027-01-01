"""Analytic, model-space evidence outside the placed building definitions.

Runs inside the same isolated reader as the other CAD adapters. Retains
source edges, not a triangulated fill or a copy of the ground texture.
"""

import json
import math
import re
from itertools import pairwise
from zipfile import ZipFile

import ezdxf
import ezdxf.bbox
from ezdxf.entities.boundary_paths import ArcEdge, LineEdge, PolylinePath
from ezdxf.math import Matrix44, Vec3, bulge_to_arc

from ..exterior_geometry import curve
from ..site_parser import registration
from .dxf_instances import _placements

_GRID = re.compile(r"점자|촉지|tactile|braille|detectable.?warning", re.IGNORECASE)
_MAX_EDGES = 200_000


def _project(m, point):
    x, y = point[:2] if isinstance(point, (list, tuple)) else (point.x, point.y)
    return [m[0] * x + m[1] * y + m[2], m[3] * x + m[4] * y + m[5]]


def _similarity(vx, vy):
    a, b = vx[:2] if isinstance(vx, list) else (vx.x, vx.y)
    c, d = vy[:2] if isinstance(vy, list) else (vy.x, vy.y)
    det = a * d - b * c
    if (
        not det
        or not math.isclose(a * a + b * b, c * c + d * d, rel_tol=1e-8)
        or abs(a * c + b * d) > abs(det) * 1e-8
    ):
        raise ValueError("CAD_UNITS_REQUIRED")
    return 1 if det > 0 else -1


def _vertices(points, closed, xy, sign):
    for (x, y, bulge), (u, v, _) in pairwise(points + points[: int(closed)]):
        a, b = xy((x, y)), xy((u, v))
        if not bulge:
            yield {"start": a, "end": b}
        elif x == u and y == v:
            raise ValueError("INVALID_ARC")
        else:
            center, _, _, _ = bulge_to_arc((x, y), (u, v), bulge)
            yield {
                **curve(a, b, xy(center), 4 * sign * math.atan(bulge)),
                "bulge": bulge,
            }


def _boundary(loop, xy, sign):
    if isinstance(loop, PolylinePath):
        yield from _vertices(list(loop.vertices), loop.is_closed, xy, sign)
        return
    for item in loop.edges:
        if isinstance(item, LineEdge):
            yield {"start": xy(item.start), "end": xy(item.end)}
        elif isinstance(item, ArcEdge):
            # ezdxf normalizes both orientations to CCW in memory. real_*
            # restores the traversal direction of the actual boundary.
            angle = math.radians((item.end_angle - item.start_angle) % 360 or 360)
            yield curve(
                xy(item.real_start_point),
                xy(item.real_end_point),
                xy(item.center),
                angle * sign * (1 if item.ccw else -1),
            )
        else:
            raise TypeError("UNSUPPORTED_BOUNDARY")


def _read_path(entity, matrix, orientation):
    kind, d = entity.dxftype(), entity.dxf

    def mapped(point):
        return _project(matrix, point)

    if kind == "LINE":
        yield False, [{"start": mapped(d.start), "end": mapped(d.end)}], []
        return
    ocs = entity.ocs()
    if abs(ocs.uz.z) < 1 - 1e-10:
        raise ValueError("TILTED_PLAN")
    sign = orientation * (1 if ocs.uz.z > 0 else -1)

    def xy(point):
        return mapped(ocs.to_wcs(Vec3(point)))

    if kind == "LWPOLYLINE":
        vertices = list(entity.get_points("xyb"))
        yield entity.closed, list(_vertices(vertices, entity.closed, xy, sign)), []
    elif kind in ("ARC", "CIRCLE"):
        full = kind == "CIRCLE"
        center = xy(d.center)
        start = (
            mapped(entity.start_point)
            if not full
            else xy(d.center + Vec3(d.radius, 0, 0))
        )
        end = start if full else mapped(entity.end_point)
        angle = 360 if full else (d.end_angle - d.start_angle) % 360
        yield full, [curve(start, end, center, math.radians(angle) * sign)], []
    elif kind == "HATCH":
        for loop in entity.paths:
            edges = list(_boundary(loop, xy, sign))
            closed = bool(
                edges and math.dist(edges[0]["start"], edges[-1]["end"]) < 1e-7
            )
            yield closed, edges, list(loop.source_boundary_objects)


def _note(entity, matrix):
    if entity.dxftype() == "TEXT":
        alignment, point, end = entity.get_placement()
        anchor = entity.ocs().to_wcs(point)
        insert = entity.ocs().to_wcs(entity.dxf.insert)
        align = alignment.name
    else:
        insert = anchor = entity.dxf.insert
        align, end = "MTEXT-" + str(entity.dxf.attachment_point), None
    # The local font is a viewing aid. Neither bounds nor insertion point
    # specify the footprint of an opening.
    box = ezdxf.bbox.extents([entity], fast=True)
    bounds = [_project(matrix, p) for p in box.rect_vertices()] if box.has_data else []
    return {
        "text": entity.plain_text()[:1024],
        "point": _project(matrix, anchor),
        "insert": _project(matrix, insert),
        "alignment": align,
        "approximate_bounds": bounds,
        **(
            {"align_end": _project(matrix, entity.ocs().to_wcs(end))}
            if end is not None
            else {}
        ),
    }


def _step(insert, block, cell, transform):
    d = insert.dxf
    return {
        "handle": d.handle,
        "definition_id": block.block_record_handle,
        "block_handle": block.block.dxf.handle,
        "base": list(block.block.dxf.base_point),
        "extrusion": list(d.extrusion),
        "scale": [d.xscale, d.yscale, d.zscale],
        "rotation_deg": d.rotation,
        "insert": list(d.insert),
        "matrix": list(transform),
        **({"cell": cell} if cell is not None else {}),
    }


def _grids(doc, matrix, parent_id, warnings):
    """Find only labelled dot-grid blocks. Do not expand arbitrary symbols."""
    from shapely.geometry import Point, Polygon

    grids, parents = {}, {}
    for block in doc.blocks:
        if block.is_any_layout or block.block.is_xref:
            continue
        name = block.name.casefold()
        for item in block.query("INSERT"):
            parents.setdefault(item.dxf.name.casefold(), set()).add(name)
        frames, dots = [], []
        for item in block.query("LWPOLYLINE CIRCLE"):
            if _GRID.search(item.dxf.layer):
                (dots if item.dxftype() == "CIRCLE" else frames).append(item)
        if not dots:
            continue
        if len(frames) != 1 or len(dots) > 1024:
            warnings.add("점형 기호의 테두리 또는 점 개수를 확인하세요.")
            continue
        frame = frames[0]
        vertices = list(frame.vertices_in_wcs())
        if not frame.closed or len(vertices) != 4 or frame.has_arc or len(dots) < 4:
            warnings.add("점형 기호의 사각형 또는 원 배열을 확인하세요.")
            continue
        centers = [c.ocs().to_wcs(c.dxf.center) for c in dots]
        polygon = Polygon([(v.x, v.y) for v in vertices])
        if not polygon.is_valid or not all(
            polygon.contains(Point(v.x, v.y)) for v in centers
        ):
            warnings.add("테두리 안의 원 중심을 확인하세요.")
            continue
        grids[name] = frame, vertices, list(zip(dots, centers, strict=True))

    reachable, todo = set(grids), list(grids)
    while todo:
        for name in parents.get(todo.pop(), ()):
            if name not in reachable:
                reachable.add(name)
                todo.append(name)

    budget = [20000, _MAX_EDGES]
    factor = math.hypot(matrix[0], matrix[3])

    def visit(insert, ancestor, prefix, chain, seen):
        name = insert.dxf.name.casefold()
        if name not in reachable:
            return
        if name in seen or len(seen) >= 16:
            raise ValueError("DXF_RESOURCE_LIMIT")
        block = doc.blocks.get(insert.dxf.name)
        for cell, packed, point in _placements(insert, budget[0]):
            budget[0] -= 1
            local = Matrix44(packed)
            total = local @ ancestor
            step = _step(insert, block, cell, local)
            path = prefix + "/" + step["handle"]
            if cell is not None:
                path += f"[{cell[0]},{cell[1]}]"
            if name in grids:
                frame, vertices, dots = grids[name]
                u, v = (total.transform_direction(Vec3(a)) for a in [(1, 0), (0, 1)])
                try:
                    _similarity(u, v)
                    if abs(u.z) + abs(v.z) > 1e-9 or any(
                        abs(c.ocs().uz.z) < 1 - 1e-9 for c, _ in dots
                    ):
                        raise ValueError("TILTED_PLAN")
                except ValueError:
                    warnings.add(
                        "기울거나 비균일한 점형 기호는 원으로 확정하지 않습니다."
                    )
                    continue
                budget[1] -= len(dots) + 4
                if budget[1] < 0:
                    raise ValueError("DXF_RESOURCE_LIMIT")

                def xy(p, accumulated=total):
                    return _project(matrix, accumulated.transform(p))

                yield {
                    "id": path,
                    "chain": [*chain, step],
                    "placement": _project(matrix, ancestor.transform(point)),
                    "transform": list(total),
                    "frame_handle": frame.dxf.handle,
                    "layer": frame.dxf.layer,
                    "corners": [xy(v) for v in vertices],
                    "dots": [
                        {
                            "handle": item.dxf.handle,
                            "center": xy(c),
                            "radius_m": item.dxf.radius * factor * u.magnitude,
                        }
                        for item, c in dots
                    ],
                }
            for child in block.query("INSERT"):
                yield from visit(child, total, path, [*chain, step], seen | {name})

    for insert in doc.modelspace().query("INSERT"):
        yield from visit(insert, Matrix44(), parent_id, [], set())


def inspect_sheet(doc, matrix, role="base", version="local"):
    orientation = _similarity([matrix[0], matrix[3]], [matrix[1], matrix[4]])
    path = f"{role}/{version}/model"
    paths, notes, warnings = [], [], set()
    xrefs = []
    budget = _MAX_EDGES
    for entity in doc.modelspace():
        kind, d = entity.dxftype(), entity.dxf
        if kind == "INSERT":
            block = doc.blocks.get(d.name)
            if block is not None and block.block.is_xref:
                xrefs.append(_step(entity, block, None, entity.matrix44()))
            continue
        if role == "green" and kind not in ("LINE", "LWPOLYLINE", "HATCH", "ARC"):
            continue
        base = {
            "role": role,
            "id": path + "/" + d.handle,
            "handle": d.handle,
            "layer": d.layer,
            "kind": kind,
        }
        if kind in ("TEXT", "MTEXT"):
            if len(notes) >= 4096 or len(d.text) > 8192:
                raise ValueError("DXF_RESOURCE_LIMIT")
            if entity.plain_text().strip():
                notes.append({**base, **_note(entity, matrix)})
            continue
        if kind not in ("LINE", "LWPOLYLINE", "ARC", "CIRCLE", "HATCH"):
            continue
        try:
            for n, (closed, edges, refs) in enumerate(
                _read_path(entity, matrix, orientation)
            ):
                if not edges:
                    continue
                budget -= len(edges)
                if budget < 0:
                    raise ValueError("DXF_RESOURCE_LIMIT")
                row = {
                    **base,
                    "closed": closed,
                    "edges": edges,
                    "boundaries": refs,
                    "extrusion": list(d.extrusion),
                }
                if kind == "HATCH":
                    row.update(id=base["id"] + ":" + str(n), loop=n)
                paths.append(row)
        except (TypeError, ValueError) as exc:
            if str(exc) not in ("UNSUPPORTED_BOUNDARY", "TILTED_PLAN", "INVALID_ARC"):
                raise
            if len(warnings) < 32:
                warnings.add(f"{role} · {d.handle} · {exc}")
    tiles = list(_grids(doc, matrix, path, warnings)) if role == "base" else []
    return {
        "paths": paths,
        "notes": notes,
        "tiles": tiles,
        "xrefs": xrefs,
        "warnings": sorted(warnings),
    }


def read(source):
    from ..exterior_evidence import associate

    with ZipFile(source) as z:
        config = json.loads(z.read("inputs"))
        matrix = config["matrix"]

        def sheet(role):
            path = source.parent / (role + ".dxf")
            path.write_bytes(z.read(role))
            doc = ezdxf.readfile(path)
            if role != "base":
                registration(doc, math.hypot(matrix[0], matrix[3]))
            return inspect_sheet(doc, matrix, role, config[role])

        return associate(sheet("base"), sheet("green"), config["buildings"])
