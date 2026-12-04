"""Verify human review, concurrent decisions, and atomic replacement on real PostGIS."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

from services.backend.app import worker
from services.backend.app.store import connect
from services.backend.tests.test_extraction_jobs import brief, job, queue, request_for
from services.backend.tests.test_import_flow import branch_info, new_project
from services.backend.tests.test_projects import PROJECTS, write


def candidates(client, project, sources):
    response = queue(client, project, request_for(client, project, sources, "replay"))
    assert response.status_code == 202, response.text
    jid = response.json()["job_id"]
    assert worker.run_one() and job(client, project, jid)["status"] == "succeeded"
    ids = client.get(project + "/requirement-extractions/" + jid).json()[
        "requirement_candidate_ids"
    ]
    return [client.get(project + "/requirement-candidates/" + c).json() for c in ids]


def review_body(client, project, candidate, **changes):
    ctx, _ = branch_info(client, project)
    return {
        "action": "approve",
        "note": "설계 원문의 값과 조건을 대조함.",
        "requirement": deepcopy(candidate["requirement"]),
        "base_review_context_id": ctx["review_context_id"],
        "previous_review_id": None,
        **changes,
    }


def review(client, project, candidate, body, actor="local-editor"):
    return write(
        client,
        "PUT",
        project
        + "/requirement-candidates/"
        + candidate["requirement_candidate_id"]
        + "/review",
        body,
        actor,
    )


def set_body(client, project, decisions):
    return {
        "base_review_context_id": branch_info(client, project)[0]["review_context_id"],
        "items": [deepcopy(d["requirement"]) for d in decisions],
        "review_ids": [d["review_id"] for d in decisions],
        "reason": "승인된 원문 조건을 이번 검토 기준에 반영",
    }


def test_review_roles_concurrent_compare_and_set_and_forged_evidence(client):
    project = new_project(client)
    original = branch_info(client, project)
    c = candidates(client, project, [brief(client, project)])[0]
    body = review_body(client, project, c)
    for role in ("editor", "viewer"):
        assert (
            write(
                client, "PUT", project + "/members/local-viewer", {"role": role}
            ).status_code
            == 200
        )
        assert review(client, project, c, body, "local-viewer").status_code == 403
        denied = write(
            client,
            "POST",
            project + "/requirement-sets",
            set_body(client, project, []),
            "local-viewer",
            etag=original[1],
        )
        assert denied.status_code == 403
    for place in ("requirement", "value"):
        forged = deepcopy(body)
        if place == "requirement":
            forged["requirement"]["evidence_ids"] = ["foreign-evidence"]
        else:
            forged["requirement"]["values"][0]["evidence_ids"] = ["foreign-evidence"]
        assert review(client, project, c, forged).status_code == 422
    assert (
        client.get(
            PROJECTS, headers={"Authorization": "Bearer local-reviewer"}
        ).status_code
        == 200
    )
    assert (
        write(
            client, "PUT", project + "/members/local-reviewer", {"role": "reviewer"}
        ).status_code
        == 200
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda actor: review(client, project, c, body, actor),
                ("local-reviewer", "local-editor"),
            )
        )
    winner, loser = sorted(responses, key=lambda r: r.status_code)
    assert winner.status_code == 200 and loser.status_code == 409
    assert loser.json()["code"] == "REVIEW_CONFLICT"
    decision = winner.json()
    latest_path = project + "/requirement-candidates/" + c["requirement_candidate_id"]
    assert client.get(latest_path).json()["review"] == decision
    assert decision["reviewer_id"] in {"local-reviewer", "local-editor"}

    # A different reviewer may reject the old approval once its revision is acknowledged.
    actor = (
        "local-editor"
        if decision["reviewer_id"] == "local-reviewer"
        else "local-reviewer"
    )
    refused = review(
        client,
        project,
        c,
        {**body, "action": "reject", "previous_review_id": decision["review_id"]},
        actor,
    )
    assert (
        refused.status_code == 200
        and refused.json()["requirement"]["status"] == "rejected"
    )
    invalid = set_body(client, project, [decision])
    assert (
        write(
            client, "POST", project + "/requirement-sets", invalid, etag=original[1]
        ).json()["code"]
        == "APPROVAL_REQUIRED"
    )
    invalid["review_ids"] = [str(uuid4())]
    assert (
        write(
            client, "POST", project + "/requirement-sets", invalid, etag=original[1]
        ).status_code
        == 404
    )
    del invalid["review_ids"]
    invalid["items"][0]["text"] = "미승인 조건"
    assert (
        write(
            client, "POST", project + "/requirement-sets", invalid, etag=original[1]
        ).json()["code"]
        == "APPROVAL_REQUIRED"
    )
    assert (
        client.get(project + "/requirement-decisions/" + decision["review_id"]).json()
        == decision
    )
    other = new_project(client)
    assert (
        client.get(
            other + "/requirement-decisions/" + decision["review_id"]
        ).status_code
        == 404
    )
    assert branch_info(client, project) == original


def test_conflicting_widths_require_explicit_replacement_and_preserve_prior_sets(
    client,
):
    project = new_project(client)
    draft = brief(client, project)
    revised = brief(client, project, "brief-revised.dxf")
    before, etag = branch_info(client, project)
    versions = project + "/requirement-sets"
    original = client.get(versions + "/" + before["requirement_set_version_id"]).json()
    rows = candidates(client, project, [draft, revised])
    widths = sorted(
        [c for c in rows if c["requirement"]["values"][0]["key"] == "min_width"],
        key=lambda c: c["requirement"]["values"][0]["value"],
    )
    a, b = widths
    assert [c["requirement"]["values"][0]["value"] for c in widths] == [1.5, 1.8]
    assert b["requirement_candidate_id"] in a["conflict_candidate_ids"]
    tree = next(
        c for c in rows if c["requirement"]["values"][0]["key"] == "retained_tree_count"
    )
    assert (
        write(
            client, "PUT", project + "/members/local-viewer", {"role": "reviewer"}
        ).status_code
        == 200
    )
    decisions = []
    for c, actor in ((a, "local-editor"), (b, "local-viewer"), (tree, "local-viewer")):
        decision = review(client, project, c, review_body(client, project, c), actor)
        assert decision.status_code == 200, decision.text
        decisions.append(decision.json())
    old_width, competing, retained = decisions
    expected_first = set_body(client, project, [old_width, retained])
    assert write(client, "POST", versions, expected_first).status_code == 428
    assert (
        write(client, "POST", versions, expected_first, etag='"99"').status_code == 412
    )
    both = write(
        client, "POST", versions, set_body(client, project, decisions), etag=etag
    )
    assert (both.status_code, both.json()["code"]) == (409, "REQUIREMENT_CONFLICT")
    # A valid decision ID cannot authorize modified submitted content.
    forged = deepcopy(expected_first)
    forged["items"][0]["values"][0]["value"] = 20
    assert (
        write(client, "POST", versions, forged, etag=etag).json()["code"]
        == "APPROVAL_REQUIRED"
    )
    assert branch_info(client, project) == (before, etag)
    key = str(uuid4())
    response = write(
        client, "POST", versions, expected_first, "local-viewer", key=key, etag=etag
    )
    assert response.status_code == 201, response.text
    v1 = response.json()
    assert (
        write(
            client, "POST", versions, expected_first, "local-viewer", key=key, etag=etag
        ).json()
        == v1
    )
    now, tag1 = branch_info(client, project)
    assert (
        now["review_context_id"] != before["review_context_id"]
        and now["scene_revision_id"] == before["scene_revision_id"]
    )
    assert now["requirement_set_version_id"] == v1["requirement_set_version_id"]
    client.get(PROJECTS, headers={"Authorization": "Bearer local-reviewer"})
    assert (
        write(
            client, "PUT", project + "/members/local-reviewer", {"role": "editor"}
        ).status_code
        == 200
    )
    revert = {
        k: v
        for k, v in now.items()
        if k.endswith("_version_id") or k == "scene_revision_id"
    }
    revert.update(
        base_review_context_id=now["review_context_id"],
        requirement_set_version_id=original["requirement_set_version_id"],
    )
    assert (
        write(
            client,
            "PUT",
            project + "/branches/branch_main/context",
            revert,
            "local-reviewer",
            etag=tag1,
        ).status_code
        == 403
    )
    assert v1["previous_set_version_id"] == original["requirement_set_version_id"]
    assert v1["review_ids"] == expected_first["review_ids"]
    assert (
        v1["reviewer_id"] == "local-viewer" and v1["reason"] == expected_first["reason"]
    )
    revoked = write(
        client, "POST", versions, set_body(client, project, [competing]), etag=tag1
    )
    assert revoked.status_code == 409

    revised_rows = candidates(client, project, [revised])
    new_width = next(
        c for c in revised_rows if c["requirement"]["values"][0]["key"] == "min_width"
    )
    body = review_body(client, project, new_width)
    decision = review(client, project, new_width, body).json()
    unlinked = write(
        client, "POST", versions, set_body(client, project, [decision]), etag=tag1
    )
    assert unlinked.json()["code"] == "REQUIREMENT_CONFLICT"
    assert branch_info(client, project) == (now, tag1)
    body["requirement"]["supersedes_requirement_id"] = old_width["requirement"][
        "requirement_id"
    ]
    body["previous_review_id"] = decision["review_id"]
    body["note"] = "수정 문서의 같은 구간 1.8m 조건을 선택하며 이전 1.5m 요구를 대체함."
    replacement = review(client, project, new_width, body).json()
    response = write(
        client, "POST", versions, set_body(client, project, [replacement]), etag=tag1
    )
    assert response.status_code == 201, response.text
    v2 = response.json()
    assert replacement["requirement"]["revision"] == 2
    assert (
        replacement["requirement"]["supersedes_requirement_id"]
        == old_width["requirement"]["requirement_id"]
    )
    assert v2["previous_set_version_id"] == v1["requirement_set_version_id"]
    assert old_width["requirement"] not in v2["requirements"]
    assert all(
        r in v2["requirements"]
        for r in [
            *original["requirements"],
            retained["requirement"],
            replacement["requirement"],
        ]
    )
    assert client.get(versions + "/" + v1["requirement_set_version_id"]).json() == v1
    assert (
        client.get(versions + "/" + original["requirement_set_version_id"]).json()
        == original
    )
    final, _ = branch_info(client, project)
    assert (
        final["scene_revision_id"] == before["scene_revision_id"]
        and final["requirement_set_version_id"] == v2["requirement_set_version_id"]
    )
    manifest = client.get(
        project + "/source-manifests/" + final["source_manifest_version_id"]
    ).json()
    assert {draft["source_version_id"], revised["source_version_id"]}.issubset(
        manifest["source_version_ids"]
    )
    with connect() as db:
        stored = db.execute(
            "SELECT count(*) AS n FROM requirement_sets WHERE project_id=%s",
            (final["project_id"],),
        ).fetchone()
    assert stored["n"] == 3
