"""Fixed metric geometry for vector, CAD and glTF exports."""

import hashlib
import io
import json
import math
import struct
from itertools import pairwise
from xml.etree import ElementTree as ET

import ezdxf
from ezdxf.lldxf.validator import is_valid_layer_name
from shapely import (
    constrained_delaunay_triangles,
    orient_polygons,
    remove_repeated_points,
)
from shapely.geometry import LineString, Polygon
from shapely.ops import triangulate

from .building_height import resolve_building
from .height_zones import build_mesh
from .store import Problem

COLORS = {
    "tree": "#3b7862",
    "shrub": "#75a36e",
    "facility": "#a26948",
    "path": "#637b91",
    "site_boundary": "#334d49",
    "planting_area": "#98bb88",
}
CAD_NOTE = "지원 객체의 검토 도면입니다. 원본 시트·도곽·HATCH 패턴·외부참조·특수 객체는 포함하지 않습니다. 검토한 경계의 내부 링은 별도 폐합선입니다."


def entities(snap):
    layers = set(snap["view"].get("layer_ids", []))
    return [
        e
        for e in snap["docs"]["scene"]["entities"]
        if not layers or e["layer_id"] in layers
    ]


def chains(e):
    g = e["geometry"]
    if g["type"] == "point":
        return [[g["coordinates"]]]
    if g["type"] == "polygon":
        return g["rings"]
    return [g["coordinates"]]


def prop(e, key):
    p = next(
        (p for p in e["properties"] if p["key"] == key and p["state"] != "unknown"), {}
    )
    return p.get("value") if type(p.get("value")) in (int, float) else None


def extent(items):
    points = (p for e in items for c in chains(e) for p in c)
    first = next(points, [0, 0])
    x0 = x1 = first[0]
    y0 = y1 = first[1]
    for x, y in points:
        x0 = min(x0, x)
        y0 = min(y0, y)
        x1 = max(x1, x)
        y1 = max(y1, y)
    return x0, y0, x1, y1


def svg(snap, definitions=None):
    items = entities(snap)
    x0, y0, x1, y1 = extent(items)
    width = max(1, x1 - x0)
    height = max(1, y1 - y0)
    scale = min(960 / width, 580 / height)
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 1020 720")
    ET.SubElement(root, "title").text = snap["project_name"] + " · 고정 배치"
    ET.SubElement(root, "metadata").text = json.dumps(
        {
            "review_context_id": snap["context"]["review_context_id"],
            "frame": snap["docs"]["frame"],
            "unit": "m",
        },
        ensure_ascii=False,
    )
    grp = ET.SubElement(
        root,
        "g",
        transform=f"translate(30 620) scale({scale} {-scale}) translate({-x0} {-y0})",
    )
    defs = ET.SubElement(root, "defs")
    symbols = {}
    for e in items:
        color = COLORS.get(e["kind"], "#657374")
        g = ET.SubElement(
            grp, "g", id=e["entity_id"], attrib={"data-layer": e["layer_id"]}
        )
        ET.SubElement(g, "title").text = e["label"]
        paths = chains(e)
        if e["geometry"]["type"] == "point":
            x, y = paths[0][0]
            r = prop(e, "canopy_radius_m")
            cad = e.get("cad_instance")
            if cad and cad["source_version_id"] in (definitions or {}) and planar(cad):
                key = (cad["source_version_id"], cad["definition_id"])
                if key not in symbols:
                    name = "symbol-" + str(len(symbols))
                    symbols[key] = name
                    elem = ET.SubElement(defs, "g", id=name)
                    for path in cad_paths(definitions[key[0]], key[1]):
                        if path:
                            ET.SubElement(
                                elem,
                                "path",
                                d="M" + " L".join(f"{px} {py}" for px, py in path),
                                fill="none",
                                attrib={"vector-effect": "non-scaling-stroke"},
                            )
                a, b, tx, c, d, ty = cad["display_transform"]
                ET.SubElement(
                    g,
                    "use",
                    href="#" + symbols[key],
                    stroke=color,
                    transform=f"translate({x} {y}) rotate({prop(e, 'rotation_deg') or 0}) matrix({a} {c} {b} {d} {tx} {ty})",
                )
            else:
                ET.SubElement(
                    g,
                    "circle",
                    cx=str(x),
                    cy=str(y),
                    r=str(r if r and r > 0 else 2 / scale),
                    fill=color,
                )
        else:
            closed = e["geometry"]["type"] == "polygon"
            d = " ".join(
                "M" + " L".join(f"{x} {y}" for x, y in c) + (" Z" if closed else "")
                for c in paths
            )
            ET.SubElement(
                g,
                "path",
                d=d,
                fill=color if closed else "none",
                stroke=color,
                attrib={
                    "fill-opacity": ".14",
                    "fill-rule": "evenodd",
                    "stroke-width": str(prop(e, "width_m") or 1 / scale),
                },
            )
    for y, label in [
        (25, snap["project_name"] + " · " + snap["context"]["scene_revision_id"]),
        (650, "레이어  " + ", ".join(sorted({e["layer_id"] for e in items}))),
        (690, "m"),
    ]:
        ET.SubElement(
            root, "text", x="30", y=str(y), attrib={"font-size": "13"}
        ).text = label
    bar = 10 ** math.floor(math.log10(100 / scale))
    ET.SubElement(root, "path", d=f"M55 686 h{bar * scale}", stroke="#233b38")
    ET.SubElement(root, "text", x=str(60 + bar * scale), y="690").text = f"{bar:g} m"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def planar(cad):
    t = cad["transform"]
    return bool(cad.get("display_transform")) and math.hypot(t[8], t[9]) <= 1e-12 * max(
        math.hypot(*t[8:11]), 1e-24
    )


