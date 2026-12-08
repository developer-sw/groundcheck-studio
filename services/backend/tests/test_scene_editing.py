"""Round-trip edits and inverse proposals through the normal HTTP and PostGIS paths."""

from copy import deepcopy
from uuid import uuid4

from services.backend.app.store import connect
from services.backend.tests.test_scene_flow import (
    BRANCH,
    BUNDLE,
    CHANGES,
    EXAMPLE,
    P,
    post,
)

UNDO = BRANCH + "/undo-proposals"


def test_archive_carries_original_and_parent_review_contexts(client):
    original = client.get(BRANCH).json()["active_review_context_id"]
    move = command("translate_entity", "tree_001", delta_m=[1, 0, 0])
    first = commit(client, draft(client, [move]))
    second = commit(client, draft(client, [move]))
    for receipt, parent in [(first, original), (second, first["review_context_id"])]:
        archived = client.get(P + "/scenes/" + receipt["scene_revision_id"])
        assert archived.headers.get("X-Scene-Review-Context") == receipt["review_context_id"]
        assert archived.headers.get("X-Parent-Review-Context") == parent
        parent_context = client.get(P + "/contexts/" + parent).json()
        assert parent_context["scene_revision_id"] == archived.json()["parent_revision_id"]


def scene_now(client):
    revision = client.get(BRANCH).json()["head_revision_id"]
    return client.get(P + "/scenes/" + revision).json()["entities"]


def draft(client, operations, **overrides):
    branch = client.get(BRANCH).json()
    change = {
        **EXAMPLE,
        "change_set_id": str(uuid4()),
        "commands": operations,
        "base_scene_revision_id": branch["head_revision_id"],
        "base_review_context_id": branch["active_review_context_id"],
        **overrides,
    }
    return post(client, CHANGES, change)


def commit(client, response):
    assert response.status_code == 201, response.text
    change_id = response.json()["change_set_id"]
    result = post(client, f"{CHANGES}/{change_id}/preview")
    assert result.status_code == 200, result.text
    preview = result.json()
    body = {
        k: preview[k]
        for k in ("preview_id", "payload_sha256", "candidate_sha256", "base_review_context_id")
    }
    result = post(
        client,
        f"{BRANCH}/change-sets/{change_id}/apply",
        {**body, "acknowledged_finding_ids": []},
        **{"If-Match": client.get(BRANCH).headers["etag"]},
    )
    assert result.status_code == 200, result.text
    return result.json()


def propose(client, receipt):
    return post(
        client,
        UNDO,
        {
            "receipt_id": receipt["receipt_id"],
            "base_review_context_id": client.get(BRANCH).json()["active_review_context_id"],
        },
    )


def command(op, entity_id, **fields):
    return {"type": op, "entity_id": entity_id, "requirement_ids": [], **fields}


def tree(entity_id):
    return {**deepcopy(BUNDLE["scene"]["entities"][7]), "entity_id": entity_id}


def add(entity):
    return {"type": "add_entity", "entity": entity, "requirement_ids": []}


def test_batch_and_exact_undo(client):
    before = scene_now(client)
    move = command("translate_entity", "planted", delta_m=[2, 3, 0])
    rotate = command(
        "replace_geometry",
        "route_main",
        geometry={"type": "polyline", "coordinates": [[50, 8], [50, 65], [30, 65]]},
    )
    prop = {
        "key": "rotation_deg",
        "unit": "deg",
        "value": 30,
        "state": "assumed",
        "evidence_ids": [],
    }
    ops = [
        add(tree("planted")),
        move,
        rotate,
        command("set_property", "tree_001", property=prop),
        command("delete_entity", "tree_008", reason="Adjust spacing"),
        command("set_lock", "tree_001", locked=True, reason="Reviewed position"),
    ]
    saved = commit(client, draft(client, ops))
    latest = client.get(BRANCH + "/receipts/latest").json()["receipt"]
    assert latest == saved
    after = {e["entity_id"]: e for e in scene_now(client)}
    assert after["planted"]["geometry"]["coordinates"] == [32, 33]
    assert after["tree_001"]["properties"][-1] == prop and after["tree_001"]["locked"]
    assert after["route_main"]["geometry"] == rotate["geometry"] and "tree_008" not in after
    assert draft(client, [add(tree("tree_008"))]).json()["code"] == "ENTITY_ID_CONFLICT"
    assert draft(client, [move], origin="undo").status_code == 422
    # An unrelated later addition remains, even when the restored entity occupied the last slot.
    later = commit(client, draft(client, [add(tree("later"))]))
    inverse = propose(client, saved)
    assert inverse.json()["origin"] == "undo"
    restored = commit(client, inverse)
    assert restored["scene_revision_id"] not in (
        saved["scene_revision_id"],
        later["scene_revision_id"],
    )
    assert scene_now(client) == before + [tree("later")]
    assert propose(client, saved).status_code == 409
    commit(client, propose(client, later))
    assert scene_now(client) == before
    assert client.get(BRANCH + "/receipts/latest").json() == {"receipt": None}


