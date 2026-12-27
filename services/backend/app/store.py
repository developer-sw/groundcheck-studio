"""Canonical contract projection and transaction-scoped PostGIS access."""

import hashlib
import json
import math
import os
from collections import OrderedDict
from functools import cache
from pathlib import Path
from threading import Lock
from uuid import uuid4

import psycopg
from jsonschema import Draft202012Validator, FormatChecker
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
DOMAIN = json.loads((ROOT / "contracts/domain.schema.json").read_text(encoding="utf8"))


class Problem(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


@cache
def validator(name):
    return Draft202012Validator(
        {**DOMAIN, "$ref": f"#/$defs/{name}"}, format_checker=FormatChecker()
    )


def checked(name, value):
    error = next(validator(name).iter_errors(value), None)
    if error:
        raise Problem(422, "INVALID_INPUT", f"{name}: invalid field at {error.json_path}")
    return value


def digest(value):
    try:
        encoded = json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
    except (OverflowError, ValueError):
        raise Problem(422, "INVALID_GEOMETRY", "Coordinates must be finite.")
    return hashlib.sha256(encoded.encode()).hexdigest()


def finite(value):
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate_bundle(bundle):
    checked("DemoBundle", bundle)
    project_id = bundle["project"]["project_id"]
    sources = set(bundle["source_manifest"]["source_version_ids"])
    evidence = {
        item["evidence_id"] for item in bundle["evidence"] if item["source_version_id"] in sources
    }

    def visit(value):
        if isinstance(value, dict):
            if (
                value.get("project_id", project_id) != project_id
                or set(value.get("evidence_ids", [])) - evidence
            ):
                raise Problem(
                    422,
                    "CROSS_PROJECT_REFERENCE",
                    "Fixture contains a foreign resource or unpinned evidence.",
                )
            for field in value.values():
                visit(field)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, (float, int)) and not finite(value):
            raise Problem(422, "INVALID_GEOMETRY", "Fixture numbers must be finite.")

    visit(bundle)
    for entity in bundle["scene"]["entities"]:
        vertical = entity["vertical"]
        low, high = vertical["z_min_m"], vertical["z_max_m"]
        if vertical["status"] == "unknown":
            valid_vertical = low is None and high is None
        else:
            valid_vertical = low is not None and high is not None and low <= high
        if not valid_vertical:
            raise Problem(422, "INVALID_GEOMETRY", "Inconsistent vertical interval.")
        for ring in entity["geometry"].get("rings", []):
            if ring[0] != ring[-1] or len(set(map(tuple, ring))) < 3:
                raise Problem(
                    422, "INVALID_GEOMETRY", "Polygon rings must be closed and nondegenerate."
                )


def read_one(db, table, column, project, identifier):
    query = sql.SQL("SELECT * FROM {} WHERE project_id=%s AND {}=%s").format(
        sql.Identifier(table), sql.Identifier(column)
    )
    row = db.execute(query, (project, identifier)).fetchone()
    if not row:
        raise Problem(404, "RESOURCE_NOT_FOUND", "Resource not found in this project.")
    return row


def insert_row(db, table, row):
    query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(table),
        sql.SQL(",").join(map(sql.Identifier, row)),
        sql.SQL(",").join(sql.Placeholder() for _ in row),
    )
    db.execute(query, list(row.values()))


def editable_branch(db, project, branch_id):
    # A solver branch exposes its evaluated head to all existing GET routes. To
    # change it, produce a new alternative revision and evaluate the new scene.
    if db.execute(
        "SELECT 1 FROM generation_alternatives WHERE project_id=%s AND id=%s", (project, branch_id)
    ).fetchone():
        raise Problem(409, "EVALUATED_BRANCH", "Amend this alternative through its generation.")


def branch_document(row):
    fields = DOMAIN["$defs"]["Branch"]["properties"]
    return checked("Branch", {field: row[field] for field in fields if field in row})


_validated_scenes = OrderedDict()
_scene_lock = Lock()


