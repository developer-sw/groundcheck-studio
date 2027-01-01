"""Read reviewed drawing candidates in modelspace units; keep file handles as source anchors."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from ezdxf import units
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import Matrix44, Vec3
from ezdxf.xclip import XClip

from . import CURRENT_VERSIONS, DXF_FITTED, INSTANCE_READERS, Unsupported
from .dxf_fit import display_vertices

MAX_ENTITIES = 20_000
MAX_POINTS = 200_000
MAX_CURVE_SEGMENTS = 1024
MAX_NESTING = 16
METRIC_TOLERANCE = 0.005


def drawing_units(code):
    common = {
        1: ("in", 0.0254),
        2: ("ft", 0.3048),
        4: ("mm", 0.001),
        5: ("cm", 0.01),
        6: ("m", 1.0),
        7: ("km", 1000.0),
        10: ("yd", 0.9144),
    }
    if code in common:
        return common[code]
    if code == 0:
        return "unknown", None
    try:
        return units.unit_name(code), units.conversion_factor(code, units.M)
    except (IndexError, TypeError, ValueError):
        return f"INSUNITS_{code}", None


def circular_arc(center, radius, start, sweep, place, tolerance):
    # Bound chord error in transformed coordinates, even under non-uniform nested scaling.
    origin = place(center)
    scale_bound = math.hypot(
        (place(center + Vec3(1, 0, 0)) - origin).magnitude,
        (place(center + Vec3(0, 1, 0)) - origin).magnitude,
    )
    bound = radius * scale_bound
    if not math.isfinite(bound) or bound <= 0 or not sweep:
        raise Unsupported("invalid circular arc")
    # r(1-cos(step/2)) ≤ tolerance, using asin to avoid precision loss for large radii.
    step = 4 * math.asin(math.sqrt(min(0.5, tolerance / (2 * bound))))
    if not step or abs(sweep) > step * MAX_CURVE_SEGMENTS:
        raise Unsupported("curve tessellation exceeds precision budget")
    segments = max(2, math.ceil(abs(sweep) / step))
    return [
        place(center + Vec3(radius * math.cos(a), radius * math.sin(a), 0))
        for i in range(segments + 1)
        for a in [start + sweep * i / segments]
    ]


def poly_points(entity, place, tolerance, warnings, records=None):
    """LWPOLYLINE / 2D POLYLINE vertices and signed bulges are in the entity's OCS."""
    if entity.dxftype() == "LWPOLYLINE":
        vertices = entity.get_points("xyb")
        z = entity.dxf.elevation
    else:
        vertices = [
            (v.dxf.location.x, v.dxf.location.y, v.dxf.bulge)
            for v in (entity.vertices if records is None else records)
        ]
        z = entity.dxf.elevation.z
    if not vertices:
        raise Unsupported("polyline has no vertices")
    if entity.has_width:
        warnings.append("polyline width omitted; centerline shown")
    if len(vertices) > MAX_POINTS:
        raise Unsupported("polyline vertex limit")
    pts = []
    for i, (x, y, bulge) in enumerate(vertices):
        point = Vec3(x, y, z)
        pts.append(place(point))
        if not bulge or not entity.is_closed and i == len(vertices) - 1:
            continue
        x1, y1, _ = vertices[(i + 1) % len(vertices)]
        dx, dy = x1 - x, y1 - y
        offset = (1.0 - bulge * bulge) / (4.0 * bulge)
        center = Vec3((x + x1) / 2 - dy * offset, (y + y1) / 2 + dx * offset, z)
        radius = (point - center).magnitude
        start = math.atan2(y - center.y, x - center.x)
        pts.extend(
            circular_arc(center, radius, start, 4 * math.atan(bulge), place, tolerance)[1:-1]
        )
        if len(pts) > MAX_POINTS:
            raise Unsupported("polyline vertex limit")
        if "curve approximated" not in warnings:
            warnings.append("curve approximated")
    return pts


