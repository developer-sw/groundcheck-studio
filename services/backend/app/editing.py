"""Apply ordered contract commands to a candidate projection and persist its changed entities."""

import json
from copy import deepcopy
from uuid import uuid4

from psycopg.types.json import Jsonb

from . import footprints, reimport
from .store import Problem, checked, finite, read_one, scene

CATALOG_KINDS = {
    "tree": {"tree"},
    "shrub": {"planting_area"},
    "facility": {"facility"},
    "material": {"lawn", "planting_area", "path"},
}
SHAPES = {
    "tree": {"point"},
    "planting_area": {"polygon"},
    "lawn": {"polygon"},
    "path": {"polyline", "polygon"},
    "facility": {"point", "polygon"},
    "building": {"polygon"},
    "utility": {"polyline"},
    "site_boundary": {"polygon"},
    "zone": {"polygon"},
    "terrain": {"polygon"},
    "drain": {"point", "polyline"},
    "reference_proxy": {"point", "polyline", "polygon"},
}
LENGTH_KEYS = {
    "tree": {"height_m", "canopy_radius_m", "rootball_depth_m", "root_collar_diameter_m", "dbh_m"},
    "facility": {"width_m", "length_m", "height_m"},
    "path": {"width_m", "length_m", "thickness_m"},
    "utility": {"diameter_m", "depth_m"},
    "zone": {"soil_depth_m"},
    "planting_area": {
        "length_m",
        "width_m",
        "height_m",
        "canopy_radius_m",
        "rootball_depth_m",
        "soil_depth_m",
        "thickness_m",
    },
    "lawn": {"length_m", "width_m", "soil_depth_m", "thickness_m"},
    "building": {"height_m", "floor_height_m", "base_elevation_m"},
    "drain": {"diameter_m", "depth_m"},
    "shrub": {"length_m", "width_m", "height_m", "canopy_radius_m", "rootball_depth_m"},
    "material": {"length_m", "width_m", "thickness_m"},
}


def check_evidence(ids, allowed):
    if set(ids) - allowed:
        raise Problem(422, "CROSS_PROJECT_REFERENCE", "Evidence is outside the pinned source set.")


def validate_property(kind, prop, allowed_evidence):
    key = prop["key"]
    units = {k: "m" for k in LENGTH_KEYS.get(kind, ())}
    if kind == "building":
        units["floor_count"] = "count"
    if kind in CATALOG_KINDS or any(kind in kinds for kinds in CATALOG_KINDS.values()):
        units["unit_price"] = "KRW_per_item"
    if kind in ("tree", "facility", "shrub", "reference_proxy"):
        units["rotation_deg"] = "deg"
    if key not in units or prop["unit"] != units[key]:
        raise Problem(
            422, "INVALID_PROPERTY", "Property key or unit does not match this object kind."
        )
    value = prop["value"]
    if key == "floor_count":
        valid = (
            type(value) is int and 0 < value <= 2**53 - 1 and prop["state"] == "known"
            and bool(prop["evidence_ids"])
        )
    elif prop["state"] == "unknown":
        valid = value is None
    elif key in {"base_elevation_m", "floor_height_m"}:
        valid = (
            prop["state"] == "assumed" and type(value) in (int, float)
            and finite(value) and (key == "base_elevation_m" or value > 0)
        )
    else:
        valid = (
            type(value) in (int, float) and finite(value) and (key == "rotation_deg" or value >= 0)
        )
    if not valid:
        raise Problem(422, "INVALID_PROPERTY", "Invalid typed value or measurement state.")
    check_evidence(prop["evidence_ids"], allowed_evidence)


def validate_properties(record, evidence):
    keys = set()
    for prop in record["properties"]:
        if prop["key"] in keys:
            raise Problem(422, "INVALID_PROPERTY", "Property keys must be unique.")
        keys.add(prop["key"])
        validate_property(record["kind"], prop, evidence)


