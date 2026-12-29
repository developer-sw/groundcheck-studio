"""Revision isolation for reviewed CAD tree moves."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from services.backend.app import commands, site_review
from services.backend.app.store import Problem
from services.backend.app.tree_moves import offset
from services.backend.tests.test_collaboration_exports import drain
from services.backend.tests.test_export_detail_lifecycle import (
    bind_drawings,
    download,
    request_for,
    run,
    site,  # noqa: F401
)
from services.backend.tests.test_import_flow import branch_info
from services.backend.tests.test_projects import write
from services.backend.tests.test_study_branches import fork


def test_move_never_mutates_cached_cad_or_changes_comparison_paths():
    raw = {"trees": [{"path": "A/B", "xy": [2, 3], "match_xy": [2, 3]}]}
    moves = {"A/B": {"target_xy": [5, 6], "id": "accepted"}}
    changed = site_review.positioned(raw, moves)
    assert changed["trees"][0]["xy"] == [5, 6]
    assert changed["trees"][0]["match_xy"] == [2, 3]
    assert changed["trees"][0]["source_xy"] == [2, 3]
    assert site_review.positioned(raw, {}) is raw
    assert raw["trees"][0]["xy"] == [2, 3]


def test_rotated_delta_does_not_apply_mm_scale_twice():
    assert offset([0, -0.001, 13, 0.001, 0, 5, 0, 0, 1], [2, 3]) == pytest.approx(
        [-3, 2]
    )


def test_tree_decision_lineage(client, site, monkeypatch):  # noqa: F811
    p, _, _ = site
    binding = bind_drawings(client, p)
    ctx, etag = branch_info(client, p)

    def url(c):
        return p + "/scenes/" + c["scene_revision_id"]

    def layer(c, branch=None):
        params = {
            **binding,
            "review_context_id": c["review_context_id"],
            **({"branch_id": branch} if branch else {}),
        }
        response = client.get(url(c) + "/landscape", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    data = layer(ctx)

    def queue_model():
        spec = request_for(client, p)
        spec["detail_glb"]["landscape"] = binding
        return run(client, p, spec)["job_id"]

    first = queue_model()
    (tree,) = data["layers"]["trees"]
    move = {
        "branch_id": "branch_main",
        "base_review_context_id": ctx["review_context_id"],
        "base_scene_revision_id": ctx["scene_revision_id"],
        "calibration_id": data["calibration_id"],
        "drawing_ids": [x["source_version_id"] for x in data["drawings"]],
        "path": tree["path"],
        "label": "test",
        "delta_m": [1, 0],
        "light": {"mode": "fixed", "azimuth_deg": 0, "elevation_deg": 32},
        "days": [],
        "inverse_of": None,
    }

    def request(v, action="preview", sha=None, tag=etag, **kw):
        return write(
            client,
            "POST",
            p + "/scenes/" + v["base_scene_revision_id"] + "/tree-moves",
            {
                "action": action,
                "reason": "synthetic test",
                "move": v,
                "preview_sha256": sha,
            },
            etag=tag,
            **kw,
        )

    def preview(v):
        response = request(v)
        assert response.status_code == 200, response.text
        return response.json()["review"]["preview_sha256"]

    sha = preview(move)
    held = request(move, "hold", sha)
    assert held.status_code == 200, held.text
    assert request(move, "discard", sha).status_code == 200
    assert request(move, "apply", sha, tag=None).status_code == 428
    assert request(move, "apply", sha, tag='"1"').status_code == 412
    assert request(move, "apply", sha, actor="local-viewer").status_code == 403
    assert request({**move, "path": "missing"}).status_code == 422
    assert request({**move, "delta_m": [2, 2]}, "apply", sha).status_code == 409
    blocked = {**move, "delta_m": [-4, 0]}
    assert request(blocked, "apply", preview(blocked)).status_code == 422
    with monkeypatch.context() as patch:

        def fail(*args):
            raise Problem(409, "INTERRUPTED", "fail after preview")

        patch.setattr(commands, "commit_preview", fail)
        assert request(move, "apply", sha).status_code == 409
    assert branch_info(client, p) == (ctx, etag)
    assert len(layer(ctx)["tree_moves"]) == 2
    # Two studies now share a revision. Unpublished decisions belong to
    # their own desk only, including when opening an old, shared scene.
    sibling = fork(client, p, ctx["review_context_id"]).json()["branch_id"]
    assert not layer(ctx, sibling).get("tree_moves")
    assert not layer(ctx).get("tree_moves")
    assert len(layer(ctx, "branch_main")["tree_moves"]) == 2
    trial = {**move, "branch_id": sibling}
    recorded = request(trial, "hold", preview(trial), tag='"1"')
    assert recorded.status_code == 200, recorded.text
    assert layer(ctx, sibling)["tree_moves"] == [recorded.json()["decision"]]
    keys = [str(uuid4()), str(uuid4())]
    with ThreadPoolExecutor(2) as pool:
        responses = list(
            pool.map(lambda key: request(move, "apply", sha, key=key), keys)
        )
    assert sorted(r.status_code for r in responses) == [200, 409], [
        r.text[:350] for r in responses
    ]
    i = next(i for i, r in enumerate(responses) if r.status_code == 200)
    result = responses[i].json()
    stored = client.get(p + "/change-sets/" + result["decision"]["id"])
    assert stored.status_code == 200, stored.text
    assert stored.json()["tree_move"] == result["decision"]
    assert write(client, "POST", p + "/change-sets", stored.json()).status_code == 422
    assert request(move, "apply", sha, key=keys[i]).json() == result
    assert request(move, "discard", sha, key=keys[i]).status_code == 409
    after, tag = branch_info(client, p)
    adopted = layer(after)
    assert adopted["layers"]["trees"][0]["xy"] == [8, 2.5]
    assert layer(ctx)["layers"]["trees"] == [tree]
    assert len(adopted["tree_moves"]) == 3
    child = fork(client, p, after["review_context_id"]).json()["branch_id"]
    inherited = layer(after, child)
    assert inherited["tree_moves"] == [result["decision"]]
    assert inherited["layers"]["trees"] == adopted["layers"]["trees"]
    assert len(layer(after, "branch_main")["tree_moves"]) == 3
    second = queue_model()
    assert first != second
    inv = {
        **move,
        "base_scene_revision_id": after["scene_revision_id"],
        "base_review_context_id": after["review_context_id"],
        "delta_m": [-1, 0],
        "inverse_of": result["decision"]["id"],
    }
    assert request({**inv, "delta_m": [-2, 0]}).status_code == 409
    assert request(inv, "apply", preview(inv), tag=tag).status_code == 200
    assert layer(branch_info(client, p)[0])["layers"]["trees"][0]["xy"] == tree["xy"]
    assert layer(after)["layers"]["trees"][0]["xy"] == [8, 2.5]
    # Both jobs start only *after* the inverse is applied. Retrieve newest first.
    drain()
    positions = []
    for job in (second, first):
        glb, _ = download(client, p, job)
        (node,) = [
            n for n in glb.doc["nodes"] if n.get("extras", {}).get("kind") == "tree"
        ]
        positions.append(node["translation"])
    assert positions[0][0] - positions[1][0] == pytest.approx(1)
    assert positions[0][1:] == positions[1][1:]
