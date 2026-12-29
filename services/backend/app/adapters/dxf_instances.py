"""DXF v3: a source-space definition DAG and independent reviewable placements."""

import json
import math
from collections import Counter
from copy import deepcopy
from itertools import pairwise

from ezdxf import DXFError
from ezdxf.entities.boundary_paths import LineEdge, PolylinePath
from ezdxf.math import Matrix44, Vec3
from ezdxf.xclip import XClip
from shapely.geometry import LineString, Polygon
from shapely.validation import explain_validity

from . import DXF_INSTANCES
from .dxf import (
    MAX_ENTITIES,
    MAX_NESTING,
    MAX_POINTS,
    Unsupported,
    drawing_units,
    sample_entity,
)
from .dxf_area_review import compare_boundaries
from .dxf_hatch import hatch_surfaces, limited_curve

MAX_DEFINITIONS = 1024
MAX_DEFINITION_ENTITIES = 30_000
MAX_INSTANCES = 20_000
MAX_DISPLAY_VERTICES = 200_000
MAX_DEFINITION_BYTES = 24 * 1024 * 1024
ANALYSIS_TOLERANCE_M = 0.001
DISPLAY_TOLERANCE_M = 0.02
TEXT = {"TEXT", "MTEXT", "ATTDEF", "ATTRIB"}
ANNOTATION = TEXT | {
    "DIMENSION",
    "LEADER",
    "MLEADER",
    "MULTILEADER",
    "ACAD_TABLE",
    "TABLE",
    "VIEWPORT",
}


def _metric_or_preview_tolerances(doc, factor):
    if factor:
        return ANALYSIS_TOLERANCE_M / factor, DISPLAY_TOLERANCE_M / factor
    # Unknown-unit drawings provide source-space previews only. Bound their sampling
    # density relative to the saved view; do not invent a metres-per-unit conversion.
    low, high = (
        Vec3(doc.header.get("$EXTMIN", (0, 0, 0))),
        Vec3(doc.header.get("$EXTMAX", (0, 0, 0))),
    )
    span = max(high.x - low.x, high.y - low.y)
    source = (
        max(0.01, span / 1_000_000) if math.isfinite(span) and 0 < span < 1e15 else 0.01
    )
    return source, source * 10


def _vertices(entity, tolerance, attributes, warnings, version=DXF_INSTANCES):
    if entity.dxftype() in {"SPLINE", "ELLIPSE"}:
        points = limited_curve(entity.flattening(tolerance))
        shape = (
            "polygon"
            if len(points) > 2 and points[0].isclose(points[-1])
            else "polyline"
        )
        warnings.append("curve approximated")
        return points, shape, None
    return sample_entity(entity, Matrix44(), tolerance, warnings, attributes, version)


def _geometry(shape, points):
    xy = [[p.x, p.y] for p in points]
    if shape == "point":
        return {"type": "point", "coordinates": xy[0]}
    if shape == "polygon":
        if len(xy) < 3:
            raise Unsupported("degenerate plan boundary")
        if xy[-1] != xy[0]:
            xy.append(xy[0].copy())
        return {"type": "polygon", "rings": [xy]}
    if len(xy) < 2:
        raise Unsupported("degenerate plan line")
    return {"type": "polyline", "coordinates": xy}


def _invalid(geometry):
    if geometry["type"] == "polygon":
        shape = Polygon(geometry["rings"][0], geometry["rings"][1:])
        if not shape.is_valid or shape.is_empty or not shape.area:
            return (
                explain_validity(shape) if not shape.is_valid else "zero-area boundary"
            )
    if geometry["type"] == "polyline":
        shape = LineString(geometry["coordinates"])
        if not shape.length or not shape.is_simple:
            return "non-simple or zero-length line"
    return None


def _finite(points):
    if not all(math.isfinite(value) for point in points for value in point):
        raise Unsupported("non-finite coordinates")