def cad_paths(definitions, identifier):
    by_id = {d["definition_id"]: d for d in definitions}
    used = visits = 0

    def visit(key, parents, matrices):
        nonlocal used, visits
        visits += 1
        if key not in by_id or key in parents or len(parents) >= 16 or visits > 20000:
            raise Problem(
                422,
                "CAD_DEFINITION_LIMIT",
                "Nested CAD definition is missing or cyclic.",
            )
        d = by_id[key]
        for path in d["paths"]:
            pts = []
            used += len(path["points"])
            if used > 200000:
                raise Problem(
                    422, "CAD_DEFINITION_LIMIT", "Symbol point budget exceeded."
                )
            for x, y, z in path["points"]:
                for m in reversed(matrices):
                    x, y, z = (
                        x * m[0] + y * m[4] + z * m[8] + m[12],
                        x * m[1] + y * m[5] + z * m[9] + m[13],
                        x * m[2] + y * m[6] + z * m[10] + m[14],
                    )
                pts.append((x, y))
            yield pts
        for child in d["placements"]:
            if child.get("cad_role") != "xref":
                yield from visit(
                    child["definition_id"],
                    parents | {key},
                    matrices + [child["transform"]],
                )

    return visit(identifier, set(), [])


def circular(points, closed):
    """Fit only source-identified circular curves. Check every measured vertex within 1 mm."""
    pts = points[:-1] if closed and points[0] == points[-1] else points
    if len(pts) < 3:
        return None
    (ax, ay), (bx, by), (cx, cy) = pts[0], pts[len(pts) // 3], pts[2 * len(pts) // 3]
    u, v = bx - ax, by - ay
    w, h = cx - ax, cy - ay
    det = 2 * (u * h - w * v)
    if abs(det) < 1e-12:
        return None
    x = ax + ((u * u + v * v) * h - (w * w + h * h) * v) / det
    y = ay + (u * (w * w + h * h) - w * (u * u + v * v)) / det
    r = math.hypot(ax - x, ay - y)
    if any(abs(math.hypot(px - x, py - y) - r) > 0.001 for px, py in pts):
        return None
    angles = [math.degrees(math.atan2(py - y, px - x)) for px, py in pts]
    return (x, y), r, (angles[0], angles[-1]) if det > 0 else (angles[-1], angles[0])


def dxf(snap, definitions):
    doc = ezdxf.new("R2013")
    doc.units = 6
    doc.header["$DIMSTYLE"] = "Standard"
    doc.appids.new("GROUNDCHECK")
    m = doc.modelspace()
    symbols = {}
    layers = {}
    mapping = []
    omissions = [CAD_NOTE]
    native_only = bool(entities(snap))
    anchors = {a["evidence_id"]: a for a in snap["evidence"]}
    for e in entities(snap):
        layer = layers.setdefault(
            e["layer_id"],
            "GC_" + hashlib.sha256(e["layer_id"].encode()).hexdigest()[:14],
        )
        if layer not in doc.layers:
            doc.layers.new(layer)
        attrs = {"layer": layer}
        geom = e["geometry"]
        paths = chains(e)
        drawn = []
        cad = e.get("cad_instance")
        origin = next(
            (
                anchors[k]
                for k in e["evidence_ids"]
                if k in anchors and anchors[k]["locator_type"] == "dxf_entity"
            ),
            {},
        )
        feature = snap.get("cad_elements", {}).get(origin.get("candidate_id"), {})
        # Preserve model-space primitives for metric exchange. Block children
        # have a different coordinate frame and retain the symbol path below.
        primitive = (
            not cad
            and not feature.get("insert_path")
            and (
                (geom["type"] == "point" and feature.get("entity_type") == "POINT")
                or (
                    geom["type"] == "polygon"
                    and feature.get("entity_type") == "LWPOLYLINE"
                )
            )
        )
        native_only = native_only and primitive
        name = feature.get("source_layer")
        if (
            primitive
            and isinstance(name, str)
            and 0 < len(name) <= 255
            and name.isprintable()
            and is_valid_layer_name(name)
            and "|" not in name
            and name.upper() not in ("GC_INFO", "DEFPOINTS")
        ):
            if name not in doc.layers:
                doc.layers.new(name)
            attrs["layer"] = name
        handle = cad["insert_handle"] if cad else feature.get("handle")
        if (
            geom["type"] == "point"
            and feature.get("entity_type") in ("TEXT", "MTEXT", "ATTDEF", "ATTRIB")
            and origin.get("quote")
        ):
            # The reviewed anchor is in the metric scene; input typesetting is not surveyed geometry.
            xy = paths[0][0]
            drawn.append(
                m.add_mtext(
                    origin["quote"],
                    dxfattribs={
                        **attrs,
                        "insert": xy,
                        "char_height": 0.2,
                        "rotation": prop(e, "rotation_deg") or 0,
                    },
                )
            )
            if "문자 스타일·높이는 출력용 표기입니다." not in omissions:
                omissions.append("문자 스타일·높이는 출력용 표기입니다.")
        elif primitive and geom["type"] == "point":
            drawn.append(m.add_point(paths[0][0], dxfattribs=attrs))
        elif geom["type"] == "point":
            x, y = paths[0][0]
            r = prop(e, "canopy_radius_m")
            rotation = prop(e, "rotation_deg") or 0
            key = (
                (
                    cad["source_version_id"],
                    cad["definition_id"],
                    tuple(cad.get("display_transform") or []),
                )
                if cad
                else (e["kind"], r)
            )
            if key not in symbols:
                block = doc.blocks.new(
                    "GC_" + hashlib.sha256(repr(key).encode()).hexdigest()[:18]
                )
                symbols[key] = block.name
                if cad and cad["source_version_id"] in definitions and planar(cad):
                    a, b, tx, c, d, ty = cad["display_transform"]
                    for trace in cad_paths(
                        definitions[cad["source_version_id"]], cad["definition_id"]
                    ):
                        block.add_lwpolyline(
                            [
                                (a * px + b * py + tx, c * px + d * py + ty)
                                for px, py in trace
                            ]
                        )
                elif r and r > 0:
                    block.add_circle((0, 0), r)
                if not len(block):
                    block.add_point((0, 0))
            drawn.append(
                m.add_blockref(
                    symbols[key], (x, y), dxfattribs={**attrs, "rotation": rotation}
                )
            )
        else:
            for index, path in enumerate(paths):
                closed = geom["type"] == "polygon" or path[0] == path[-1]
                native = feature.get("entity_type", "")
                fit = (
                    circular(path, closed)
                    if ("CIRCLE" in native or "ARC" in native)
                    else None
                )
                if fit and closed:
                    out = m.add_circle(fit[0], fit[1], dxfattribs=attrs)
                elif fit:
                    out = m.add_arc(fit[0], fit[1], *fit[2], dxfattribs=attrs)
                elif len(path) == 2 and not prop(e, "width_m"):
                    out = m.add_line(path[0], path[1], dxfattribs=attrs)
                else:
                    out = m.add_lwpolyline(
                        path[:-1] if closed and path[0] == path[-1] else path,
                        close=closed,
                        dxfattribs=attrs,
                    )
                    if not closed and (width := prop(e, "width_m")):
                        out.dxf.const_width = width
                drawn.append(out)
        for index, out in enumerate(drawn):
            out.set_xdata(
                "GROUNDCHECK",
                [
                    (1000, e["entity_id"]),
                    (1000, e["layer_id"]),
                    (1000, e["kind"]),
                    (1000, str(handle or "")),
                    (1071, index),
                ],
            )
            mapping.append(
                {
                    "entity_id": e["entity_id"],
                    "output_handle": out.dxf.handle,
                    "source_handle": handle,
                    "source_version_id": cad["source_version_id"]
                    if cad
                    else origin.get("source_version_id"),
                    "ring_index": index,
                }
            )
    if native_only:
        # A revision caption must not become an additional survey object.
        doc.header.custom_vars.append(
            "GroundCheckRevision", snap["context"]["scene_revision_id"]
        )
    else:
        if "GC_INFO" not in doc.layers:
            doc.layers.new("GC_INFO")
        x0, y0, _, _ = extent(entities(snap))
        doc.modelspace().add_text(
            "GroundCheck " + snap["context"]["scene_revision_id"],
            dxfattribs={"layer": "GC_INFO", "height": 0.2, "insert": (x0, y0 - 1)},
        )
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode("utf-8"), mapping, omissions


def mesh_triangles(mesh, matrix, entity_origin):
    vertices = mesh["vertices"]
    indices = mesh["triangles"]
    if len(indices) > 500000 or len(vertices) > 500000:
        raise Problem(
            413, "EXPORT_RESOURCE_LIMIT", "Display mesh exceeds the triangle budget."
        )
    x0, y0, z0 = entity_origin
    points = []
    for x, y, z in vertices:
        p = (
            matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3] - x0,
            matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11] - z0,
            y0 - (matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7]),
        )
        if not all(map(math.isfinite, p)):
            raise Problem(422, "INVALID_MESH", "Nonfinite display vertex.")
        points.append(p)
    if any(
        len(tri) != 3
        or any(type(i) is not int or not 0 <= i < len(points) for i in tri)
        for tri in indices
    ):
        raise Problem(422, "INVALID_MESH", "Invalid triangle index.")
    return [points[i] for tri in indices for i in tri]


