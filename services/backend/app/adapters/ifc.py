"""Read IFC STEP products, preserve their native shape, and triangulate for display."""

import base64
import json
import math
from collections import Counter

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.unit as unit_util
from shapely import Polygon, union_all
from shapely.errors import GEOSException

# Bound the serializable mesh and projection work in addition to the worker process limits.
MAX_FACES_PER_PRODUCT = 100_000
MAX_FACES_PER_FILE = 300_000


def reference(value):
    if isinstance(value, ifcopenshell.entity_instance):
        return {"step_id": value.id(), "class": value.is_a(), "name": getattr(value, "Name", None)}
    raise TypeError("Unsupported IFC property value")


def metadata(value):
    return json.loads(json.dumps(value, default=reference, allow_nan=False))


def length_unit(project):
    units = project.UnitsInContext
    lengths = (
        [u for u in units.Units if getattr(u, "UnitType", None) == "LENGTHUNIT"] if units else []
    )
    if len(lengths) != 1:
        return "unknown", None
    unit = lengths[0]
    name = unit_util.get_full_unit_name(unit)
    if not (unit.is_a("IfcSIUnit") or unit.is_a("IfcConversionBasedUnit")):
        return name, None
    scale = unit_util.get_unit_scale(unit)
    symbol = {"MILLIMETRE": "mm", "CENTIMETRE": "cm", "METRE": "m", "FOOT": "ft", "INCH": "in"}.get(
        name, name
    )
    return symbol, scale if scale > 0 and math.isfinite(scale) else None


def project_frame(model, project):
    contexts = []
    for context in project.RepresentationContexts or ():
        if not context.is_a("IfcGeometricRepresentationContext"):
            continue
        north = context.TrueNorth
        contexts.append(
            {
                "step_id": context.id(),
                "type": context.ContextType,
                "world_coordinate_system": placement_util.get_axis2placement(
                    context.WorldCoordinateSystem
                ).tolist(),
                "true_north": list(north.DirectionRatios) if north else None,
            }
        )
    maps = []
    if model.schema != "IFC2X3":
        for op in model.by_type("IfcCoordinateOperation"):
            info = op.get_info()
            info["TargetCRS"] = op.TargetCRS.get_info() if op.TargetCRS else None
            maps.append(metadata(info))
    else:
        conversion = element_util.get_pset(project, "ePSet_MapConversion")
        if conversion:
            maps.append(metadata(conversion))
    return {
        "schema": model.schema_identifier,
        "project_guid": project.GlobalId,
        "contexts": contexts,
        "map_conversions": maps,
    }


def subset_bytes(model, project, product):
    # file.add follows forward STEP dependencies: project units, representation
    # context, full local-placement chain, and the original (untessellated) shape.
    result = ifcopenshell.file(schema=model.schema_identifier)
    # The constructor normally stamps the current time. Keep this derived asset
    # byte-identical across attempts against the same source and engine version.
    result.header.file_name.time_stamp = model.header.file_name.time_stamp
    result.header.file_name.name = f"{product.GlobalId}.ifc"
    result.add(project)
    copied = result.add(product)
    for relation in getattr(product, "HasOpenings", ()):
        result.add(relation)
    for relation in [*getattr(product, "IsDefinedBy", ()), *getattr(product, "IsTypedBy", ())]:
        if relation.is_a("IfcRelDefinesByProperties"):
            kwargs = {"RelatingPropertyDefinition": result.add(relation.RelatingPropertyDefinition)}
        elif relation.is_a("IfcRelDefinesByType"):
            kwargs = {"RelatingType": result.add(relation.RelatingType)}
        else:
            continue
        result.create_entity(
            relation.is_a(),
            GlobalId=relation.GlobalId,
            OwnerHistory=result.add(relation.OwnerHistory) if relation.OwnerHistory else None,
            Name=relation.Name,
            Description=relation.Description,
            RelatedObjects=[copied],
            **kwargs,
        )
    if model.schema != "IFC2X3":
        for op in model.by_type("IfcCoordinateOperation"):
            result.add(op)
    content = result.to_string().encode("utf8")
    return {"format": "ifc_shape", "content_b64": base64.b64encode(content).decode("ascii")}


def mesh_of(settings, element, budget):
    shape = ifcopenshell.geom.create_shape(settings, element)
    if shape is None:
        raise ValueError("IFC_SHAPE_UNSUPPORTED")
    geometry = shape.geometry
    faces = geometry.faces
    count = len(faces) // 3
    if not count or len(faces) % 3:
        raise ValueError("IFC_NO_TRIANGLES")
    if count > min(budget, MAX_FACES_PER_PRODUCT):
        raise ValueError("IFC_MESH_LIMIT")
    coords = geometry.verts
    if not coords or len(coords) % 3 or not all(math.isfinite(v) for v in coords):
        raise ValueError("IFC_INVALID_VERTICES")
    vertices = [list(coords[i : i + 3]) for i in range(0, len(coords), 3)]
    if min(faces) < 0 or max(faces) >= len(vertices):
        raise ValueError("IFC_INVALID_INDICES")
    return {
        "vertices": vertices,
        "triangles": [list(faces[i : i + 3]) for i in range(0, len(faces), 3)],
    }


