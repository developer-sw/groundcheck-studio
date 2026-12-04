from uuid import uuid4

from psycopg.types.json import Jsonb

from .store import Problem, checked, digest, finite, insert_row, read_one, scene


def current_base(db, project, change):
    branch = read_one(db, "branches", "branch_id", project, change["branch_id"])
    if (branch["active_review_context_id"], branch["head_revision_id"]) != (
        change["base_review_context_id"],
        change["base_scene_revision_id"],
    ):
        raise Problem(409, "CONTEXT_CONFLICT", "Branch advanced. Reload the current scene.")
    return branch


def validate_targets(db, project, change):
    if change["origin"] != "manual" or any(
        cmd["type"] != "translate_entity" for cmd in change["commands"]
    ):
        raise Problem(422, "UNSUPPORTED_COMMAND", "The current editor supports manual translation.")
    context = read_one(
        db, "contexts", "review_context_id", project, change["base_review_context_id"]
    )
    requirements = read_one(
        db, "requirement_sets", "id", project, context["requirement_set_version_id"]
    )
    known_ids = {item["requirement_id"] for item in requirements["document"]["requirements"]}
    manifest = read_one(
        db, "source_manifests", "id", project, context["source_manifest_version_id"]
    )
    valid_evidence = db.execute(
        "SELECT id FROM evidence WHERE project_id=%s AND source_version_id=ANY(%s)",
        (project, manifest["document"]["source_version_ids"]),
    )
    if set(change["evidence_ids"]) - {r["id"] for r in valid_evidence}:
        raise Problem(422, "CROSS_PROJECT_REFERENCE", "Evidence is outside the pinned source set.")
    for command in change["commands"]:
        if not all(finite(value) for value in command["delta_m"]):
            raise Problem(422, "INVALID_GEOMETRY", "Translation components must be finite.")
        if set(command["requirement_ids"]) - known_ids:
            raise Problem(422, "CROSS_PROJECT_REFERENCE", "Requirement is outside the pinned set.")
        if command["delta_m"][2] != 0:
            raise Problem(422, "INVALID_GEOMETRY", "This editor supports planar translation only.")
        row = db.execute(
            """SELECT attributes FROM scene_entities JOIN entity_versions USING(project_id,entity_id,version_id)
                            WHERE project_id=%s AND scene_revision_id=%s AND entity_id=%s""",
            (project, change["base_scene_revision_id"], command["entity_id"]),
        ).fetchone()
        if not row:
            raise Problem(
                422, "CROSS_PROJECT_REFERENCE", "Target does not belong to this project and scene."
            )
        if row["attributes"]["locked"]:
            raise Problem(422, "LOCKED_ENTITY", "The selected object is locked.")
        if (
            row["attributes"]["canonical_geometry_asset"]
            or row["attributes"]["derived_mesh_asset_id"]
        ):
            raise Problem(
                422, "UNSUPPORTED_COMMAND", "Asset-backed translation requires an asset transform."
            )


def create(db, project, change):
    checked("ChangeSet", change)
    if change["project_id"] != project:
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "ChangeSet project does not match the request."
        )
    current_base(db, project, change)
    validate_targets(db, project, change)
    existing = db.execute(
        "SELECT 1 FROM change_sets WHERE project_id=%s AND change_set_id=%s",
        (project, change["change_set_id"]),
    ).fetchone()
    if existing:
        raise Problem(409, "CHANGE_SET_EXISTS", "ChangeSet ID already used.")
    insert_row(
        db,
        "change_sets",
        {
            k: change[k]
            for k in (
                "project_id",
                "change_set_id",
                "branch_id",
                "base_review_context_id",
                "base_scene_revision_id",
            )
        }
        | {"document": Jsonb(change)},
    )
    return change


def move_entity(db, project, revision, command):
    target = command["entity_id"]
    dx, dy, _ = command["delta_m"]
    base = (project, revision, target)
    result = db.execute(
        """
        WITH moved AS (
            SELECT e.attributes, ST_Translate(e.shape,%s::double precision,%s::double precision) AS shape
              FROM scene_entities m JOIN entity_versions e USING(project_id,entity_id,version_id)
             WHERE m.project_id=%s AND m.scene_revision_id=%s AND m.entity_id=%s
        ), boundary AS (
            SELECT ST_Union(e.shape) AS shape FROM scene_entities m JOIN entity_versions e USING(project_id,entity_id,version_id)
             WHERE m.project_id=%s AND m.scene_revision_id=%s AND e.attributes->>'kind'='site_boundary'
        )
        INSERT INTO entity_versions(project_id,entity_id,version_id,shape,attributes)
        SELECT %s,%s,%s,moved.shape,moved.attributes FROM moved,boundary
         WHERE ST_IsValid(moved.shape) AND NOT ST_IsEmpty(moved.shape)
           AND (GeometryType(moved.shape) <> 'LINESTRING' OR ST_Length(moved.shape)>0)
           AND (boundary.shape IS NULL OR ST_CoveredBy(moved.shape,boundary.shape))
        RETURNING version_id
    """,
        (dx, dy, *base, project, revision, project, target, uuid4()),
    ).fetchone()
    if not result:
        raise Problem(422, "INVALID_GEOMETRY", "The move is invalid or outside the site boundary.")
    db.execute(
        "UPDATE scene_entities SET version_id=%s WHERE project_id=%s AND scene_revision_id=%s AND entity_id=%s",
        (result["version_id"], *base),
    )