def _verify_scene(document):
    """Memoize only a successful schema check, never a DB or permission result.

    This process loads one fixed schema. A new worker starts empty. Hash the
    entire reconstructed revision including metadata and PostGIS coordinates,
    not just the revision id. Always return this read's fresh document.
    """
    key = digest(document)
    with _scene_lock:
        if key in _validated_scenes:
            _validated_scenes.move_to_end(key)
            return document
    checked("SceneRevision", document)
    with _scene_lock:
        _validated_scenes[key] = None
        if len(_validated_scenes) > 32:
            _validated_scenes.popitem(last=False)
    return document


def scene(db, project, revision, *, reuse_validation=False):
    document = read_one(db, "scenes", "scene_revision_id", project, revision)
    rows = db.execute(
        """
        SELECT e.attributes, ST_AsGeoJSON(e.shape, 17, 0)::jsonb AS geo
        FROM scene_entities m JOIN entity_versions e USING(project_id,entity_id,version_id)
        WHERE m.project_id=%s AND m.scene_revision_id=%s ORDER BY m.ordinal
    """,
        (project, revision),
    )
    entities = []
    for row in rows:
        geo = row["geo"]
        kind, field = {
            "Point": ("point", "coordinates"),
            "LineString": ("polyline", "coordinates"),
            "Polygon": ("polygon", "rings"),
        }[geo["type"]]
        entities.append(
            {**row["attributes"], "geometry": {"type": kind, field: geo["coordinates"]}}
        )
    result = {**document, "entities": entities}
    return _verify_scene(result) if reuse_validation else checked("SceneRevision", result)


def seed_bundle(db, bundle, *, members=(("local-editor", "editor"), ("local-viewer", "viewer"))):
    validate_bundle(bundle)
    project = bundle["project"]["project_id"]
    created = db.execute(
        "INSERT INTO projects(project_id,document) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING project_id",
        (project, Jsonb(bundle["project"])),
    ).fetchone()
    if not created:
        return False
    for actor, role in members:
        db.execute("INSERT INTO memberships VALUES (%s,%s,%s)", (project, actor, role))
    for key, table in (
        ("frame", "frames"),
        ("requirement_set", "requirement_sets"),
        ("catalog", "catalogs"),
        ("source_manifest", "source_manifests"),
        ("analysis_profile", "analysis_profiles"),
        ("rule_pack", "rule_packs"),
    ):
        doc = bundle[key]
        insert_row(
            db,
            table,
            {"project_id": project, "id": doc[key + "_version_id"], "document": Jsonb(doc)},
        )
    for source in bundle["sources"]:
        insert_row(
            db,
            "source_versions",
            {"project_id": project, "id": source["source_version_id"], "document": Jsonb(source)},
        )
    for item in bundle["evidence"]:
        insert_row(
            db,
            "evidence",
            {
                "project_id": project,
                "id": item["evidence_id"],
                "source_version_id": item["source_version_id"],
                "document": Jsonb(item),
            },
        )
    initial = bundle["scene"].copy()
    entities = initial.pop("entities")
    insert_row(db, "scenes", initial)
    for ordinal, entity in enumerate(entities):
        attributes = entity.copy()
        geom = attributes.pop("geometry")
        kind = {"point": "Point", "polyline": "LineString", "polygon": "Polygon"}[geom["type"]]
        geo = {"type": kind, "coordinates": geom.get("coordinates", geom.get("rings"))}
        version = uuid4()
        db.execute(
            """INSERT INTO entity_versions(project_id,entity_id,version_id,shape,attributes)
                      VALUES (%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),0),%s)""",
            (project, entity["entity_id"], version, json.dumps(geo), Jsonb(attributes)),
        )
        db.execute(
            "INSERT INTO scene_entities VALUES (%s,%s,%s,%s,%s)",
            (project, initial["scene_revision_id"], entity["entity_id"], version, ordinal),
        )
    insert_row(db, "contexts", bundle["review_context"])
    insert_row(db, "branches", bundle["branch"])
    return True