def building_triangles(paths, height, remaining_bytes):
    """Extrude in site metres, rotating Z-up to glTF Y-up without reflecting winding."""
    poly = Polygon(paths[0], paths[1:])
    if not poly.is_valid or poly.is_empty:
        raise Problem(422, "INVALID_GEOMETRY", "Review the building footprint before export.")
    poly = orient_polygons(remove_repeated_points(poly))
    rings = [poly.exterior, *poly.interiors]
    edges = sum(len(r.coords) - 1 for r in rings)
    cap_count = edges + 2 * len(poly.interiors) - 2
    triangles = 2 * (cap_count + edges) if height else cap_count
    if triangles * 3 * 12 > remaining_bytes:
        raise Problem(413, "EXPORT_RESOURCE_LIMIT", "Narrow the output layers.")

    x, y = paths[0][0]

    def local(point, z):
        return (point[0] - x, z, y - point[1])

    # Ordinary Delaunay followed by filtering can lose narrow concavities. A
    # constrained cap shares every boundary (including courtyards) with the walls.
    coords = []
    caps = orient_polygons(constrained_delaunay_triangles(poly))
    for triangle in caps.geoms:
        face = triangle.exterior.coords[:3]
        coords.extend(local(p, height or 0) for p in face)
        if height:
            coords.extend(local(p, 0) for p in reversed(face))
    if height:
        for ring in rings:
            for a, b in pairwise(ring.coords):
                low_a, low_b = local(a, 0), local(b, 0)
                high_a, high_b = local(a, height), local(b, height)
                coords.extend((low_a, low_b, high_b, low_a, high_b, high_a))
    return coords


