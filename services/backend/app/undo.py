"""Build typed inverse proposals from durable receipts and their two immutable manifests."""

from uuid import uuid4

from . import editing
from .store import Problem, checked, insert_row, read_one, scene


def eligible(db, project, branch, actor, receipt_id=None):
    # Scope results to applied edits and reviewed imports by this actor. Abandoned previews and
    # uncommitted undo proposals do not consume the original receipt.
    return db.execute(
        """
        SELECT r.response, c.document FROM command_receipts r
          JOIN change_sets c ON c.project_id=r.project_id AND c.change_set_id=r.response->>'change_set_id'
          JOIN events e ON e.project_id=c.project_id AND e.change_set_id=c.change_set_id
         WHERE r.project_id=%s AND c.branch_id=%s AND r.actor=%s AND r.operation='apply_change_set'
           AND c.document->>'origin' IN ('manual','import','ai_proposal','generation','merge')
           AND (%s::text IS NULL OR r.response->>'receipt_id'=%s)
           AND NOT EXISTS (
               SELECT 1 FROM undo_proposals u JOIN events applied USING(project_id,change_set_id)
                WHERE u.project_id=c.project_id AND u.target_change_set_id=c.change_set_id)
         ORDER BY e.sequence DESC LIMIT 1
    """,
        (project, branch, actor, receipt_id, receipt_id),
    ).fetchone()


def latest(db, project, branch_id, actor):
    read_one(db, "branches", "branch_id", project, branch_id)
    row = eligible(db, project, branch_id, actor)
    return {"receipt": row["response"] if row else None}


def manifest(db, project, revision):
    rows = db.execute(
        "SELECT entity_id,version_id FROM scene_entities WHERE project_id=%s AND scene_revision_id=%s ORDER BY ordinal",
        (project, revision),
    )
    return {row["entity_id"]: row["version_id"] for row in rows}


def source_for_inverse(db, project, branch, receipt, original):
    if branch["active_review_context_id"] != receipt["review_context_id"]:
        active = read_one(
            db, "contexts", "review_context_id", project, branch["active_review_context_id"]
        )
        historical = read_one(
            db, "contexts", "review_context_id", project, receipt["review_context_id"]
        )
        if any(active[k] != historical[k] for k in historical if k.endswith("_version_id")):
            raise Problem(409, "UNDO_CONFLICT", "Review inputs changed since the original edit.")
    target_ids = list(dict.fromkeys(editing.target_id(c) for c in original["commands"]))
    applied = manifest(db, project, receipt["scene_revision_id"])
    current = manifest(db, project, branch["head_revision_id"])
    if any(applied.get(target) != current.get(target) for target in target_ids):
        raise Problem(409, "UNDO_CONFLICT", "A target was edited after this receipt.")
    return target_ids


def inverse_commands(targets, before, after, original_commands):
    updates = {
        editing.target_id(command): command
        for command in original_commands
        if command["type"] == "update_imported_entity"
    }
    result = []
    for target in reversed(targets):
        old, new = before.get(target), after.get(target)
        if old == new:
            continue
        if update := updates.get(target):
            result.append(
                {
                    "type": "update_imported_entity",
                    "previous_candidate_id": update["candidate_id"],
                    "candidate_id": update["previous_candidate_id"],
                    "entity": old,
                    "requirement_ids": [],
                }
            )
            continue
        common = {"entity_id": target, "requirement_ids": []}
        # Replacing a property added by the original command requires removing its
        # key. The contract can express exact restoration as delete + add in one batch.
        removed_keys = (
            old
            and new
            and ({p["key"] for p in new["properties"]} - {p["key"] for p in old["properties"]})
        )
        if new and new["locked"]:
            result.append(
                {
                    **common,
                    "type": "set_lock",
                    "locked": False,
                    "reason": "Restore previous object state",
                }
            )
        if not old or removed_keys:
            result.append(
                {
                    **common,
                    "type": "delete_entity",
                    "reason": "Undo placement or restore exact attributes",
                }
            )
        if old and (not new or removed_keys):
            result.append({"type": "add_entity", "entity": old, "requirement_ids": []})
        elif old and new:
            if old.get("height_zones") != new.get("height_zones"):
                previous = old["height_zones"]
                result.append({
                    **common,
                    "type": "set_height_zones",
                    "review_hash": new["height_zones"]["review_hash"],
                    "offsets_m": {b["boundary_id"]: b["offset_m"] for b in previous["boundaries"]},
                    "floor_heights_m": {z["zone_id"]: z["floor_height_m"] for z in previous["zones"]},
                })
            if old["geometry"] != new["geometry"]:
                result.append({**common, "type": "replace_geometry", "geometry": old["geometry"]})
            current_props = {p["key"]: p for p in new["properties"]}
            for prop in old["properties"]:
                if prop != current_props.get(prop["key"]):
                    result.append({**common, "type": "set_property", "property": prop})
            if old["locked"]:
                result.append(
                    {
                        **common,
                        "type": "set_lock",
                        "locked": True,
                        "reason": "Restore previous lock",
                    }
                )
    if not result:
        raise Problem(409, "UNDO_CONFLICT", "The recorded edit has no reversible changes.")
    return result


