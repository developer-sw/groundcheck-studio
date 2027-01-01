"""Verify the two immutable candidate versions behind an imported object update."""

from .store import Problem, read_one


def same_building(db, project, current, candidate):
    """Skip an unchanged source projection, including any manual height entered afterwards."""
    proposed = candidate["entity"]
    if (
        proposed.get("cad_class") != "building"
        or current.get("cad_class") != "building"
        or not current["evidence_ids"]
    ):
        return False
    row = db.execute(
        """SELECT old.document FROM evidence e
           JOIN import_candidates old ON old.project_id=e.project_id
             AND old.id=e.document->>'candidate_id'
           JOIN import_results a ON a.project_id=old.project_id AND a.id=old.result_id
           JOIN import_results b ON b.project_id=old.project_id AND b.id=%s
           WHERE e.project_id=%s AND e.id=%s
             AND a.document->>'source_version_id'=b.document->>'source_version_id'
             AND (a.document->>'calibration_version_id')
                 IS NOT DISTINCT FROM (b.document->>'calibration_version_id')""",
        (candidate["import_result_id"], project, current["evidence_ids"][0]),
    ).fetchone()
    if not row or not row["document"]["entity"]:
        return False
    prior = row["document"]["entity"]
    # Anchor UUIDs depend on the job. Compare the original locators and
    # property evidence instead of rewriting every building on a new mapping.
    ids = set(prior["evidence_ids"] + proposed["evidence_ids"])
    locators = {
        r["id"]: (r["source_version_id"], r["locator"])
        for r in db.execute(
            """SELECT id,source_version_id,document->>'locator' AS locator FROM evidence
               WHERE project_id=%s AND id=ANY(%s)""",
            (project, list(ids)),
        )
    }

    def normalize(record):
        return {**record, "evidence_ids": [locators[eid] for eid in record["evidence_ids"]]}

    def projection(entity):
        projected = {**normalize(entity), "properties": [normalize(p) for p in entity["properties"]]}
        if model := entity.get("height_zones"):
            # The basis hash binds source edition, insert path, labels and linework
            # independently of job IDs. Compare all adopted geometry and assumptions
            # as well; a different offset or height is a real source revision.
            projected["height_zones"] = {
                **{k: v for k, v in model.items() if k not in {"proposal", "review_hash"}},
                "basis_hash": model["proposal"]["basis_hash"],
                "zones": [normalize(z) for z in model["zones"]],
            }
        return projected

    return projection(prior) == projection(proposed)


def undo_removed_building(db, project, change, entity):
    """Only undo of this source's add can release its ID. A normal deletion cannot."""
    if change["origin"] != "import" or entity.get("cad_class") != "building":
        return False
    return db.execute(
        """WITH RECURSIVE ancestry(id,child,depth) AS (
             SELECT %s::text,NULL::text,0
             UNION ALL
             SELECT s.parent_revision_id,a.id,a.depth+1 FROM ancestry a
             JOIN scenes s ON s.scene_revision_id=a.id AND s.project_id=%s
             WHERE s.parent_revision_id IS NOT NULL
           ), removed AS (
             SELECT child FROM ancestry a JOIN scene_entities se
               ON se.scene_revision_id=a.id AND se.project_id=%s AND se.entity_id=%s
             ORDER BY depth LIMIT 1
           )
           SELECT 1 FROM removed d
           JOIN contexts x ON x.scene_revision_id=d.child AND x.project_id=%s
           JOIN events ev ON ev.project_id=x.project_id AND ev.review_context_id=x.review_context_id
           JOIN undo_proposals u ON u.project_id=ev.project_id AND u.change_set_id=ev.change_set_id
           JOIN change_sets c ON c.project_id=u.project_id AND c.change_set_id=u.target_change_set_id
           CROSS JOIN LATERAL jsonb_array_elements(c.document->'commands') cmd
           JOIN evidence src ON src.project_id=c.project_id AND src.id=cmd#>>'{entity,evidence_ids,0}'
           JOIN evidence dst ON dst.project_id=src.project_id AND dst.id=%s
           WHERE c.branch_id=%s AND c.document->>'origin'='import' AND cmd->>'type'='add_entity'
             AND cmd#>>'{entity,entity_id}'=%s AND cmd#>>'{entity,cad_class}'='building'
             AND src.source_version_id=dst.source_version_id
             AND src.document->>'locator'=dst.document->>'locator' LIMIT 1""",
        (
            change["base_scene_revision_id"], project, project, entity["entity_id"], project,
            entity["evidence_ids"][0], change["branch_id"], entity["entity_id"],
        ),
    ).fetchone() is not None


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