def candidate_hash(db, project, context):
    return digest({"context": context, "scene": scene(db, project, context["scene_revision_id"])})


def preview(db, project, change_id):
    change = read_one(db, "change_sets", "change_set_id", project, change_id)["document"]
    current_base(db, project, change)
    validate_targets(db, project, change)
    base = change["base_scene_revision_id"]
    revision = str(uuid4())
    previous = read_one(db, "scenes", "scene_revision_id", project, base)
    insert_row(
        db, "scenes", {**previous, "scene_revision_id": revision, "parent_revision_id": base}
    )
    db.execute(
        """INSERT INTO scene_entities SELECT project_id,%s,entity_id,version_id,ordinal FROM scene_entities
                  WHERE project_id=%s AND scene_revision_id=%s""",
        (revision, project, base),
    )
    for command in change["commands"]:
        move_entity(db, project, revision, command)
    context = read_one(
        db, "contexts", "review_context_id", project, change["base_review_context_id"]
    )
    context.update(scene_revision_id=revision, review_context_id=str(uuid4()))
    insert_row(db, "contexts", context)
    result = checked(
        "ChangePreview",
        {
            "preview_id": str(uuid4()),
            "change_set_id": change_id,
            "base_review_context_id": change["base_review_context_id"],
            "candidate_scene_revision_id": revision,
            "candidate_review_context_id": context["review_context_id"],
            "candidate_sha256": candidate_hash(db, project, context),
            "payload_sha256": digest(change),
            "changed_entity_ids": list(
                dict.fromkeys(cmd["entity_id"] for cmd in change["commands"])
            ),
            "blocking_errors": [],
            "warnings": [],
            "preview_check_run_id": None,
        },
    )
    insert_row(
        db,
        "previews",
        {
            "project_id": project,
            "preview_id": result["preview_id"],
            "change_set_id": change_id,
            "document": Jsonb(result),
            "candidate_context_id": context["review_context_id"],
            "candidate_scene_id": revision,
        },
    )
    return result


def apply(db, project, actor, branch_id, change_id, etag, body):
    branch = read_one(db, "branches", "branch_id", project, branch_id)
    if not etag:
        raise Problem(428, "ETAG_REQUIRED", "Send the ETag of the branch you reviewed.")
    if etag != '"{}"'.format(branch["branch_version"]):
        raise Problem(
            412, "ETAG_MISMATCH", "Another edit changed the branch. Reload the current scene."
        )
    checked("ApplyRequest", body)
    change = read_one(db, "change_sets", "change_set_id", project, change_id)["document"]
    if (
        change["branch_id"] != branch_id
        or body["base_review_context_id"] != branch["active_review_context_id"]
    ):
        raise Problem(409, "CONTEXT_CONFLICT", "Base context or branch does not match.")
    current_base(db, project, change)
    validate_targets(db, project, change)
    proposed = read_one(db, "previews", "preview_id", project, body["preview_id"])["document"]
    context = read_one(
        db, "contexts", "review_context_id", project, proposed["candidate_review_context_id"]
    )
    if (
        proposed["change_set_id"] != change_id
        or proposed["base_review_context_id"] != body["base_review_context_id"]
        or body["payload_sha256"] != proposed["payload_sha256"]
        or body["payload_sha256"] != digest(change)
        or body["candidate_sha256"] != proposed["candidate_sha256"]
        or body["candidate_sha256"] != candidate_hash(db, project, context)
    ):
        raise Problem(409, "STALE_PREVIEW", "The reviewed preview does not match this command.")
    if body["acknowledged_finding_ids"]:
        raise Problem(422, "INVALID_REFERENCE", "No findings were produced for this preview.")
    revision, context_id = context["scene_revision_id"], context["review_context_id"]
    advanced = db.execute(
        """UPDATE branches SET head_revision_id=%s, active_review_context_id=%s, branch_version=branch_version+1
        WHERE project_id=%s AND branch_id=%s AND branch_version=%s RETURNING branch_version""",
        (revision, context_id, project, branch_id, branch["branch_version"]),
    ).fetchone()
    if not advanced:
        raise Problem(412, "ETAG_MISMATCH", "Another edit changed the branch.")
    sequence = db.execute(
        "UPDATE projects SET event_sequence=event_sequence+1 WHERE project_id=%s RETURNING event_sequence",
        (project,),
    ).fetchone()["event_sequence"]
    insert_row(
        db,
        "events",
        {
            "project_id": project,
            "sequence": sequence,
            "review_context_id": context_id,
            "change_set_id": change_id,
            "actor": actor,
        },
    )
    job = str(uuid4())
    insert_row(
        db,
        "jobs",
        {
            "project_id": project,
            "job_id": job,
            "review_context_id": context_id,
            "kind": "verify_snapshot",
            "status": "queued",
        },
    )
    return checked(
        "CommandReceipt",
        {
            "receipt_id": str(uuid4()),
            "change_set_id": change_id,
            "scene_revision_id": revision,
            "review_context_id": context_id,
            "branch_version": advanced["branch_version"],
            "job_ids": [job],
            "event_sequence": sequence,
        },
    )