def sample_entity(entity, transform, tolerance, warnings, attributes, version):
    kind = entity.dxftype()
    world = transform.transform

    def ocs(point):
        return world(entity.ocs().to_wcs(point))

    if kind == "POINT":
        return [world(entity.dxf.location)], "point", None
    if kind == "LINE":
        return [world(entity.dxf.start), world(entity.dxf.end)], "polyline", None
    if kind in ("TEXT", "ATTRIB", "MTEXT", "ATTDEF"):
        if kind == "MTEXT":
            points = [world(entity.dxf.insert)]
        elif version == 1:
            # A queued/retried v1 job must reproduce its original insertion-point semantics.
            points = [ocs(entity.dxf.insert)]
        else:
            alignment, start, end = entity.get_placement()
            attributes["text_alignment"] = alignment.name
            if alignment != TextEntityAlignment.LEFT and not entity.dxf.hasattr("align_point"):
                warnings.append("missing alignment point; insertion point fallback")
            points = [ocs(start)]
            if end is not None:
                points.append(ocs(end))
                if points[0].isclose(points[1]):
                    warnings.append("degenerate text alignment baseline")
        return points, "text", entity.plain_text()
    if kind in ("CIRCLE", "ARC"):
        start = 0 if kind == "CIRCLE" else math.radians(entity.dxf.start_angle)
        sweep = (
            math.tau
            if kind == "CIRCLE"
            else math.radians((entity.dxf.end_angle - entity.dxf.start_angle) % 360)
        )
        warnings.append("curve approximated")
        points = circular_arc(entity.dxf.center, entity.dxf.radius, start, sweep, ocs, tolerance)
        return (
            points[:-1] if kind == "CIRCLE" else points,
            "polygon" if kind == "CIRCLE" else "polyline",
            None,
        )
    if kind in ("LWPOLYLINE", "POLYLINE"):
        records = None
        if kind == "POLYLINE" and version >= DXF_FITTED:
            records = display_vertices(entity, attributes, MAX_POINTS)
        if kind == "LWPOLYLINE" or entity.is_2d_polyline:
            points = poly_points(entity, ocs, tolerance, warnings, records)
        elif entity.is_3d_polyline:
            points = list(
                transform.transform_vertices(
                    entity.points_in_wcs()
                    if records is None
                    else (v.dxf.location for v in records)
                )
            )
        else:
            raise Unsupported("polyface and polygon meshes require a mesh importer")
        return points, "polygon" if entity.is_closed else "polyline", None
    raise Unsupported("unsupported entity type")


