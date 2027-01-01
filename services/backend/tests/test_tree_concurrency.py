"""The same CAD approval must be identifiable by every editor after reopening."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from services.backend.tests.test_collaboration_exports import ok
from services.backend.tests.test_export_detail_lifecycle import (
    bind_drawings,
    site,  # noqa: F401
)
from services.backend.tests.test_import_flow import branch_info
from services.backend.tests.test_projects import write
from services.backend.tests.test_study_branches import fork


def test_editors_reopen_one_applied_tree_receipt(client, site):  # noqa: F811
    project, _, _ = site
    owner, other = "local-editor", "local-reviewer"
    ok(write(client, "PUT", project + "/members/" + other, {"role": "editor"}))
    binding = bind_drawings(client, project)
    context, tag = branch_info(client, project)
    revision = context["scene_revision_id"]
    sibling = fork(client, project, context["review_context_id"]).json()["branch_id"]

    def reopen(actor, scene, branch="branch_main"):
        return ok(
            client.get(
                f"{project}/scenes/{scene}/landscape",
                params={
                    **binding,
                    **({"branch_id": branch} if branch else {}),
                    **(
                        {"review_context_id": context["review_context_id"]}
                        if scene == revision
                        else {}
                    ),
                },
                headers={"Authorization": "Bearer " + actor},
            )
        )

    data = reopen(owner, revision)
    (tree,) = data["layers"]["trees"]
    path = f"{project}/scenes/{revision}/tree-moves"
    body = {
        "action": "preview",
        "reason": "check separation",
        "preview_sha256": None,
        "move": {
            "branch_id": "branch_main",
            "base_review_context_id": context["review_context_id"],
            "base_scene_revision_id": revision,
            "calibration_id": data["calibration_id"],
            "drawing_ids": [x["source_version_id"] for x in data["drawings"]],
            "path": tree["path"],
            "label": "alternative",
            "delta_m": [1, 0],
            "light": {"mode": "fixed", "azimuth_deg": 0, "elevation_deg": 32},
            "days": [],
            "inverse_of": None,
        },
    }
    preview = ok(write(client, "POST", path, body))["review"]
    body.update(action="apply", preview_sha256=preview["preview_sha256"])
    held = ok(write(client, "POST", path, {**body, "action": "hold"}, etag=tag))
    assert not held["receipt"] and not reopen(other, revision).get("tree_receipts")

    # A key is scoped to an actor. Even with the same key and the same body,
    # the losing editor must never receive another editor's acknowledgement.
    key = str(uuid4())
    start = Barrier(2, timeout=10)

    def apply(actor):
        start.wait()
        return write(client, "POST", path, body, actor=actor, key=key, etag=tag)

    actors = (owner, other)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(apply, actors))
    assert sorted(r.status_code for r in responses) == [200, 409]
    index = next(i for i, r in enumerate(responses) if r.status_code == 200)
    result = responses[index].json()
    assert responses[1 - index].json()["code"] == "CONTEXT_CONFLICT"
    winner = actors[index]
    assert result["decision"]["actor"] == winner
    assert ok(write(client, "POST", path, body, winner, key, tag)) == result
    rejected = write(client, "POST", path, {**body, "reason": "other"}, winner, key, tag)
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"

    after, _ = branch_info(client, project)
    assert after["scene_revision_id"] == result["receipt"]["scene_revision_id"]
    inherited = fork(client, project, after["review_context_id"]).json()["branch_id"]
    for actor in actors:
        current = reopen(actor, after["scene_revision_id"])
        assert current["tree_moves"] == [held["decision"], result["decision"]]
        assert current.get("tree_receipts") == [result["receipt"]]
        assert current["layers"]["trees"][0]["xy"] == preview["target_xy"]
        assert not reopen(actor, revision, sibling).get("tree_receipts")
        # The shared, read-only URL omits the branch. It can show the applied
        # receipt, but no sibling desk's held review or inapplicable receipt.
        for branch in (inherited, None):
            archived = reopen(actor, after["scene_revision_id"], branch)
            assert archived["tree_moves"] == [result["decision"]]
            assert archived.get("tree_receipts") == [result["receipt"]]