def validate_catalog_item(item, allowed_evidence):
    checked("CatalogItem", item)
    check_evidence(item["evidence_ids"], allowed_evidence)
    validate_properties(item, allowed_evidence)
    basis = item.get("price_basis")
    if basis:
        legacy = next((p for p in item["properties"] if p["key"] == "unit_price"), None)
        if not finite(basis["unit_price"]) or not all(basis[k].strip() for k in ("source", "included_scope")):
            raise Problem(422, "INVALID_PRICE_BASIS", "Provide a finite unit price, its source and included scope.")
        if legacy and legacy["state"] != "unknown" and (
            basis["currency"], basis["unit"], basis["unit_price"]
        ) != ("KRW", "EA", legacy["value"]):
            raise Problem(422, "INVALID_PRICE_BASIS", "The dated price and the item's KRW per-unit price disagree.")


def coordinates(geometry, dx=0, dy=0):
    def translated(point):
        if not all(finite(value) for value in point):
            raise Problem(422, "INVALID_GEOMETRY", "Coordinates must be finite.")
        xy = [float(point[0]) + dx, float(point[1]) + dy]
        if not all(finite(value) for value in xy):
            raise Problem(422, "INVALID_GEOMETRY", "Coordinate exceeds the local frame.")
        return xy

    if geometry["type"] == "point":
        return {**geometry, "coordinates": translated(geometry["coordinates"])}
    if geometry["type"] == "polyline":
        return {**geometry, "coordinates": [translated(p) for p in geometry["coordinates"]]}
    rings = []
    for ring in geometry["rings"]:
        if ring[0] != ring[-1] or len({tuple(p) for p in ring}) < 3:
            raise Problem(422, "INVALID_GEOMETRY", "Invalid polygon ring.")
        rings.append([translated(p) for p in ring])
    return {**geometry, "rings": rings}


def target_id(command):
    if command["type"] in {"add_entity", "update_imported_entity"}:
        return command["entity"]["entity_id"]
    return command["entity_id"]


def validate_entity(entity, catalog, evidence, *, reviewed_asset=False):
    if (
        entity["type_schema_version"] != "1.0"
        or entity["geometry"]["type"] not in SHAPES[entity["kind"]]
    ):
        raise Problem(
            422, "INVALID_GEOMETRY", "Invalid schema version or geometry type for this object."
        )
    if not entity["label"].strip():
        raise Problem(422, "INVALID_INPUT", "An object needs a label.")
    item_id = entity["catalog_item_id"]
    if item_id is not None:
        item = catalog.get(item_id)
        if not item or entity["kind"] not in CATALOG_KINDS[item["kind"]]:
            raise Problem(
                422,
                "INVALID_CATALOG_REFERENCE",
                "The pinned catalog does not contain a compatible item.",
            )
    if (
        entity["canonical_geometry_asset"] or entity["derived_mesh_asset_id"]
    ) and not reviewed_asset:
        raise Problem(
            422, "UNSUPPORTED_ASSET", "Geometry assets require verified project mappings."
        )
    low, high = entity["vertical"]["z_min_m"], entity["vertical"]["z_max_m"]
    if entity["vertical"]["status"] == "unknown":
        valid = low is None and high is None
    else:
        valid = (
            low is not None and high is not None and finite(low) and finite(high) and low <= high
        )
    if not valid:
        raise Problem(422, "INVALID_GEOMETRY", "Inconsistent vertical interval.")
    check_evidence(entity["evidence_ids"], evidence)
    validate_properties(entity, evidence)
    coordinates(entity["geometry"])
    if entity.get("footprint_mode") == "catalog_rectangle":
        footprints.validate(entity)