def _hatch_lines(entity):
    """Exact straight OCS edges only, including those of a rejected surface.

    Reviewers may inspect a line without accepting the surface. Never synthesize
    a closing edge on an open path, join gaps, or use a tessellated arc here.
    """
    z = entity.dxf.elevation.z
    ocs = entity.ocs()

    def edge(a, b):
        points = [list(ocs.to_wcs(Vec3(p[0], p[1], z))) for p in (a, b)]
        _finite(points)
        return points

    for boundary in entity.paths:
        if isinstance(boundary, PolylinePath):
            vertices = boundary.vertices
            for a, b in pairwise(vertices):
                if not a[2]:
                    yield edge(a, b)
            if boundary.is_closed and vertices and not vertices[-1][2]:
                yield edge(vertices[-1], vertices[0])
        else:
            for segment in boundary.edges:
                if isinstance(segment, LineEdge):
                    yield edge(segment.start, segment.end)


def _placements(entity, remaining):
    """Array offsets are in OCS, rotated but not scaled by the block scale."""
    dxf = entity.dxf
    rows, cols = dxf.row_count, dxf.column_count
    if min(rows, cols) < 1 or rows * cols > remaining:
        raise ValueError("DXF_RESOURCE_LIMIT")
    base_matrix = entity.matrix44()
    origin = entity.ocs().to_wcs(dxf.insert)
    for row in range(rows):
        for col in range(cols):
            offset = Vec3(col * dxf.column_spacing, row * dxf.row_spacing, 0)
            shift = entity.ocs().to_wcs(offset.rotate_deg(dxf.rotation))
            matrix = base_matrix @ Matrix44.translate(*shift)
            point = origin + shift
            _finite([matrix, point])
            cell = [row, col] if rows * cols > 1 else None
            yield cell, list(matrix), list(point)