def test_atomic_rejections_and_undo_conflicts(client):
    original = scene_now(client)
    move = command("translate_entity", "tree_001", delta_m=[1, 0, 0])
    prop = {
        "key": "canopy_radius_m",
        "value": None,
        "unit": "m",
        "state": "unknown",
        "evidence_ids": [],
    }
    for invalid in (
        {**prop, "unit": "mm"},
        {**prop, "value": 0},
        {**prop, "state": "known"},
        {**prop, "key": "unknown_key"},
        {**prop, "evidence_ids": ["foreign"]},
    ):
        assert (
            draft(client, [move, command("set_property", "tree_001", property=invalid)]).status_code
            == 422
        )
    assert (
        draft(client, [move, command("set_lock", "tree_001", locked=True, reason=" ")]).status_code
        == 422
    )
    assert draft(client, [add({**tree("bad"), "catalog_item_id": "foreign"})]).status_code == 422
    assert (
        draft(client, [move, command("delete_entity", "site_001", reason="test")]).json()["code"]
        == "LOCKED_ENTITY"
    )
    bow_tie = {"type": "polygon", "rings": [[[80, 40], [85, 45], [80, 45], [85, 40], [80, 40]]]}
    bad = draft(client, [move, command("replace_geometry", "playground_001", geometry=bow_tie)])
    failure = post(client, f"{CHANGES}/{bad.json()['change_set_id']}/preview")
    assert failure.status_code == 422 and failure.json()["code"] == "INVALID_GEOMETRY"
    assert scene_now(client) == original
    with connect() as db:
        assert db.execute("SELECT count(*) AS n FROM scenes").fetchone()["n"] == 1

    first = commit(client, draft(client, [move]))
    next_edit = commit(client, draft(client, [command("set_property", "tree_001", property=prop)]))
    assert propose(client, first).json()["code"] == "UNDO_CONFLICT"
    deleted = commit(client, draft(client, [command("delete_entity", "tree_001", reason="Review")]))
    assert propose(client, next_edit).json()["code"] == "UNDO_CONFLICT"
    commit(client, propose(client, deleted))
    assert client.get(BRANCH + "/receipts/latest").json()["receipt"] == next_edit
    commit(client, propose(client, next_edit))
    # Exact version restoration allows walking the undo history safely.
    commit(client, propose(client, first))
    assert scene_now(client) == original


def test_undo_is_actor_and_catalog_scoped(client):
    op = command("delete_entity", "tree_001", reason="Move to later phase")
    receipt = commit(client, draft(client, [op]))
    body = {
        "receipt_id": receipt["receipt_id"],
        "base_review_context_id": receipt["review_context_id"],
    }
    with connect() as db:
        db.execute("UPDATE memberships SET role='editor' WHERE user_id='local-viewer'")
    assert (
        post(client, UNDO, body, Authorization="Bearer local-viewer").json()["code"]
        == "UNDO_CONFLICT"
    )
    prepared = propose(client, receipt).json()
    assert (
        post(
            client,
            f"{CHANGES}/{prepared['change_set_id']}/preview",
            Authorization="Bearer local-viewer",
        ).status_code
        == 403
    )
    catalog = {**BUNDLE["catalog"], "catalog_version_id": str(uuid4())}
    assert post(client, P + "/catalogs", catalog).status_code == 201
    branch = client.get(BRANCH)
    context = client.get(P + "/contexts/" + branch.json()["active_review_context_id"]).json()
    update = {
        k: v for k, v in context.items() if k.endswith("_version_id") or k == "scene_revision_id"
    }
    update["catalog_version_id"] = catalog["catalog_version_id"]
    update["base_review_context_id"] = context["review_context_id"]
    changed = client.put(
        BRANCH + "/context",
        json=update,
        headers={"Idempotency-Key": str(uuid4()), "If-Match": branch.headers["etag"]},
    )
    assert changed.status_code == 200, changed.text
    assert propose(client, receipt).json()["code"] == "UNDO_CONFLICT"
    assert (
        post(client, f"{CHANGES}/{prepared['change_set_id']}/preview").json()["code"]
        == "CONTEXT_CONFLICT"
    )