def previously_used(db, project, revision, entity_id):
    # Exclude abandoned preview branches. A previous preview of the same add
    # must still be applicable while the branch remains at its original head.
    return (
        db.execute(
            """
        WITH RECURSIVE ancestors(id) AS (
            SELECT %s::text UNION ALL
            SELECT s.parent_revision_id FROM scenes s JOIN ancestors ON s.scene_revision_id=ancestors.id
            WHERE s.project_id=%s AND s.parent_revision_id IS NOT NULL
        )
        SELECT 1 FROM scene_entities e JOIN ancestors ON e.scene_revision_id=ancestors.id
        WHERE e.project_id=%s AND e.entity_id=%s LIMIT 1
    """,
            (revision, project, project, entity_id),
        ).fetchone()
        is not None
    )


def geometry_json(geometry):
    geo = {
        "type": {"point": "Point", "polyline": "LineString", "polygon": "Polygon"}[
            geometry["type"]
        ],
        "coordinates": geometry.get("rings", geometry.get("coordinates")),
    }
    return json.dumps(geo, allow_nan=False)


def validate_topology(db, geometry):
    valid = db.execute(
        """
        SELECT ST_IsValid(shape) AND NOT ST_IsEmpty(shape)
          AND (GeometryType(shape)<>'LINESTRING' OR (ST_Length(shape)>0 AND ST_IsSimple(shape))) AS valid
        FROM (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s),0) AS shape) candidate
    """,
        (geometry_json(geometry),),
    ).fetchone()["valid"]
    if not valid:
        raise Problem(422, "INVALID_GEOMETRY", "Invalid shape or degenerate line.")


