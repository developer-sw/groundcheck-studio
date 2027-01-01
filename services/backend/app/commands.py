from uuid import uuid4

from psycopg.types.json import Jsonb

from . import editing, footprints, spatial_rules, undo
from .store import (
    Problem,
    checked,
    digest,
    editable_branch,
    insert_row,
    read_one,
    scene,
)


def current_base(db, project, change):
    if change["origin"] == "merge":
        from .branch_merge import guard

        guard(db, project, change)
    editable_branch(db, project, change["branch_id"])
    branch = read_one(db, "branches", "branch_id", project, change["branch_id"])
    if (branch["active_review_context_id"], branch["head_revision_id"]) != (
        change["base_review_context_id"],
        change["base_scene_revision_id"],
    ):
        raise Problem(
            409, "CONTEXT_CONFLICT", "Branch advanced. Reload the current scene."
        )
    return branch


def create(db, project, change):
    checked("ChangeSet", change)
    if change["project_id"] != project:
        raise Problem(
            422,
            "CROSS_PROJECT_REFERENCE",
            "ChangeSet project does not match the request.",
        )
    if change["origin"] != "manual":
        raise Problem(
            422, "UNSUPPORTED_COMMAND", "Only the server may create derived proposals."
        )
    current_base(db, project, change)
    editing.edit(db, project, change)
    return store_change(db, project, change)


def store_change(db, project, change):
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


def candidate_hash(context, document):
    return digest({"context": context, "scene": document})


def preview(db, project, change_id, actor):
    change = read_one(db, "change_sets", "change_set_id", project, change_id)[
        "document"
    ]
    current_base(db, project, change)
    if change["origin"] == "generation":
        from .generation_decisions import reviewed_preview

        return reviewed_preview(db, project, actor, change)
    return preview_snapshot(db, project, change, actor)


def preview_snapshot(db, project, change, actor):
    """Materialize a candidate from its immutable base. Does not advance any branch."""
    from .proposal_jobs import check_change

    if change["origin"] == "tree_review":
        raise Problem(409, "TREE_WORKFLOW", "조경 검토에서 이동안을 확인하세요.")
    check_change(db, project, actor, change)
    source = (
        undo.original_for(db, project, change, actor)
        if change["origin"] == "undo"
        else None
    )
    changed = editing.edit(
        db, project, change, inverse=source is not None, validate_geometries=True
    )
    return materialize(db, project, change, changed, source)