class InstanceReader:
    def __init__(self, doc, version=DXF_INSTANCES):
        self.version = version
        self.doc = doc
        self.unit, self.factor = drawing_units(int(doc.header.get("$INSUNITS", 0)))
        self.tolerance, self.display_tolerance = _metric_or_preview_tolerances(
            doc, self.factor
        )
        self.items = []
        self.definitions = {}
        # Transient eligibility for line evidence. The immutable v3 display
        # assets also contain hatch paths and tessellations of curves.
        self.straight_paths = {}
        self.hatch_lines = {}
        self.hatch_edges = 0
        self.warnings = []
        self.count = Counter()
        self.attribute_count = 0
        self.active = set()
        self.depth = {}
        self.structural_errors = {}

    def add(self, key, amount, limit):
        self.count[key] += amount
        if self.count[key] > limit:
            raise ValueError("DXF_RESOURCE_LIMIT")

    def read(self):
        if self.factor is None:
            self.warnings.append("unverified drawing units; calibration required")
        for layout in self.doc.layouts:
            for entity in layout:
                self.add("layout_entities", 1, MAX_ENTITIES)
                self.visit(layout, entity)
        if not self.items:
            self.warnings.append("drawing has no visible model geometry or text")
        compare_boundaries(self.items, self.warnings)
        return {
            "unit": self.unit,
            "metres_per_unit": self.factor,
            "axis": "y_up",
            "layers": [layer.dxf.name for layer in self.doc.layers],
            "items": self.items,
            "warnings": self.warnings,
            "unsupported_count": self.count["unsupported"],
            "cad_definitions": self.definitions,
            "cad_straight_paths": self.straight_paths,
            "cad_hatch_lines": self.hatch_lines,
            "cad_stats": dict(self.count),
        }

    def placement(self, entity, cell, matrix, point):
        block = entity.block()
        handle = entity.dxf.handle
        ref = {
            "handle": handle,
            "layer": entity.dxf.layer,
            "cad_role": "instance",
            "block_name": entity.dxf.name,
            "definition_id": block.block_record_handle if block is not None else None,
            "transform": matrix,
            "insert_point": point,
            "insert_path": [handle],
            "rotation_deg": entity.dxf.rotation,
            "scale": [entity.dxf.xscale, entity.dxf.yscale, entity.dxf.zscale],
        }
        if cell is not None:
            ref["array_index"] = cell
        if entity.attribs:
            self.attribute_count += len(entity.attribs)
            if self.attribute_count > MAX_DEFINITION_ENTITIES:
                raise ValueError("DXF_RESOURCE_LIMIT")
            ref["attached_attributes"] = [
                {"handle": att.dxf.handle, "tag": att.dxf.tag, "value": att.dxf.text}
                for att in entity.attribs
            ]
        if block is not None and (block.block.is_xref or block.block.is_xref_overlay):
            ref.update(
                cad_role="xref",
                xref_path=block.block.dxf.get("xref_path", ""),
                xref_mode="overlay" if block.block.is_xref_overlay else "attach",
            )
        return ref

    def resolve(self, entity, ref):
        if XClip(entity).has_clipping_path:
            raise Unsupported("clipped block reference requires review")
        if ref["cad_role"] == "xref":
            return  # Only the reviewed project bundle can resolve this path.
        block = entity.block()
        if block is None:
            raise Unsupported("missing block definition")
        key = ref["definition_id"]
        if key in self.active:
            self.structural_errors.update(
                (parent, "cyclic block definition") for parent in self.active
            )
            raise Unsupported("cyclic block definition")
        if len(self.active) >= MAX_NESTING:
            self.structural_errors.update(
                (parent, "excessively nested block") for parent in self.active
            )
            raise Unsupported("excessively nested block")
        if key not in self.definitions:
            self.build_definition(block)
        if key in self.structural_errors:
            raise Unsupported(self.structural_errors[key])
        if len(self.active) + self.depth[key] > MAX_NESTING:
            raise Unsupported("excessively nested block")

    def build_definition(self, block):
        key = block.block_record_handle
        self.add("definitions", 1, MAX_DEFINITIONS)
        self.active.add(key)
        asset = {
            "name": block.name,
            "base_point": list(block.block.dxf.base_point),
            "paths": [],
            "placements": [],
            "annotations": [],
            "warnings": [],
        }
        depth = 1
        errors = Counter()
        for child in block:
            self.add("definition_entities", 1, MAX_DEFINITION_ENTITIES)
            kind = child.dxftype()
            h, layer = child.dxf.handle, child.dxf.layer
            try:
                if kind == "INSERT":
                    for cell, matrix, point in _placements(
                        child, MAX_INSTANCES - self.count["instances"]
                    ):
                        self.add("instances", 1, MAX_INSTANCES)
                        ref = self.placement(child, cell, matrix, point)
                        self.resolve(child, ref)
                        if ref["cad_role"] != "xref":
                            depth = max(depth, 1 + self.depth[ref["definition_id"]])
                        asset["placements"].append(ref)
                elif kind == "HATCH":
                    # Supplemental evidence stays outside the immutable v3
                    # definition set, whose surface checks still run below.
                    for ends in _hatch_lines(child):
                        self.hatch_edges += 1
                        if self.hatch_edges > MAX_DISPLAY_VERTICES:
                            raise ValueError("DXF_RESOURCE_LIMIT")
                        self.hatch_lines.setdefault(key, []).append(
                            {"handle": h, "layer": layer, "points": ends}
                        )
                    plane = {}
                    faces = hatch_surfaces(
                        child,
                        self.display_tolerance,
                        plane,
                        MAX_DISPLAY_VERTICES - self.count["display_vertices"],
                        lambda n: self.add("display_vertices", n, MAX_DISPLAY_VERTICES),
                    )
                    nx, ny, nz = plane["source_extrusion"]
                    if abs(nz) < 1e-12:
                        raise Unsupported("vertical hatch has no plan boundary")
                    for face in faces:
                        for ring in face["rings"]:
                            asset["paths"].append(
                                {
                                    "handle": h,
                                    "layer": layer,
                                    "points": [
                                        [
                                            x,
                                            y,
                                            (
                                                plane["source_elevation"]
                                                - nx * x
                                                - ny * y
                                            )
                                            / nz,
                                        ]
                                        for x, y in ring
                                    ],
                                }
                            )
                else:
                    notes, attrs = [], {}
                    points, shape, quote = _vertices(
                        child, self.display_tolerance, attrs, notes, self.version
                    )
                    _finite(points)
                    if not points:
                        raise Unsupported("empty geometry")
                    fit = attrs.get("polyline_fit")
                    self.add(
                        "display_vertices",
                        max(len(points), len(fit["records"]) if fit else 0),
                        MAX_DISPLAY_VERTICES,
                    )
                    if shape == "text":
                        anchor = (
                            points[0].lerp(points[1], 0.5)
                            if len(points) == 2
                            else points[0]
                        )
                        asset["annotations"].append(
                            {
                                "handle": h,
                                "layer": layer,
                                "text": quote or "",
                                "anchor": list(anchor),
                            }
                        )
                    else:
                        path = [list(p) for p in points]
                        if shape == "polygon" and path[-1] != path[0]:
                            path.append(path[0])
                        asset["paths"].append(
                            {
                                "handle": h,
                                "layer": layer,
                                "points": path,
                                **({"fit": fit} if fit else {}),
                            }
                        )
                        if (
                            kind in {"LINE", "POLYLINE", "LWPOLYLINE"}
                            and not notes
                            and not fit
                        ):
                            self.straight_paths[h] = kind
            except (Unsupported, DXFError, ArithmeticError, IndexError) as exc:
                errors[
                    (
                        kind,
                        str(exc) if isinstance(exc, Unsupported) else "invalid entity",
                    )
                ] += 1
        for (kind, why), count in errors.items():
            asset["warnings"].append(f"{kind}: {why} ({count})")
            self.count["unsupported"] += count
        self.warnings.extend(f"definition {key}: {s}" for s in asset["warnings"])
        size = len(
            json.dumps(
                asset, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf8")
        )
        self.add("definition_bytes", size, MAX_DEFINITION_BYTES)
        self.active.remove(key)
        self.definitions[key] = asset
        self.depth[key] = depth

    def visit(self, layout, entity):
        h, kind, layer = entity.dxf.handle, entity.dxftype(), entity.dxf.layer
        if not h:
            raise ValueError("DXF_MISSING_HANDLE")
        paper = layout.is_any_paperspace
        attributes = {
            "entity_type": kind,
            "handle": h,
            "source_layer": layer,
            "layer": layer,
            "source_unit": self.unit,
            "layout": layout.name,
            "space": "paper" if paper else "model",
            "cad_role": "annotation" if kind in ANNOTATION else "geometry",
            "insert_path": [],
            "warnings": [],
            "review_state": "needs_review",
        }
        item = {
            "key": h,
            "label": f"{kind} · {layer}",
            "layer": layer,
            "locator_type": "dxf_entity",
            "locator": h,
            "page": None,
            "quote": None,
            "geometry": None,
            "attributes": attributes,
        }
        try:
            if kind == "INSERT":
                for cell, matrix, point in _placements(
                    entity, MAX_INSTANCES - self.count["instances"]
                ):
                    self.add("instances", 1, MAX_INSTANCES)
                    part = deepcopy(item)
                    a = part["attributes"]
                    ref = self.placement(entity, cell, matrix, point)
                    a.update(ref, source_anchor=point[:2])
                    if self.version != 3:
                        a["reader_version"] = self.version
                    if cell is not None:
                        part["locator"] = part["key"] = f"{h}@{cell[0]},{cell[1]}"
                    try:
                        self.resolve(entity, ref)
                        if not paper and ref["cad_role"] == "instance":
                            part["geometry"] = {
                                "type": "point",
                                "coordinates": point[:2],
                            }
                    except Unsupported as exc:
                        a["unsupported"] = True
                        a["warnings"].append(str(exc))
                    self.emit(part)
                return
            if kind == "HATCH":
                surfaces = hatch_surfaces(
                    entity,
                    self.tolerance,
                    attributes,
                    MAX_POINTS - self.count["analysis_vertices"],
                    lambda n: self.add("analysis_vertices", n, MAX_POINTS),
                )
                attributes["curve_tolerance_source_units"] = self.tolerance
                for i, geom in enumerate(surfaces):
                    part = deepcopy(item)
                    if len(surfaces) > 1:
                        part["locator"] = part["key"] = f"{h}:surface:{i + 1}"
                    if not paper:
                        part["geometry"] = geom
                    self.emit(part)
                return
            if kind == "LEADER":
                points = [Vec3(p) for p in entity.vertices]
                _finite(points)
                self.add("analysis_vertices", len(points), MAX_POINTS)
                if not points:
                    raise Unsupported("empty leader")
                attributes["source_anchor"] = [points[0].x, points[0].y]
                attributes["leader_vertices"] = [list(p) for p in points]
                attributes["annotation_handle"] = entity.dxf.get("annotation_handle")
                self.emit(item)
                return
            if kind == "DIMENSION":
                p = entity.dxf.defpoint
                _finite([p])
                attributes["source_anchor"] = [p.x, p.y]
                attributes["dimension_type"] = entity.dimtype
                attributes["dimension_text_override"] = entity.dxf.text
                if entity.dxf.text not in ("", " ", "<>"):
                    item["quote"] = entity.dxf.text
                try:
                    measure = entity.get_measurement()
                except (ValueError, TypeError, ArithmeticError):
                    raise Unsupported("dimension measurement unavailable") from None
                values = list(measure) if isinstance(measure, Vec3) else [measure]
                _finite([values])
                attributes["dimension_measurement"] = (
                    values if isinstance(measure, Vec3) else measure
                )
                attributes["dimension_unit"] = (
                    "degree" if entity.dimtype in (2, 5) else self.unit
                )
                self.emit(item)
                return
            notes = attributes["warnings"]
            points, shape, quote = _vertices(
                entity, self.tolerance, attributes, notes, self.version
            )
            _finite(points)
            if not points:
                raise Unsupported("empty geometry")
            self.add(
                "analysis_vertices",
                max(
                    len(points),
                    len(attributes.get("polyline_fit", {}).get("records", ())),
                ),
                MAX_POINTS,
            )
            attributes["source_z_range"] = [
                min(p.z for p in points),
                max(p.z for p in points),
            ]
            if "curve approximated" in notes:
                attributes["curve_tolerance_source_units"] = self.tolerance
            if shape == "text":
                item["quote"] = quote or None
                item["label"] = quote[:120] if quote else kind
                anchor = points[0]
                if len(points) == 2:
                    attributes["source_baseline"] = [[p.x, p.y] for p in points]
                    anchor = points[0].lerp(points[1], 0.5)
                attributes["source_anchor"] = [anchor.x, anchor.y]
            elif not paper:
                geom = _geometry(shape, points)
                reason = _invalid(geom)
                if reason:
                    attributes["unaccepted_source_geometry"] = geom
                    raise Unsupported(reason)
                item["geometry"] = geom
        except (Unsupported, DXFError, ArithmeticError, IndexError) as exc:
            attributes["unsupported"] = True
            attributes["warnings"].append(
                str(exc) if isinstance(exc, Unsupported) else "invalid entity"
            )
        self.emit(item)

    def emit(self, item):
        if len(self.items) >= MAX_ENTITIES:
            raise ValueError("DXF_RESOURCE_LIMIT")
        attrs = item["attributes"]
        if attrs.get("unsupported"):
            self.count["unsupported"] += 1
        self.warnings.extend(
            f"{item['key']} ({attrs['entity_type']}): {w}" for w in attrs["warnings"]
        )
        self.items.append(item)


def read_instances(doc, version=DXF_INSTANCES):
    return InstanceReader(doc, version).read()


def facade_index(source, version=DXF_INSTANCES):
    """Recover source flags not present in immutable v3 display paths.

    A closed display path alone may originate from a hatch or a tessellated
    curve. Only closed, zero-width polylines containing straight edges qualify.
    This runs in the isolated reader, including for historical drawing versions.
    """
    import ezdxf

    doc = ezdxf.readfile(source, errors="strict")
    result = {}
    for block in doc.blocks:
        if block.is_any_layout:
            continue
        handles = [
            item.dxf.handle
            for item in block
            if (
                item.dxftype() == "LWPOLYLINE"
                or (item.dxftype() == "POLYLINE" and item.is_2d_polyline)
            )
            and item.is_closed
            and not item.has_arc
            and not item.has_width
            and not (
                version != 3 and item.dxftype() == "POLYLINE" and item.dxf.flags & 6
            )
        ]
        if handles:
            result[block.block_record_handle] = {
                "block_handle": block.block.dxf.handle,
                "closed": handles,
            }
    return {"blocks": result}