def edit(db, project, change, *, inverse=False, validate_geometries=False):
    context = read_one(
        db, "contexts", "review_context_id", project, change["base_review_context_id"]
    )
    requirements = read_one(
        db, "requirement_sets", "id", project, context["requirement_set_version_id"]
    )["document"]
    catalog = read_one(db, "catalogs", "id", project, context["catalog_version_id"])["document"]
    catalog = {item["catalog_item_id"]: item for item in catalog["items"]}
    manifest = read_one(
        db, "source_manifests", "id", project, context["source_manifest_version_id"]
    )["document"]
    evidence = {
        r["id"]
        for r in db.execute(
            "SELECT id FROM evidence WHERE project_id=%s AND source_version_id=ANY(%s)",
            (project, manifest["source_version_ids"]),
        )
    }
    known_ids = {item["requirement_id"] for item in requirements["requirements"]}
    check_evidence(change["evidence_ids"], evidence)
    source_evidence = []
    if change["origin"] == "import":
        source_evidence = change["evidence_ids"]
        from .cad_units import require_import_scale

        require_import_scale(db, project, source_evidence)
    elif inverse:
        source_evidence = [
            eid
            for cmd in change["commands"]
            if cmd["type"] in {"add_entity", "update_imported_entity"}
            for eid in cmd["entity"]["evidence_ids"]
        ]
    if (
        source_evidence
        and db.execute(
            """SELECT 1 FROM projects p JOIN evidence e USING(project_id)
           JOIN source_versions s ON s.project_id=e.project_id AND s.id=e.source_version_id
           WHERE p.project_id=%s AND p.document->>'data_policy'='synthetic_only'
             AND s.document->>'synthetic'='false' AND e.id=ANY(%s) LIMIT 1""",
            (project, source_evidence),
        ).fetchone()
    ):
        raise Problem(403, "SOURCE_POLICY_DENIED", "The current policy excludes this source.")
    base = change["base_scene_revision_id"]
    original = {e["entity_id"]: e for e in scene(db, project, base)["entities"]}
    entities = dict(original)
    changed = {}
    rectangle_targets = {}
    for command in change["commands"]:
        op = command["type"]
        target = target_id(command)
        if set(command["requirement_ids"]) - known_ids:
            raise Problem(422, "CROSS_PROJECT_REFERENCE", "Requirement is outside the pinned set.")
        if op in {"add_entity", "update_imported_entity"}:
            if op == "update_imported_entity":
                if target not in entities:
                    raise Problem(
                        409, "SOURCE_ELEMENT_EDIT_CONFLICT", "The placed object is absent."
                    )
                reimport.verify_update(db, project, change, command, entities[target], inverse)
            elif target in entities or (not inverse and (
                target in changed or (
                    previously_used(db, project, base, target)
                    and not reimport.undo_removed_building(db, project, change, command["entity"])
                )
            )):
                raise Problem(409, "ENTITY_ID_CONFLICT", "Object ID already used.")
            entity = deepcopy(command["entity"])
            reviewed_origin = change["origin"] in ("import", "merge") or inverse
            if "height_zones" in entity and (not reviewed_origin or entity.get("cad_class") != "building"):
                raise Problem(422, "INVALID_HEIGHT_ZONES", "원본 도면에서 층수 구역을 검토하세요.")
            if entity["kind"] == "building" and not reviewed_origin and any(
                prop["key"] == "floor_count" for prop in entity["properties"]
            ):
                raise Problem(422, "INVALID_PROPERTY", "Review floor labels at the source outline.")
            if ("cad_instance" in entity or "cad_class" in entity) and not reviewed_origin:
                raise Problem(422, "UNSUPPORTED_ASSET", "A CAD source reference needs a reviewed import candidate.")
            reviewed_asset = False
            if reviewed_origin and entity["canonical_geometry_asset"]:
                asset = entity["canonical_geometry_asset"]
                native = read_one(db, "geometry_assets", "id", project, asset["asset_id"])
                mesh = read_one(
                    db, "geometry_assets", "id", project, entity["derived_mesh_asset_id"]
                )
                reviewed_asset = (
                    native["sha256"] == asset["sha256"]
                    and native["asset_type"] == "ifc_shape"
                    and mesh["asset_type"] == "triangles"
                    and native["evidence_id"] == mesh["evidence_id"]
                    and native["evidence_id"] in evidence
                    and native["frame_id"] == mesh["frame_id"] == asset["frame_version_id"]
                )
            validate_entity(entity, catalog, evidence, reviewed_asset=reviewed_asset)
        else:
            entity = deepcopy(entities.get(target))
            if not entity:
                raise Problem(
                    422, "CROSS_PROJECT_REFERENCE", "Target is absent from this project and scene."
                )
            if entity["locked"] and op != "set_lock":
                raise Problem(422, "LOCKED_ENTITY", "The selected object is locked.")
            if entity.get("height_zones") and op not in {"set_height_zones", "delete_entity", "set_lock"}:
                raise Problem(422, "INVALID_HEIGHT_ZONES", "분할 건물은 원본 외곽을 유지합니다. 구역 편집을 이용하세요.")
            if op in {"translate_entity", "replace_geometry"} and (
                entity["canonical_geometry_asset"] or entity["derived_mesh_asset_id"]
            ):
                raise Problem(
                    422, "UNSUPPORTED_ASSET", "Geometry assets require a verified transform."
                )
            dimensional_edit = (
                op == "set_property" and command["property"]["key"] in footprints.DIMENSIONS
            )
            geometry_edit = op in {"replace_geometry", "translate_entity"}
            if (
                not inverse
                and (dimensional_edit or geometry_edit)
                and target not in rectangle_targets
            ):
                rectangle_targets[target] = footprints.drives_geometry(
                    db, project, base, entity
                )
            if op == "set_height_zones":
                from .zone_decisions import revise

                entity["height_zones"] = revise(entity.get("height_zones"), command)
            elif op == "set_lock":
                if not command["reason"].strip():
                    raise Problem(422, "INVALID_INPUT", "A lock change requires a reason.")
                entity["locked"] = command["locked"]
            elif op == "delete_entity":
                if not command["reason"].strip():
                    raise Problem(422, "INVALID_INPUT", "A deletion requires a reason.")
                if not inverse and any(
                    target in req["scope_entity_ids"] for req in requirements["requirements"]
                ):
                    raise Problem(
                        422, "REFERENCED_ENTITY", "The object is scoped by a pinned requirement."
                    )
                del entities[target]
                changed[target] = None
                continue
            elif op == "translate_entity":
                dx, dy, dz = command["delta_m"]
                if dz != 0 or not all(finite(n) for n in (dx, dy)):
                    raise Problem(422, "INVALID_GEOMETRY", "Use a finite planar translation.")
                entity["geometry"] = coordinates(entity["geometry"], float(dx), float(dy))
            elif op == "replace_geometry":
                geometry = command["geometry"]
                if geometry["type"] != entity["geometry"]["type"]:
                    raise Problem(
                        422,
                        "INVALID_GEOMETRY",
                        "A replacement must preserve the object's geometry type.",
                    )
                entity["geometry"] = coordinates(geometry)
            elif op == "set_property":
                prop = command["property"]
                if prop["key"] == "floor_count" and not inverse:
                    raise Problem(422, "INVALID_PROPERTY", "Review floor labels at the source outline.")
                validate_property(entity["kind"], prop, evidence)
                properties = {value["key"]: value for value in entity["properties"]}
                properties[prop["key"]] = prop
                entity["properties"] = list(properties.values())
                if dimensional_edit and rectangle_targets.get(target):
                    footprints.resize(entity)
            else:
                raise Problem(422, "UNSUPPORTED_COMMAND", "This command is not implemented.")
            if geometry_edit and rectangle_targets.get(target):
                footprints.validate(entity)
        if validate_geometries and (
            op in {"add_entity", "update_imported_entity", "translate_entity", "replace_geometry"}
            or rectangle_targets.get(target)
        ):
            validate_topology(db, entity["geometry"])
        entities[target] = entity
        changed[target] = entity
    for entity in changed.values():
        if entity and entity["kind"] == "building":
            from .building_height import resolve_building

            if resolve_building(entity)["conflict"]:
                raise Problem(422, "BUILDING_HEIGHT_CONFLICT", "건물 표고와 높이 근거가 일치하지 않습니다. 층고 가정과 원본을 확인하세요.")
    if not any(entity != original.get(target) for target, entity in changed.items()):
        raise Problem(422, "EMPTY_CHANGE", "The commands leave the scene unchanged.")
    return changed