def materialize(db, project, change, changed, source=None):
    """Copy the immutable manifest, including when only the CAD overlay changes."""
    change_id = change["change_set_id"]
    base = change["base_scene_revision_id"]
    revision = str(uuid4())
    previous = read_one(db, "scenes", "scene_revision_id", project, base)
    if change["origin"] == "import" and previous["synthetic"]:
        previous["synthetic"] = not db.execute(
            """SELECT 1 FROM evidence e JOIN source_versions s
                ON s.project_id=e.project_id AND s.id=e.source_version_id
               WHERE e.project_id=%s AND e.id=ANY(%s) AND s.document->>'synthetic'='false' LIMIT 1""",
            (project, change["evidence_ids"]),
        ).fetchone()
    insert_row(
        db,
        "scenes",
        {**previous, "scene_revision_id": revision, "parent_revision_id": base},
    )
    db.execute(
        """INSERT INTO scene_entities SELECT project_id,%s,entity_id,version_id,ordinal FROM scene_entities
                  WHERE project_id=%s AND scene_revision_id=%s""",
        (revision, project, base),
    )
    if source:
        undo.restore_manifest(db, project, revision, source, changed)
    else:
        editing.persist_edits(db, project, revision, changed)
    context = read_one(
        db, "contexts", "review_context_id", project, change["base_review_context_id"]
    )
    context.update(scene_revision_id=revision, review_context_id=str(uuid4()))
    insert_row(db, "contexts", context)
    candidate = scene(db, project, revision)
    result = checked(
        "ChangePreview",
        {
            "preview_id": str(uuid4()),
            "change_set_id": change_id,
            "base_review_context_id": change["base_review_context_id"],
            "candidate_scene_revision_id": revision,
            "candidate_review_context_id": context["review_context_id"],
            "candidate_sha256": candidate_hash(context, candidate),
            "payload_sha256": digest(change),
            "changed_entity_ids": list(changed),
            "blocking_errors": [],
            "warnings": [],
            "preview_check_run_id": None,
            "local_findings": spatial_rules.quick_findings(
                db, project, context, candidate, changed
            ),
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


def apply(
    db, project, actor, branch_id, change_id, etag, body, *, field_decision_id=None
):
    from .field_decisions import require_apply_path
    from .proposal_jobs import check_change

    require_apply_path(db, project, change_id, field_decision_id)
    branch = read_one(db, "branches", "branch_id", project, branch_id)
    if not etag:
        raise Problem(428, "ETAG_REQUIRED", "Send the ETag of the branch you reviewed.")
    if etag != '"{}"'.format(branch["branch_version"]):
        raise Problem(
            412,
            "ETAG_MISMATCH",
            "Another edit changed the branch. Reload the current scene.",
        )
    checked("ApplyRequest", body)
    change = read_one(db, "change_sets", "change_set_id", project, change_id)[
        "document"
    ]
    if change["origin"] == "tree_review":
        raise Problem(409, "TREE_WORKFLOW", "조경 검토에서 이동안을 확인하세요.")
    if change["origin"] == "generation":
        from .generation_decisions import reviewed_preview

        reviewed = reviewed_preview(db, project, actor, change)
        if reviewed["preview_id"] != body["preview_id"]:
            raise Problem(
                409, "STALE_PREVIEW", "Apply the exact evaluated alternative."
            )
    if (
        change["branch_id"] != branch_id
        or body["base_review_context_id"] != branch["active_review_context_id"]
    ):
        raise Problem(409, "CONTEXT_CONFLICT", "Base context or branch does not match.")
    current_base(db, project, change)
    check_change(db, project, actor, change)
    inverse = change["origin"] == "undo"
    if inverse:
        undo.original_for(db, project, change, actor)
    editing.edit(db, project, change, inverse=inverse)
    proposed = read_one(db, "previews", "preview_id", project, body["preview_id"])[
        "document"
    ]
    context = read_one(
        db,
        "contexts",
        "review_context_id",
        project,
        proposed["candidate_review_context_id"],
    )
    candidate = scene(db, project, context["scene_revision_id"])
    if (
        proposed["change_set_id"] != change_id
        or proposed["base_review_context_id"] != body["base_review_context_id"]
        or body["payload_sha256"] != proposed["payload_sha256"]
        or body["payload_sha256"] != digest(change)
        or body["candidate_sha256"] != proposed["candidate_sha256"]
        or body["candidate_sha256"] != candidate_hash(context, candidate)
    ):
        raise Problem(
            409, "STALE_PREVIEW", "The reviewed preview does not match this command."
        )
    if not inverse:
        footprints.check_reviewed_dimensions(db, project, change, candidate)
    if body["acknowledged_finding_ids"]:
        raise Problem(
            422, "INVALID_REFERENCE", "No findings were produced for this preview."
        )
    return commit_preview(db, project, actor, branch, change_id, context)


def commit_preview(db, project, actor, branch, change_id, context):
    from .site_lineage import inherit

    branch_id = branch["branch_id"]
    revision, context_id = context["scene_revision_id"], context["review_context_id"]
    advanced = db.execute(
        """UPDATE branches SET head_revision_id=%s, active_review_context_id=%s, branch_version=branch_version+1
        WHERE project_id=%s AND branch_id=%s AND branch_version=%s RETURNING branch_version""",
        (revision, context_id, project, branch_id, branch["branch_version"]),
    ).fetchone()
    if not advanced:
        raise Problem(412, "ETAG_MISMATCH", "Another edit changed the branch.")
    inherit(
        db,
        project,
        (branch_id, branch["active_review_context_id"]),
        (branch_id, context_id),
    )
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
