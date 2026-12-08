"""Branch selection, frozen business basis and independent alternative application."""

from math import dist
from uuid import uuid4

import pytest

from services.backend.tests import test_facility_footprints as footprint
from services.backend.tests.test_generation_jobs import inputs, ok, run, start
from services.backend.tests.test_projects import DEMO, write


def fork(client, path, ctx, **options):
    return write(
        client,
        "POST",
        path + "/branches",
        {"name": "선택한 기준의 시험안", "from_review_context_id": ctx, **options},
    )


def test_study_apply_is_independent_of_saved_and_evaluated_parents(client):
    body, etag = inputs(client, updated=True)
    branches = DEMO + "/branches"
    original = ok(client.get(branches + "/branch_main"))
    assert "is_evaluated" not in original
    first = run(client, start(client, body, etag))
    item = first["alternatives"][0]
    cid = item["preview"]["candidate_review_context_id"]
    frozen = ok(client.get(branches + "/" + item["alternative_id"]))
    assert frozen["is_evaluated"]
    name = "검수한 후보의 별도 편집안"
    key = str(uuid4())
    request = {
        "name": name,
        "from_review_context_id": cid,
        "from_branch_id": item["alternative_id"],
        "from_branch_version": 1,
    }
    draft = ok(write(client, "POST", branches, request, key=key), 201)
    assert draft == ok(write(client, "POST", branches, request, key=key), 201)
    assert not draft["is_evaluated"] and draft["branch_id"] != frozen["branch_id"]
    assert (draft["head_revision_id"], draft["active_review_context_id"]) == (
        frozen["head_revision_id"],
        cid,
    )
    page = ok(client.get(branches, params={"limit": 2}))
    assert [b["branch_id"] for b in page["items"]] == [
        "branch_main",
        draft["branch_id"],
    ]
    assert all(
        b["is_evaluated"]
        for b in ok(client.get(branches, params={"cursor": page["next_cursor"]}))[
            "items"
        ]
    )
    second = run(
        client,
        start(
            client,
            {
                **body,
                "review_context_id": cid,
                "branch_id": draft["branch_id"],
                "requested_count": 1,
            },
            '"1"',
        ),
    )
    alt = second["alternatives"][0]
    proof = {
        k: alt["preview"][k]
        for k in (
            "preview_id",
            "base_review_context_id",
            "candidate_sha256",
            "payload_sha256",
        )
    }
    receipt = ok(
        write(
            client,
            "POST",
            branches
            + "/"
            + draft["branch_id"]
            + "/change-sets/"
            + alt["change_set_id"]
            + "/apply",
            {**proof, "acknowledged_finding_ids": []},
            etag='"1"',
        )
    )
    assert (
        ok(client.get(branches + "/" + draft["branch_id"]))["head_revision_id"]
        == receipt["scene_revision_id"]
    )
    assert ok(client.get(branches + "/branch_main")) == original
    assert ok(client.get(branches + "/" + item["alternative_id"])) == frozen
    assert (
        write(client, "POST", branches, request, actor="local-viewer").status_code
        == 403
    )
    assert fork(client, DEMO, "foreign-context").status_code == 404
    assert fork(client, DEMO, cid, from_branch_id="branch_main").status_code == 422
    assert fork(client, DEMO, cid, from_branch_version=1).status_code == 422
    assert (
        fork(
            client,
            DEMO,
            cid,
            from_branch_id=item["alternative_id"],
            from_branch_version=2,
        ).status_code
        == 412
    )


