"""Immutable DWG conversion records and source-scoped DXF display assets."""

import hashlib
import json
from collections import Counter

from psycopg.types.json import Jsonb

from .adapters import INSTANCE_READERS
from .source_objects import get_blob, put_blob
from .store import Problem, checked, read_one

MAX_DISPLAY_BYTES = 48 * 1024 * 1024
MAX_GRAPH_PATHS = 30_000


def source(db, project, sid):
    return sources(db, project, (sid,))[0]


def sources(db, project, ids):
    """Check all selected drawings against one current project policy snapshot."""
    rows = {
        row["id"]: row
        for row in db.execute(
            """SELECT s.id, s.document, p.document->>'data_policy' AS policy
                 FROM source_versions s JOIN projects p USING (project_id)
                WHERE s.project_id=%s AND s.id=ANY(%s)""",
            (project, list(ids)),
        )
    }
    result = []
    for sid in ids:
        if sid not in rows:
            raise Problem(404, "RESOURCE_NOT_FOUND", "Resource not found in this project.")
        record = rows[sid]["document"]
        if record.get("data_policy") not in {"external_ai_disabled", "synthetic_only"}:
            raise Problem(
                422,
                "CAD_SOURCE_POLICY",
                "Register a source version with external transfer disabled.",
            )
        if not record["synthetic"] and rows[sid]["policy"] == "synthetic_only":
            raise Problem(
                403, "SOURCE_POLICY_DENIED", "This project accepts synthetic sources only."
            )
        result.append(record)
    return result


