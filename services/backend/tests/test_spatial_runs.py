"""Calculation history follows immutable inputs and submission order, even when workers finish late."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from uuid import uuid4

import pytest

from services.backend.app import spatial_jobs, worker
from services.backend.app.store import connect
from services.backend.tests.test_import_flow import branch_info, new_project
from services.backend.tests.test_projects import write
from services.backend.tests.test_scene_flow import BRANCH, BUNDLE, P, post, prepare


def request(client, kind, cid, **extras):
    response = post(client, P + "/" + kind, {"review_context_id": cid, **extras})
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def result(client, p, kind, jid):
    job = client.get(p + "/jobs/" + jid)
    assert job.status_code == 200 and job.json()["status"] == "succeeded", job.text
    assert job.json()["result_id"] == jid
    response = client.get(p + "/" + kind + "/" + jid)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    ("kind", "advance"),
    [
        ("checks", "scene"),
        ("quantities", "scene"),
        ("checks", "rules"),
    ],
)
def test_late_old_worker_preserves_new_results_scene_and_history(
    client, monkeypatch, kind, advance
):
    ctx, etag = branch_info(client, P)
    old = request(client, kind, ctx["review_context_id"])
    if advance == "scene":
        path, body, preview = prepare(client)
    else:
        pack = deepcopy(BUNDLE["rule_pack"])
        pack["rule_pack_version_id"] = "revised-during-check"
        pack["rules"][0]["parameters"][0]["value"] = 1.8
        assert post(client, P + "/rule-packs", pack).status_code == 201
        pins = {
            k: v
            for k, v in ctx.items()
            if k.endswith("_version_id") or k == "scene_revision_id"
        }
        pins.update(
            base_review_context_id=ctx["review_context_id"],
            rule_pack_version_id=pack["rule_pack_version_id"],
        )
    with connect() as db:
        first = worker.claim(db)
    assert first["job_id"] == old
    entered, release = Event(), Event()
    compute = spatial_jobs.compute

    def delayed(db, project, run, docs):
        if run["id"] == old:
            entered.set()
            assert release.wait(20)
        return compute(db, project, run, docs)

    monkeypatch.setattr(spatial_jobs, "compute", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(spatial_jobs.run_job, first)
        try:
            assert entered.wait(6)
            if advance == "scene":
                applied = pool.submit(
                    post, client, path, body, **{"If-Match": etag}
                ).result(timeout=5)
                assert applied.status_code == 200, applied.text
                cid = applied.json()["review_context_id"]
                assert cid == preview["candidate_review_context_id"]
            else:
                changed = pool.submit(
                    write, client, "PUT", BRANCH + "/context", pins, etag=etag
                ).result(timeout=5)
                assert changed.status_code == 200, changed.text
                assert changed.json()["head_revision_id"] == ctx["scene_revision_id"]
                cid = changed.json()["active_review_context_id"]
            fresh = request(
                client, kind, cid, baseline_review_context_id=ctx["review_context_id"]
            )
            for _ in range(2):
                assert worker.run_one()
                if client.get(P + "/jobs/" + fresh).json()["status"] == "succeeded":
                    break
            assert result(client, P, kind, fresh)["freshness"] == "current"
            assert not running.done()
        finally:
            release.set()
        running.result(timeout=10)
    previous = result(client, P, kind, old)
    current = result(client, P, kind, fresh)
    assert previous["freshness"] == "stale" and previous["context"] == ctx
    if advance == "rules":
        old_width = next(
            f for f in previous["findings"] if f["rule_id"] == "rule_walk_width"
        )
        new_width = next(
            f for f in current["findings"] if f["rule_id"] == "rule_walk_width"
        )
        assert (old_width["outcome"], new_width["outcome"]) == ("pass", "fail")
    assert (
        current["freshness"] == "current"
        and current["baseline_review_context_id"] == ctx["review_context_id"]
    )
    assert (
        previous["fingerprint"]["input_sha256"]
        != current["fingerprint"]["input_sha256"]
    )
    listing = client.get(P + "/" + kind + "?limit=1").json()
    assert listing == {"items": [current], "next_cursor": fresh}
    assert client.get(P + "/" + kind + "?cursor=" + fresh).json() == {
        "items": [previous],
        "next_cursor": None,
    }
    assert client.get(BRANCH).json()["active_review_context_id"] == cid


def test_preview_then_current_then_historical_and_idempotent_job(client):
    base, etag = branch_info(client, P)
    path, body, preview = prepare(client)
    req = {
        "review_context_id": preview["candidate_review_context_id"],
        "baseline_review_context_id": base["review_context_id"],
    }
    key = {"Idempotency-Key": str(uuid4())}
    a = post(client, P + "/checks", req, **key)
    assert (
        a.status_code == 202
        and post(client, P + "/checks", req, **key).json() == a.json()
    )
    job = a.json()["job_id"]
    assert (
        post(
            client, P + "/checks", {**req, "baseline_review_context_id": None}, **key
        ).status_code
        == 409
    )
    assert worker.run_one()
    candidate = result(client, P, "checks", job)
    assert (
        candidate["freshness"] == "candidate"
        and candidate["context"]["scene_revision_id"]
        == preview["candidate_scene_revision_id"]
    )
    assert branch_info(client, P) == (base, etag)
    assert post(client, path, body, **{"If-Match": etag}).status_code == 200
    assert result(client, P, "checks", job) == {**candidate, "freshness": "current"}
    other = new_project(client)
    assert client.get(other + "/checks/" + job).status_code == 404
    assert post(client, other + "/checks", req).status_code == 404
    assert client.get(P + "/quantities/" + job).status_code == 404
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM spatial_runs WHERE id=%s", (job,)
            ).fetchone()["count"]
            == 1
        )
        assert (
            db.execute(
                "SELECT count(*) FROM spatial_results WHERE run_id=%s", (job,)
            ).fetchone()["count"]
            == 1
        )


def test_permissions_finding_disposition_original_findings_and_reason_history(client):
    cid = branch_info(client, P)[0]["review_context_id"]
    assert (
        post(
            client,
            P + "/checks",
            {"review_context_id": cid},
            Authorization="Bearer local-viewer",
        ).status_code
        == 403
    )
    jid = request(client, "checks", cid)
    assert worker.run_one()
    run = result(client, P, "checks", jid)
    finding = next(f for f in run["findings"] if f["outcome"] in ("fail", "unknown"))
    request_data = {
        "review_context_id": cid,
        "entity_ids": finding["entity_ids"],
        "finding_ids": [finding["finding_id"]],
        "title": "자료 확인 요청",
        "description": "원문과 현장을 다시 대조함",
        "assignee_user_id": None,
        "check_run_id": jid,
    }
    assert (
        post(
            client, P + "/issues", {**request_data, "finding_ids": ["unknown-finding"]}
        ).status_code
        == 422
    )
    assert (
        post(
            client, P + "/issues", {**request_data, "entity_ids": ["foreign-object"]}
        ).status_code
        == 422
    )
    assert (
        post(
            client, P + "/issues", {**request_data, "assignee_user_id": "nonmember"}
        ).status_code
        == 422
    )
    created = post(client, P + "/issues", request_data)
    assert created.status_code == 201, created.text
    issue = created.json()
    assert (
        issue["status"] == "open"
        and issue["check_run_id"] == jid
        and len(issue["history"]) == 1
    )
    url = P + "/issues/" + issue["issue_id"]
    data = {
        "status": "waived",
        "resolution_reason": "지하 실측 도면을 받는 조건으로 검토 보류",
        "assignee_user_id": None,
    }
    assert write(client, "PATCH", url, data).status_code == 403
    with connect() as db:
        db.execute(
            "UPDATE memberships SET role='reviewer' WHERE project_id='project_demo' AND user_id='local-viewer'"
        )
    assert (
        write(
            client, "PATCH", url, {**data, "resolution_reason": " "}, "local-viewer"
        ).status_code
        == 422
    )
    saved = write(client, "PATCH", url, data, "local-viewer")
    assert saved.status_code == 200, saved.text
    updated = saved.json()
    assert [(h["status"], h["actor"], h["reason"]) for h in updated["history"]] == [
        ("waived", "local-viewer", data["resolution_reason"]),
        ("open", "local-editor", None),
    ]
    assert client.get(P + "/issues").json()["items"] == [updated]
    assert result(client, P, "checks", jid) == run
    assert write(client, "PATCH", url, {**data, "status": "open"}).status_code == 403


def test_project_pack_registration_version_activation_retains_earlier_results(client):
    original, tag = branch_info(client, P)
    first = request(client, "checks", original["review_context_id"])
    assert worker.run_one()
    initial = result(client, P, "checks", first)
    pack = deepcopy(BUNDLE["rule_pack"])
    pack["rule_pack_version_id"] = "stronger-pack"
    pack["rules"][0]["parameters"][0]["value"] = 1.8
    for bad in (
        {**pack, "project_id": "other_project"},
        {**pack, "rules": [{**pack["rules"][0], "evidence_ids": ["other-project"]}]},
        {
            **pack,
            "rules": [
                {**pack["rules"][0], "scope_entity_ids": ["other-project-only-object"]}
            ],
        },
        {**pack, "rules": [{**pack["rules"][0], "evaluator_key": "unknown_engine"}]},
    ):
        assert post(client, P + "/rule-packs", bad).status_code == 422
    assert post(client, P + "/rule-packs", pack).status_code == 201
    assert post(client, P + "/rule-packs", pack).status_code == 409
    assert client.get(P + "/rule-packs/stronger-pack").json() == pack
    versions = {
        k: v
        for k, v in original.items()
        if k.endswith("_version_id") or k == "scene_revision_id"
    }
    versions.update(
        base_review_context_id=original["review_context_id"],
        rule_pack_version_id="stronger-pack",
    )
    applied = write(client, "PUT", BRANCH + "/context", versions, etag=tag)
    assert applied.status_code == 200, applied.text
    current, _ = branch_info(client, P)
    assert current["scene_revision_id"] == original["scene_revision_id"]
    later = request(client, "checks", current["review_context_id"])
    assert worker.run_one()
    revised = result(client, P, "checks", later)
    assert any(
        f["rule_id"] == pack["rules"][0]["rule_id"] and f["outcome"] == "fail"
        for f in revised["findings"]
    )
    assert result(client, P, "checks", first) == {**initial, "freshness": "stale"}
    assert revised["fingerprint"] != initial["fingerprint"]


def test_revoke_after_claim_or_lose_lease_publishes_no_partial_output(
    client, monkeypatch
):
    cid = branch_info(client, P)[0]["review_context_id"]
    jid = request(client, "checks", cid)
    with connect() as db:
        first = worker.claim(db)
    compute = spatial_jobs.compute

    def revoke(db, project, run, docs):
        out = compute(db, project, run, docs)
        with connect() as other:
            other.execute(
                "UPDATE memberships SET role='viewer' WHERE project_id=%s AND user_id='local-editor'",
                (project,),
            )
        return out

    monkeypatch.setattr(spatial_jobs, "compute", revoke)
    spatial_jobs.run_job(first)
    state = client.get(P + "/jobs/" + jid).json()
    assert (
        state["status"] == "failed"
        and state["error_code"] == "FORBIDDEN"
        and state["result_id"] is None
    )
    assert client.get(P + "/checks").json()["items"] == []
    with connect() as db:
        db.execute("UPDATE memberships SET role='editor' WHERE user_id='local-editor'")
    monkeypatch.setattr(spatial_jobs, "compute", compute)
    jid = request(client, "checks", cid)
    with connect() as db:
        previous = worker.claim(db)
        db.execute(
            "UPDATE jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE job_id=%s",
            (jid,),
        )
        current = worker.claim(db)
        assert (
            current["attempt"] == 2
            and current["lease_token"] != previous["lease_token"]
        )
    spatial_jobs.run_job(previous)
    assert client.get(P + "/checks").json()["items"] == []
    spatial_jobs.run_job(current)
    assert result(client, P, "checks", jid)["freshness"] == "current"


def test_branch_scopes_exclude_foreign_candidates_and_cursors(client):
    ctx, _ = branch_info(client, P)
    with connect() as db:
        db.execute("""INSERT INTO branches SELECT project_id,'branch_b','B',head_revision_id,active_review_context_id,branch_version
             FROM branches WHERE project_id='project_demo' AND branch_id='branch_main'""")
    _, _, preview = prepare(client)
    body = {
        "branch_id": "branch_b",
        "review_context_id": preview["candidate_review_context_id"],
    }
    assert post(client, P + "/checks", body).json()["code"] == "CONTEXT_BRANCH_MISMATCH"
    assert (
        post(
            client,
            P + "/quantities",
            {
                "branch_id": "branch_b",
                "review_context_id": ctx["review_context_id"],
                "baseline_review_context_id": body["review_context_id"],
            },
        ).json()["code"]
        == "CONTEXT_BRANCH_MISMATCH"
    )
    jid = request(client, "checks", ctx["review_context_id"], branch_id="branch_b")
    assert worker.run_one()
    assert (
        client.get(P + "/checks?branch_id=branch_b").json()["items"][0]["check_run_id"]
        == jid
    )
    assert client.get(P + "/checks").json()["items"] == []
    assert client.get(P + "/checks?cursor=" + jid).json()["code"] == "INVALID_CURSOR"


def test_versioned_quantity_policy_uses_each_contexts_own_scope_and_formula(client):
    initial, tag = branch_info(client, P)
    initial_id = request(client, "quantities", initial["review_context_id"])
    assert worker.run_one()
    before = result(client, P, "quantities", initial_id)
    assert (
        before["path_area_method"] == "design_width"
        and before["excluded_entity_ids"] == []
    )
    pack = deepcopy(BUNDLE["rule_pack"])
    pack["rule_pack_version_id"] = "quantity-policy-v2"
    policy = {
        "path_area_method": "polygon_only",
        "excluded_entity_ids": ["tree_001"],
        "exclusion_reason": "유지 관리 대상 수목 제외",
    }
    for changes, code in (
        ({"exclusion_reason": " "}, "EXCLUSION_REASON_REQUIRED"),
        ({"excluded_entity_ids": ["foreign-object"]}, "CROSS_PROJECT_REFERENCE"),
    ):
        denied = post(
            client,
            P + "/rule-packs",
            {**pack, "quantity_policy": {**policy, **changes}},
        )
        assert denied.status_code == 422 and denied.json()["code"] == code
    assert (
        post(client, P + "/rule-packs", {**pack, "quantity_policy": policy}).status_code
        == 201
    )
    activate = {
        k: v
        for k, v in initial.items()
        if k.endswith("_version_id") or k == "scene_revision_id"
    }
    activate.update(
        base_review_context_id=initial["review_context_id"],
        rule_pack_version_id=pack["rule_pack_version_id"],
    )
    assert (
        write(client, "PUT", BRANCH + "/context", activate, etag=tag).status_code == 200
    )
    ctx, _ = branch_info(client, P)
    jid = request(
        client,
        "quantities",
        ctx["review_context_id"],
        baseline_review_context_id=initial["review_context_id"],
    )
    assert worker.run_one()
    after = result(client, P, "quantities", jid)
    assert {k: after[k] for k in policy} == policy and after["context"][
        "scene_revision_id"
    ] == initial["scene_revision_id"]
    tree = next(row for row in after["rows"] if row["category"] == "tree")
    assert (tree["baseline_quantity"], tree["quantity"], tree["delta"]) == (8, 7, -1)
    assert "tree_001" not in tree["entity_ids"] and not tree["removed_entity_ids"]
    pavement = next(row for row in after["rows"] if row["category"] == "path_paving")
    assert (
        pavement["baseline_quantity"] == 195
        and pavement["quantity"] is None
        and pavement["delta"] is None
    )
    assert result(client, P, "quantities", initial_id) == {
        **before,
        "freshness": "stale",
    }


def test_invalid_calculated_evidence_cannot_leave_a_successful_job_or_partial_result(
    client, monkeypatch
):
    from services.backend.app import spatial_rules

    evaluate = spatial_rules.evaluate

    def unpinned(*args):
        findings = evaluate(*args)
        findings[-1]["evidence_ids"].append("foreign-anchor")
        return findings

    monkeypatch.setattr(spatial_rules, "evaluate", unpinned)
    ctx, tag = branch_info(client, P)
    jid = request(client, "checks", ctx["review_context_id"])
    assert worker.run_one()
    job = client.get(P + "/jobs/" + jid).json()
    assert (
        job["status"] == "failed"
        and job["error_code"] == "INVALID_RESULT_EVIDENCE"
        and job["result_id"] is None
    )
    assert (
        branch_info(client, P) == (ctx, tag)
        and client.get(P + "/checks").json()["items"] == []
    )