def test_failed_alternative_and_unapplied_manual_preview_cannot_seed_study(client):
    body, etag = inputs(client, updated=True)
    run_id = start(client, {**body, "requested_count": 1}, etag)
    result = run(client, run_id)
    item = result["alternatives"][0]
    commands = [
        {**cmd, "property": {**cmd["property"], "value": 1.2}}
        for cmd in item["commands"]
        if cmd["type"] == "set_property"
    ]
    assert commands
    revised = ok(
        write(
            client,
            "POST",
            DEMO
            + "/generations/"
            + run_id
            + "/alternatives/"
            + item["alternative_id"]
            + "/revisions",
            {"commands": commands},
            etag=etag,
        ),
        201,
    )["alternatives"][-1]
    assert revised["constraint_status"] == "violated"
    failed = fork(
        client,
        DEMO,
        revised["preview"]["candidate_review_context_id"],
        from_branch_id=revised["alternative_id"],
        from_branch_version=1,
    )
    assert failed.json()["code"] == "ALTERNATIVE_INFEASIBLE"
    main = ok(client.get(DEMO + "/branches/branch_main"))
    draft = ok(
        write(
            client,
            "POST",
            DEMO + "/change-sets",
            {
                "change_set_id": str(uuid4()),
                "project_id": main["project_id"],
                "branch_id": "branch_main",
                "origin": "manual",
                "base_scene_revision_id": main["head_revision_id"],
                "base_review_context_id": main["active_review_context_id"],
                "evidence_ids": [],
                "reason": "미승인 후보",
                "commands": commands,
            },
        ),
        201,
    )
    preview = ok(
        write(
            client,
            "POST",
            DEMO + "/change-sets/" + draft["change_set_id"] + "/preview",
            None,
        )
    )
    assert (
        fork(client, DEMO, preview["candidate_review_context_id"]).json()["code"]
        == "UNREVIEWED_BRANCH_CONTEXT"
    )


def test_business_basis_inheritance_requires_attested_context_and_version(client):
    pack = ok(
        write(
            client,
            "POST",
            "/api/v1/data-packs/landscape-support-v1/imports",
            {"name": "업무 기준 시험", "initial_scene": "draft"},
        ),
        201,
    )
    path = "/api/v1/projects/" + pack["project_id"]
    branch = ok(client.get(path + "/branches/branch_main"))
    ctx = branch["active_review_context_id"]

    def basis(b):
        return ok(client.get(path + "/branches/" + b["branch_id"] + "/impact-basis"))[
            "active_impact_basis_version_id"
        ]

    pinned = ok(
        fork(
            client,
            path,
            ctx,
            from_branch_id="branch_main",
            from_branch_version=branch["branch_version"],
        ),
        201,
    )
    assert basis(pinned) == pack["impact_basis_version_id"]
    assert ok(
        client.get(path + "/branches/" + pinned["branch_id"] + "/impact-basis/history")
    )["items"][0]["active_impact_basis_version_id"] == basis(pinned)
    ok(
        write(
            client,
            "PUT",
            path + "/branches/branch_main/impact-basis",
            {"impact_basis_version_id": None},
            etag='"' + str(branch["branch_version"]) + '"',
        )
    )
    assert basis(pinned) == pack["impact_basis_version_id"]
    assert basis(ok(fork(client, path, ctx), 201)) is None
    assert (
        fork(
            client,
            path,
            ctx,
            from_branch_id="branch_main",
            from_branch_version=branch["branch_version"],
        ).status_code
        == 412
    )


def test_legacy_catalog_footprint_uses_placement_on_fork_ancestry(client):
    path, item = footprint.studio(client)
    placed = footprint.commit(
        client,
        path,
        footprint.draft(
            client, path, footprint.facility(item, None), reason="카탈로그 항목 배치"
        ),
    )
    candidate = ok(fork(client, path, placed["review_context_id"]), 201)
    head = candidate["head_revision_id"]
    change = {
        "change_set_id": str(uuid4()),
        "commands": [footprint.dimension("width_m", 7)],
        "project_id": candidate["project_id"],
        "branch_id": candidate["branch_id"],
        "origin": "manual",
        "base_scene_revision_id": head,
        "base_review_context_id": candidate["active_review_context_id"],
        "evidence_ids": [],
        "reason": "시설 폭 수정",
    }
    preview = ok(
        footprint.preview(
            client, path, write(client, "POST", path + "/change-sets", change)
        )
    )
    entity = ok(client.get(path + "/scenes/" + preview["candidate_scene_revision_id"]))[
        "entities"
    ][0]
    ring = entity["geometry"]["rings"][0]
    assert dist(ring[1], ring[2]) == pytest.approx(7)
    assert ok(client.get(path + "/branches/branch_main"))["head_revision_id"] == head
