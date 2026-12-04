"""Verify the two immutable candidate versions behind an imported object update."""

from .store import Problem, read_one


def placed_candidate(db, project, revision, entity):
    if entity["locked"]:
        raise Problem(422, "LOCKED_ENTITY", "Unlock the placed object before updating it.")
    # Applied import events establish provenance for old add commands as well as
    # updates. A manual command creates another version, even if its author copied
    # the import's evidence IDs. A completed undo restores the exact original version.
    row = db.execute(
        """
        SELECT i.document FROM scene_entities current
        JOIN scene_entities placed USING (project_id,entity_id,version_id)
        JOIN contexts x ON x.project_id=placed.project_id AND x.scene_revision_id=placed.scene_revision_id
        JOIN events ev ON ev.project_id=x.project_id AND ev.review_context_id=x.review_context_id
        JOIN change_sets c ON c.project_id=ev.project_id AND c.change_set_id=ev.change_set_id
        CROSS JOIN LATERAL jsonb_array_elements(c.document->'commands') cmd
        JOIN evidence e ON e.project_id=c.project_id AND e.id=cmd#>>'{entity,evidence_ids,0}'
        JOIN import_candidates i ON i.project_id=e.project_id AND i.id=e.document->>'candidate_id'
            AND i.result_id=e.document->>'import_result_id'
        WHERE current.project_id=%s AND current.scene_revision_id=%s AND current.entity_id=%s
          AND c.document->>'origin'='import' AND cmd#>>'{entity,entity_id}'=current.entity_id
          AND i.document#>>'{entity,entity_id}'=current.entity_id
        LIMIT 1
        """,
        (project, revision, entity["entity_id"]),
    ).fetchone()
    if not row:
        raise Problem(
            409,
            "SOURCE_ELEMENT_EDIT_CONFLICT",
            "The current object has manual changes or no applied import baseline.",
        )
    return row["document"]


def verify_update(db, project, change, command, current, inverse):
    if change["origin"] != "import" and not inverse:
        raise Problem(
            422, "UNSUPPORTED_COMMAND", "Only reviewed import and undo may update a source element."
        )
    prior = placed_candidate(db, project, change["base_scene_revision_id"], current)
    if command["previous_candidate_id"] != prior["candidate_id"]:
        raise Problem(409, "SOURCE_ELEMENT_EDIT_CONFLICT", "The placed import version changed.")
    if command["candidate_id"] == prior["candidate_id"]:
        raise Problem(
            409, "SOURCE_ELEMENT_EXISTS", "This exact source candidate is already placed."
        )
    next_version = read_one(db, "import_candidates", "id", project, command["candidate_id"])[
        "document"
    ]
    accepted = next_version["entity"]
    if (
        not accepted
        or accepted["entity_id"] != current["entity_id"]
        or next_version["feature"]["key"] != prior["feature"]["key"]
    ):
        raise Problem(
            422, "INVALID_SELECTION", "The candidates refer to different source elements."
        )
    if inverse:
        # Undo restores a PostGIS snapshot. ST_AsGeoJSON may round original source
        # coordinates. restore_manifest independently checks its complete historic geometry.
        accepted = {**accepted, "geometry": command["entity"]["geometry"]}
    if command["entity"] != accepted:
        raise Problem(
            422, "INVALID_SELECTION", "The proposed object differs from its stored candidate."
        )