def _zone_triangles(entity, x, y):
    data = entity["height_zones"]
    if data.get("state") != "assumed":
        raise Problem(422, "UNAPPROVED_HEIGHT_ZONES", "Only adopted height zones can be exported.")
    mesh = build_mesh(entity)
    if data.get("mesh", mesh) != mesh:
        raise Problem(409, "SNAPSHOT_MISMATCH", "Stored zone mesh differs from its reviewed geometry.")
    z = data["base_m"]
    coords, ranges = [], []
    for face in mesh["faces"]:
        points = face["vertices"]
        ranges.append({
            "kind": face["kind"],
            "zone_id": face["zone_id"],
            "boundary_id": face["boundary_id"],
            "start": len(coords),
            "count": len(points),
        })
        coords.extend((px - x, pz - z, y - py) for px, py, pz in points)
    return coords, {
        "height_zones": {k: v for k, v in data.items() if k != "mesh"},
        "face_ranges": ranges,
        "volume_m3": mesh["volume_m3"],
    }


def glb(snap, definitions=None):
    items = entities(snap)
    x0, y0, x1, y1 = extent(items)
    ox = (x0 + x1) / 2
    oy = (y0 + y1) / 2
    doc = {
        "asset": {"version": "2.0", "generator": "GroundCheck Studio"},
        "scene": 0,
        "scenes": [
            {
                "nodes": [],
                "extras": {
                    "origin_xy_m": [ox, oy],
                    "scene_revision_id": snap["context"]["scene_revision_id"],
                    "review_context_id": snap["context"]["review_context_id"],
                },
            }
        ],
        "nodes": [],
        "meshes": [],
        "accessors": [],
        "bufferViews": [],
    }
    blob = bytearray()
    cache = {}
    for e in items:
        g = e["geometry"]
        kind = g["type"]
        paths = chains(e)
        x, y = paths[0][0]
        vertical = e["vertical"]
        z = vertical.get("z_min_m") if vertical.get("status") == "known" else None
        height = prop(e, "height_m")
        radius = prop(e, "canopy_radius_m")
        width = prop(e, "width_m")
        # Mesh vertices are local, preserving precision at large CAD coordinates.
        cad = e.get("cad_instance")
        has_symbol = (
            cad and planar(cad) and cad["source_version_id"] in (definitions or {})
        )
        key = (
            (
                e["kind"],
                radius,
                height,
                cad["source_version_id"],
                cad["definition_id"],
                tuple(cad["display_transform"]),
            )
            if has_symbol
            else (e["kind"], radius, height)
            if kind == "point"
            else e["entity_id"]
        )
        asset = e.get("derived_mesh_asset_id")
        building = None
        zone_extras = {}
        if e.get("height_zones"):
            if asset or kind != "polygon" or e["kind"] != "building":
                raise Problem(422, "INVALID_HEIGHT_ZONES", "Only planar building outlines support height zones.")
            # There is no valid single physical height for a stepped building.
            z, height = e["height_zones"]["base_m"], None
            key = e["entity_id"]
        elif not asset and e["kind"] == "building" and kind == "polygon":
            building = resolve_building(e)
            z, height = building["base_m"], building["height_m"]
        if asset or building:
            key = e["entity_id"]
        if key not in cache:
            if asset:
                mesh = (definitions or {}).get(("mesh", asset))
                if not mesh:
                    raise Problem(
                        422, "MISSING_MESH", "Pinned display mesh unavailable."
                    )
                coords = mesh_triangles(
                    mesh,
                    e["canonical_geometry_asset"]["native_to_local_matrix_row_major"],
                    (x, y, z or 0),
                )
                mode = 4
            elif e.get("height_zones"):
                coords, zone_extras = _zone_triangles(e, x, y)
                mode = 4
            elif building:
                coords = building_triangles(paths, height, 64 * 1024 * 1024 - len(blob))
                mode = 4
            elif kind == "point":
                coords = [(0, 0, 0)]
                mode = 0
                if has_symbol:
                    a, b, tx, c, d, ty = cad["display_transform"]
                    coords = [
                        (a * px + b * py + tx, 0, -(c * px + d * py + ty))
                        for line in cad_paths(
                            definitions[cad["source_version_id"]], cad["definition_id"]
                        )
                        for pair in pairwise(line)
                        for px, py in pair
                    ]
                    if height:
                        coords.extend([(0, 0, 0), (0, height, 0)])
                    mode = 1
                elif radius and radius > 0:
                    coords = [
                        (
                            radius * math.cos(i * math.tau / 32),
                            height or 0,
                            -radius * math.sin(i * math.tau / 32),
                        )
                        for i in range(32)
                    ]
                    mode = 2
                elif height and height > 0:
                    coords = [(0, 0, 0), (0, height, 0)]
                    mode = 1
            else:
                poly = (
                    Polygon(paths[0], paths[1:])
                    if kind == "polygon"
                    else LineString(paths[0]).buffer(width / 2, cap_style=2)
                    if width and width > 0
                    else None
                )
                if poly is not None and poly.is_valid:
                    coords = [
                        (px - x, 0, y - py)
                        for triangle in triangulate(poly)
                        if poly.covers(triangle)
                        for px, py in list(triangle.exterior.coords)[:3]
                    ]
                    mode = 4
                else:
                    coords = [(px - x, 0, y - py) for px, py in paths[0]]
                    mode = 3
            if not coords:
                coords = [(0, 0, 0)]
                mode = 0
            offset = len(blob)
            if offset + len(coords) * 12 > 64 * 1024 * 1024:
                raise Problem(413, "EXPORT_RESOURCE_LIMIT", "Narrow the output layers.")
            blob.extend(b"".join(struct.pack("<3f", *p) for p in coords))
            vi = len(doc["bufferViews"])
            doc["bufferViews"].append(
                {
                    "buffer": 0,
                    "byteOffset": offset,
                    "byteLength": len(coords) * 12,
                    "target": 34962,
                }
            )
            doc["accessors"].append(
                {
                    "bufferView": vi,
                    "componentType": 5126,
                    "type": "VEC3",
                    "count": len(coords),
                    "min": list(map(min, zip(*coords))),
                    "max": list(map(max, zip(*coords))),
                }
            )
            cache[key] = len(doc["meshes"])
            doc["meshes"].append(
                {"primitives": [{"attributes": {"POSITION": vi}, "mode": mode}]}
            )
        doc["scenes"][0]["nodes"].append(len(doc["nodes"]))
        doc["nodes"].append(
            {
                "mesh": cache[key],
                "name": e["label"],
                "translation": [x - ox, z or 0, oy - y],
                "extras": {
                    "entity_id": e["entity_id"],
                    "kind": e["kind"],
                    "evidence_ids": e["evidence_ids"],
                    "vertical": vertical,
                    "height_m": height,
                    "display_asset_id": asset,
                    "render_plane_assumed": (
                        building["base_state"] != "known" if building else bool(zone_extras) or z is None
                    ),
                    **zone_extras,
                    **({"building_height": building} if building else {}),
                    "cad_instance": e.get("cad_instance"),
                },
            }
        )
        if not asset and kind == "point" and (rotation := prop(e, "rotation_deg")):
            radians = math.radians(rotation) / 2
            doc["nodes"][-1]["rotation"] = [0, math.sin(radians), 0, math.cos(radians)]
    if blob:
        doc["buffers"] = [{"byteLength": len(blob)}]
    else:
        for k in ("nodes", "meshes", "accessors", "bufferViews"):
            doc.pop(k)
        doc["scenes"][0].pop("nodes")
    js = json.dumps(
        doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()
    js += b" " * (-len(js) % 4)
    chunks = struct.pack("<I4s", len(js), b"JSON") + js
    if blob:
        chunks += struct.pack("<I4s", len(blob), b"BIN\x00") + blob
    return struct.pack("<4sII", b"glTF", 2, len(chunks) + 12) + chunks