def persist_edits(db, project, revision, changed):
    for target, entity in changed.items():
        if entity is None:
            db.execute(
                "DELETE FROM scene_entities WHERE project_id=%s AND scene_revision_id=%s AND entity_id=%s",
                (project, revision, target),
            )
            continue
        attributes = entity.copy()
        geometry = attributes.pop("geometry")
        version = uuid4()
        db.execute(
            """
            INSERT INTO entity_versions(project_id,entity_id,version_id,shape,attributes)
            VALUES (%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),0),%s)
        """,
            (project, target, version, geometry_json(geometry), Jsonb(attributes)),
        )
        db.execute(
            """
            INSERT INTO scene_entities(project_id,scene_revision_id,entity_id,version_id,ordinal)
            SELECT %s,%s,%s,%s,COALESCE(MAX(ordinal),-1)+1 FROM scene_entities WHERE project_id=%s AND scene_revision_id=%s
            ON CONFLICT (project_id,scene_revision_id,entity_id) DO UPDATE SET version_id=excluded.version_id
        """,
            (project, revision, target, version, project, revision),
        )
    check_bounds(db, project, revision)


def check_bounds(db, project, revision):
    violation = db.execute(
        """
        WITH objects AS (
            SELECT e.shape,e.attributes->>'kind' AS kind FROM scene_entities m JOIN entity_versions e USING(project_id,entity_id,version_id)
            WHERE m.project_id=%s AND m.scene_revision_id=%s
        ), boundary AS (SELECT ST_Union(shape) AS shape FROM objects WHERE kind='site_boundary')
        SELECT 1 FROM objects,boundary WHERE objects.kind<>'site_boundary'
          AND boundary.shape IS NOT NULL AND NOT ST_CoveredBy(objects.shape,boundary.shape) LIMIT 1
    """,
        (project, revision),
    ).fetchone()
    if violation:
        raise Problem(422, "INVALID_GEOMETRY", "A scene object is outside the site boundary.")