class DrawingReader:
    def __init__(self, unit, factor, version):
        self.result = {
            "unit": unit,
            "metres_per_unit": factor,
            "axis": "y_up",
            "items": [],
            "unsupported_count": 0,
            "warnings": [],
        }
        self.tolerance = METRIC_TOLERANCE / factor if factor else 0.01
        self.version = version
        self.visits = 0
        self.points = 0

    def emit(self, entity, key, stack, layer, transform, reason=None):
        kind = entity.dxftype()
        attributes = {
            "entity_type": kind,
            "handle": entity.dxf.handle,
            "source_layer": entity.dxf.layer,
            "insert_path": stack,
            "layer": layer,
            "source_unit": self.result["unit"],
        }
        if stack:
            attributes["block_names"] = [entity.doc.entitydb[h].dxf.name for h in stack]
            attributes["block_to_model_row_major"] = list(transform)
        if kind == "INSERT":
            attributes["block_name"] = entity.dxf.name
        item = {
            "key": key,
            "label": kind + " · " + layer,
            "layer": layer,
            "locator_type": "dxf_entity",
            "locator": key,
            "page": None,
            "quote": None,
            "geometry": None,
            "attributes": attributes,
        }
        notes = []
        try:
            if reason:
                raise Unsupported(reason)
            points, shape, quote = sample_entity(
                entity, transform, self.tolerance, notes, attributes, self.version
            )
            if not all(math.isfinite(n) for point in points for n in point):
                raise Unsupported("non-finite coordinates")
            self.points += max(
                len(points), len(attributes.get("polyline_fit", {}).get("records", ()))
            )
            if self.points > MAX_POINTS:
                raise ValueError("DXF_RESOURCE_LIMIT")
            xy = [[p.x, p.y] for p in points]
            z = [p.z for p in points]
            if not z:
                raise Unsupported("empty geometry")
            attributes["source_z_range"] = [min(z), max(z)]
            if any(z):
                notes.append("projected into plan XY; source Z retained as metadata")
            if shape == "text":
                item["quote"] = quote or None
                item["label"] = (quote or kind)[:120]
                attributes["source_anchor"] = xy[0]
                if len(points) == 2:
                    attributes["source_baseline"] = xy
                    midpoint = points[0].lerp(points[1], factor=0.5)
                    attributes["source_anchor"] = [midpoint.x, midpoint.y]
                if not quote:
                    notes.append("empty text")
            elif shape == "point":
                item["geometry"] = {"type": "point", "coordinates": xy[0]}
            elif shape == "polygon":
                if len(set(map(tuple, xy))) < 3:
                    raise Unsupported("degenerate plan boundary")
                if xy[0] != xy[-1]:
                    xy.append(xy[0])
                item["geometry"] = {"type": "polygon", "rings": [xy]}
            else:
                if len(set(map(tuple, xy))) < 2:
                    raise Unsupported("degenerate plan line")
                item["geometry"] = {"type": "polyline", "coordinates": xy}
        except Unsupported as exc:
            self.result["unsupported_count"] += 1
            attributes["unsupported"] = True
            notes.append(str(exc))
        if "curve approximated" in notes:
            attributes["curve_tolerance_source_units"] = self.tolerance
        attributes["warnings"] = notes
        self.result["warnings"].extend(f"{key} ({kind}): {note}" for note in notes)
        self.result["items"].append(item)

    def visit(self, entity, transform, stack=(), names=(), parent_layer="0", excluded=None):
        self.visits += 1
        if self.visits > MAX_ENTITIES:
            raise ValueError("DXF_RESOURCE_LIMIT")
        handle = entity.dxf.handle
        if not handle:
            raise ValueError("DXF_MISSING_HANDLE")
        key = "/".join((*stack, handle))
        layer = parent_layer if entity.dxf.layer == "0" else entity.dxf.layer
        if entity.dxftype() != "INSERT" or excluded:
            self.emit(entity, key, stack, layer, transform, excluded)
            return
        block = entity.block()
        name = entity.dxf.name.casefold()
        if block is None or block.block.is_xref or block.block.is_xref_overlay:
            reason = "missing or external block definition"
        elif name in names or len(stack) >= MAX_NESTING:
            reason = "cyclic or excessively nested block"
        elif entity.mcount > 1 or XClip(entity).has_clipping_path:
            reason = "array or clipped block reference"
        else:
            reason = None
        if reason or not len(block) and not entity.attribs:
            self.emit(entity, key, stack, layer, transform, reason or "empty block reference")
            return
        child_transform = entity.matrix44() @ transform
        path = (*stack, handle)
        for child in block:
            self.visit(child, child_transform, path, (*names, name), layer)
        for attrib in entity.attribs:
            self.visit(attrib, transform, path, names, layer)


def parse(data: bytes, *, version: int = CURRENT_VERSIONS["dxf"]):
    # ezdxf.readfile auto-detects legacy code pages, Unicode text and binary DXF.
    if version not in (1, 2, DXF_FITTED, *INSTANCE_READERS):
        raise ValueError("ADAPTER_VERSION_UNAVAILABLE")
    try:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "drawing.dxf"
            path.write_bytes(data)
            doc = ezdxf.readfile(path, errors="strict")
    except (OSError, UnicodeError, ezdxf.DXFError, ValueError, EOFError, IndexError):
        raise ValueError("DXF_CORRUPT") from None
    if version in INSTANCE_READERS:
        from .dxf_instances import read_instances

        return read_instances(doc, version)
    reader = DrawingReader(*drawing_units(int(doc.header.get("$INSUNITS", 0))), version=version)
    if reader.result["metres_per_unit"] is None:
        reader.result["warnings"].append("unverified drawing units; calibration required")
    reader.result["layers"] = [layer.dxf.name for layer in doc.layers]
    for layout in doc.layouts:
        excluded = (
            "paper-space annotation; not model geometry" if layout.is_any_paperspace else None
        )
        for entity in layout:
            reader.visit(entity, Matrix44(), excluded=excluded)
    if not reader.result["items"]:
        reader.result["warnings"].append("drawing has no visible model geometry or text")
    return reader.result