def footprint(mesh):
    vertices = mesh["vertices"]
    # Project the actual triangle faces. Union retains concavities and courtyards.
    polygons = []
    for face in mesh["triangles"]:
        poly = Polygon([vertices[i][:2] for i in face])
        if poly.area > 0:
            polygons.append(poly)
    outline = union_all(polygons)
    if outline.geom_type == "Polygon" and not outline.is_empty and outline.is_valid:
        return {
            "type": "polygon",
            "rings": [
                [list(p) for p in ring.coords] for ring in (outline.exterior, *outline.interiors)
            ],
        }, None
    # SceneGeometry has no MultiPolygon. Retain the true mesh and original solid;
    # a point only locates the reference and is never described as its measured area.
    return {"type": "point", "coordinates": vertices[0][:2]}, "IFC_REFERENCE_POINT_ONLY"


def parse(data: bytes):
    data = data.removeprefix(b"\xef\xbb\xbf")
    if not data.strip().startswith(b"ISO-10303-21;") or not data.rstrip().endswith(
        b"END-ISO-10303-21;"
    ):
        raise ValueError("IFC_CORRUPT")
    try:
        try:
            step = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            step = data.decode("latin1")
        model = ifcopenshell.file.from_string(step)
        projects = model.by_type("IfcProject")
        if len(projects) != 1:
            raise ValueError("IFC_PROJECT_REQUIRED")
        project = projects[0]
        unit, scale = length_unit(project)
        frame = project_frame(model, project)
        products = model.by_type("IfcProduct")
    except ifcopenshell.SchemaError as exc:
        raise ValueError("IFC_SCHEMA_UNSUPPORTED") from exc
    except (ifcopenshell.Error, RuntimeError, ValueError, AttributeError, TypeError) as exc:
        raise ValueError("IFC_CORRUPT") from exc
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("convert-back-units", True)
    warnings = [] if scale is not None else ["IFC_LENGTH_UNIT_UNKNOWN"]
    if frame["map_conversions"]:
        warnings.append("IFC_MAP_CONVERSION_RETAINED_FOR_REVIEW")
    items = []
    unsupported = 0
    ids = Counter(product.GlobalId for product in products)
    budget = MAX_FACES_PER_FILE
    for product in products:
        guid, step_id = product.GlobalId, product.id()
        unique = bool(guid and ids[guid] == 1)
        key = guid if unique else f"step-{step_id}"
        attrs = {
            "global_id": guid,
            "step_id": step_id,
            "ifc_class": product.is_a(),
            "original_length_unit": unit,
            "metres_per_unit": scale,
            "model_frame": frame,
            "height_datum": None,
        }
        item = {
            "key": key,
            "label": product.Name or product.is_a(),
            "layer": product.is_a(),
            "locator_type": "ifc_entity",
            "locator": guid if unique else f"#{step_id}",
            "page": None,
            "quote": None,
            "geometry": None,
            "attributes": attrs,
        }
        items.append(item)
        try:
            attrs["properties"] = metadata(element_util.get_psets(product))
            layers = element_util.get_layers(model, product)
            attrs["layers"] = sorted({layer.Name for layer in layers if layer.Name})
            item["layer"] = attrs["layers"][0] if attrs["layers"] else product.is_a()
            placement = product.ObjectPlacement
            attrs["placement"] = (
                placement_util.get_local_placement(placement).tolist()
                if placement and placement.is_a("IfcLocalPlacement")
                else None
            )
            if not unique:
                raise ValueError("IFC_AMBIGUOUS_GUID")
            if not product.Representation:
                raise ValueError("IFC_NO_REPRESENTATION")
            if product.is_a("IfcOpeningElement"):
                raise ValueError("IFC_OPENING_IN_HOST_SHAPE")
            if placement and not placement.is_a("IfcLocalPlacement"):
                raise ValueError("IFC_PLACEMENT_UNSUPPORTED")
            mesh = mesh_of(settings, product, budget)
            geometry, reason = footprint(mesh)
            item.update(
                canonical=subset_bytes(model, project, product), mesh=mesh, geometry=geometry
            )
            budget -= len(mesh["triangles"])
            if reason:
                warnings.append(f"{key}: {reason}")
                unsupported += 1
            attrs["parse_status"] = "reference_point" if reason else "triangulated"
        except (
            RuntimeError,
            ValueError,
            AttributeError,
            IndexError,
            TypeError,
            RecursionError,
            GEOSException,
        ) as exc:
            known = {
                "IFC_NO_REPRESENTATION",
                "IFC_OPENING_IN_HOST_SHAPE",
                "IFC_PLACEMENT_UNSUPPORTED",
                "IFC_AMBIGUOUS_GUID",
                "IFC_SHAPE_UNSUPPORTED",
                "IFC_NO_TRIANGLES",
                "IFC_MESH_LIMIT",
                "IFC_INVALID_VERTICES",
                "IFC_INVALID_INDICES",
            }
            code = (
                str(exc)
                if isinstance(exc, ValueError) and str(exc) in known
                else "IFC_ELEMENT_UNSUPPORTED"
            )
            attrs.update(parse_status="unsupported", reason=code)
            warnings.append(f"{key}: {code}")
            unsupported += 1
    if not items:
        warnings.append("IFC_NO_PRODUCTS")
    return {
        "unit": unit,
        "metres_per_unit": scale,
        "axis": "y_up",
        "items": items,
        "unsupported_count": unsupported,
        "warnings": warnings,
    }