def propose(db, project, branch_id, actor, body):
    from .commands import store_change

    checked("UndoRequest", body)
    branch = read_one(db, "branches", "branch_id", project, branch_id)
    if branch["active_review_context_id"] != body["base_review_context_id"]:
        raise Problem(
            409, "CONTEXT_CONFLICT", "The branch changed. Refresh before requesting undo."
        )
    row = eligible(db, project, branch_id, actor, body["receipt_id"])
    if not row:
        raise Problem(409, "UNDO_CONFLICT", "No eligible receipt for this actor and branch.")
    receipt, original = row["response"], row["document"]
    targets = source_for_inverse(db, project, branch, receipt, original)

    def objects(revision):
        return {e["entity_id"]: e for e in scene(db, project, revision)["entities"]}

    before, after = (
        objects(original["base_scene_revision_id"]),
        objects(receipt["scene_revision_id"]),
    )
    change = checked(
        "ChangeSet",
        {
            "change_set_id": str(uuid4()),
            "branch_id": branch_id,
            "project_id": project,
            "origin": "undo",
            "base_scene_revision_id": branch["head_revision_id"],
            "base_review_context_id": branch["active_review_context_id"],
            "reason": "Undo receipt " + receipt["receipt_id"],
            "evidence_ids": [],
            "commands": inverse_commands(targets, before, after, original["commands"]),
        },
    )
    store_change(db, project, change)
    insert_row(
        db,
        "undo_proposals",
        {
            "project_id": project,
            "change_set_id": change["change_set_id"],
            "target_change_set_id": original["change_set_id"],
            "actor": actor,
        },
    )
    return change


def original_for(db, project, change, actor):
    record = read_one(db, "undo_proposals", "change_set_id", project, change["change_set_id"])
    if actor != record["actor"]:
        raise Problem(403, "FORBIDDEN", "This inverse proposal belongs to another editor.")
    original = read_one(
        db, "change_sets", "change_set_id", project, record["target_change_set_id"]
    )["document"]
    return original["base_scene_revision_id"]


def restore_manifest(db, project, revision, source, changed):
    old_objects = {e["entity_id"]: e for e in scene(db, project, source)["entities"]}
    if any(entity != old_objects.get(target) for target, entity in changed.items()):
        raise Problem(409, "UNDO_CONFLICT", "The inverse did not reproduce the original object.")
    old = manifest(db, project, source)
    current = manifest(db, project, revision)
    # Retain current order for unrelated edits and restore original IDs in their
    # original relative positions, even if a later append reused a vacant ordinal.
    restored = {target for target in changed if target in old and target not in current}
    order = [target for target in current if target not in changed or target in old]
    previous = None
    for target in old:
        if target in restored:
            index = order.index(previous) + 1 if previous else 0
            order.insert(index, target)
        if target in current or target in restored:
            previous = target
    db.execute(
        "DELETE FROM scene_entities WHERE project_id=%s AND scene_revision_id=%s",
        (project, revision),
    )
    with db.cursor() as cur:
        cur.executemany(
            "INSERT INTO scene_entities VALUES (%s,%s,%s,%s,%s)",
            [
                (project, revision, key, old[key] if key in changed else current[key], ordinal)
                for ordinal, key in enumerate(order)
            ],
        )
    editing.check_bounds(db, project, revision)