def conversion(db, project, actor, body):
    checked("CadConversionRequest", body)
    for role, kind in (("original", "dwg"), ("derived", "dxf")):
        record = source(db, project, body[f"{role}_source_version_id"])
        if record["kind"] != kind or record["sha256"] != body[f"{role}_sha256"]:
            raise Problem(
                422,
                "CAD_SOURCE_MISMATCH",
                "Select the archived DWG and its exact DXF derivative.",
            )
    audit = body["handle_audit"]
    original_handles = [
        *audit["unchanged"],
        *audit["missing"],
        *(c["original"] for c in audit["changed"]),
    ]
    derived_handles = [
        *audit["unchanged"],
        *audit["added"],
        *(c["derived"] for c in audit["changed"]),
    ]
    for handles in (original_handles, derived_handles):
        if any(n > 1 for n in Counter(h.upper() for h in handles).values()):
            raise Problem(
                422,
                "CAD_HANDLE_CONFLICT",
                "Each assessed handle needs one comparison outcome.",
            )
    if any(
        pair["original"].upper() == pair["derived"].upper() for pair in audit["changed"]
    ):
        raise Problem(
            422,
            "CAD_HANDLE_CONFLICT",
            "A changed handle must name a different derivative handle.",
        )
    doc = {**body, "project_id": project, "registered_by": actor}
    db.execute(
        """INSERT INTO cad_conversions VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (
            project,
            body["conversion_id"],
            body["original_source_version_id"],
            body["derived_source_version_id"],
            Jsonb(doc),
        ),
    )
    saved = read_one(db, "cad_conversions", "id", project, body["conversion_id"])[
        "document"
    ]
    if saved != doc:
        raise Problem(409, "VERSION_EXISTS", "Choose a new conversion version.")
    return saved


def _placement(attrs):
    fields = (
        "handle",
        "layer",
        "definition_id",
        "transform",
        "insert_point",
        "block_name",
        "rotation_deg",
        "scale",
        "insert_path",
        "cad_role",
        "array_index",
        "attached_attributes",
        "xref_path",
        "xref_mode",
    )
    return {k: attrs[k] for k in fields if k in attrs}


def _drawing_root(items):
    root = {
        "definition_id": "model",
        "name": "*Model_Space",
        "base_point": [0, 0, 0],
        "paths": [],
        "placements": [],
        "warnings": [],
    }
    for item in items:
        attrs = item["attributes"]
        if attrs.get("space") != "model" or attrs.get("unsupported"):
            continue
        if attrs.get("cad_role") in {"instance", "xref"}:
            root["placements"].append(_placement(attrs))
            continue
        g = item.get("geometry")
        if not g or g["type"] == "point":
            continue
        rings = g["rings"] if g["type"] == "polygon" else [g["coordinates"]]
        for ring in rings:
            root["paths"].append(
                {
                    "handle": attrs["handle"],
                    "layer": item["layer"],
                    "points": [[x, y, 0] for x, y in ring],
                    **(
                        {"fit": attrs["polyline_fit"]}
                        if "polyline_fit" in attrs
                        else {}
                    ),
                }
            )
    return root


def _multiply(left, right):
    # ezdxf row vectors: nested block -> parent -> model.
    return [
        sum(left[row * 4 + k] * right[k * 4 + col] for k in range(4))
        for row in range(4)
        for col in range(4)
    ]


def _index_xrefs(definitions, items):
    """Expand only paths ending at an XREF. Ordinary symbol geometry is never copied."""
    cache = {}

    def leaves(ref, active):
        handle = ref["handle"]
        if "array_index" in ref:
            row, col = ref["array_index"]
            handle = f"{handle}@{row},{col}"
        if ref["cad_role"] == "xref":
            return [
                {
                    "reference_name": ref.get("xref_path", ""),
                    "insert_handle": ref["handle"],
                    "insert_path": [handle],
                    "xref_mode": ref.get("xref_mode", "attach"),
                    "transform": ref["transform"],
                }
            ]
        key = ref.get("definition_id")
        if key not in definitions or key in active:
            return []
        if key not in cache:
            found = []
            for child in definitions[key]["placements"]:
                found.extend(leaves(child, active | {key}))
                if len(found) > MAX_GRAPH_PATHS:
                    raise Problem(
                        422,
                        "DXF_RESOURCE_LIMIT",
                        "The drawing has too many reference placements.",
                    )
            cache[key] = found
        return [
            {
                **leaf,
                "insert_path": [handle, *leaf["insert_path"]],
                "transform": _multiply(leaf["transform"], ref["transform"]),
            }
            for leaf in cache[key]
        ]

    refs = []
    for item in items:
        a = item["attributes"]
        if a.get("cad_role") in {"xref", "instance"} and not a.get("unsupported"):
            for leaf in leaves(a, set()):
                refs.append({**leaf, "space": a["space"], "layout": a["layout"]})
                if len(refs) > MAX_GRAPH_PATHS:
                    raise Problem(
                        422,
                        "DXF_RESOURCE_LIMIT",
                        "The drawing has too many reference placements.",
                    )
    return refs


def _display_bytes(result):
    return json.dumps(
        result,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode()


def _matches_early_display(result, saved_sha):
    # Early version 3 display files omitted attached attribute text on model-space
    # placements. Compare the exact earlier serialization, including every geometry,
    # nested definition and placement, before reusing those immutable bytes.
    *blocks, model = result["definitions"]
    if not any("attached_attributes" in ref for ref in model["placements"]):
        return False
    placements = [
        {k: v for k, v in ref.items() if k != "attached_attributes"}
        for ref in model["placements"]
    ]
    legacy = {**result, "definitions": [*blocks, {**model, "placements": placements}]}
    return hashlib.sha256(_display_bytes(legacy)).hexdigest() == saved_sha


def save_definitions(db, project, sid, definitions, items, *, version=3):
    """Called by the fenced import transaction. Subsequent mappings share identical bytes."""
    result = {
        "source_version_id": sid,
        "model_definition_id": "model",
        "definitions": [
            {"definition_id": key, **definition}
            for key, definition in definitions.items()
        ]
        + [_drawing_root(items)],
    }
    data = _display_bytes(result)
    if len(data) > MAX_DISPLAY_BYTES:
        raise Problem(
            422, "DXF_RESOURCE_LIMIT", "The drawing exceeds the display asset budget."
        )
    sha = hashlib.sha256(data).hexdigest()
    if version not in INSTANCE_READERS:
        raise ValueError("ADAPTER_VERSION_UNAVAILABLE")
    params = (project, sid, version)
    prior = db.execute(
        "SELECT sha256 FROM cad_definition_sets WHERE project_id=%s AND source_id=%s AND reader_version=%s",
        params,
    ).fetchone()
    if prior:
        if prior["sha256"] == sha or (
            version == 3 and _matches_early_display(result, prior["sha256"])
        ):
            return
        raise Problem(
            409,
            "CAD_DEFINITION_CONFLICT",
            "This source already has a different immutable definition set.",
        )
    graph = _index_xrefs(definitions, items)
    key, _ = put_blob(project, "cad-display", data)
    db.execute(
        "INSERT INTO cad_definition_sets VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (*params, sha, key, Jsonb(graph)),
    )
    stored = db.execute(
        "SELECT sha256 FROM cad_definition_sets WHERE project_id=%s AND source_id=%s AND reader_version=%s",
        params,
    ).fetchone()
    if stored["sha256"] != sha:
        raise Problem(
            409,
            "CAD_DEFINITION_CONFLICT",
            "This source already has a different immutable definition set.",
        )


def load_definitions(db, project, sid, reader_version):
    row = db.execute(
        "SELECT sha256,storage_key FROM cad_definition_sets WHERE project_id=%s AND source_id=%s AND reader_version=%s",
        (project, sid, reader_version),
    ).fetchone()
    if not row:
        raise Problem(
            404, "RESOURCE_NOT_FOUND", "Import this DXF in instance mode first."
        )
    data = get_blob(row["storage_key"])
    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise Problem(
            503, "STORAGE_INTEGRITY", "The CAD display asset failed its digest check."
        )
    return data, row["sha256"]


def require_bundle_member(db, project, bundle_id, sid):
    if not db.execute(
        "SELECT 1 FROM cad_bundle_members WHERE project_id=%s AND bundle_id=%s AND source_id=%s",
        (project, bundle_id, sid),
    ).fetchone():
        raise Problem(
            422,
            "CAD_BUNDLE_SCOPE",
            "The selected source must belong to this project bundle.",
        )
