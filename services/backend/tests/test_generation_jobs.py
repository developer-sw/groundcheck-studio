"""End-to-end immutable alternative history, queue fencing, constraints, and ordinary Apply."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

import pytest
from psycopg.errors import LockNotAvailable
from psycopg.types.json import Jsonb

from services.backend.app import generation_jobs, worker
from services.backend.app.store import connect
from services.backend.tests.test_projects import BUNDLE, DEMO, state, write

GEN = DEMO + "/generations"
BRANCH = DEMO + "/branches/branch_main"


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def inputs(client, updated=True):
    context, etag = state(client, DEMO)
    if updated:
        reqs, rules = (
            deepcopy(BUNDLE[key]) for key in ("requirement_set", "rule_pack")
        )
        req = reqs["requirements"][0]
        req.update(text="선택한 보행로 설계 폭은 1.8m 이상")
        req["values"][0]["value"] = 1.8
        rules["rules"][0]["parameters"][0]["value"] = 1.8
        reqs["requirement_set_version_id"], rules["rule_pack_version_id"] = (
            "req_revision",
            "rule_revision",
        )
        with connect() as db:
            db.execute(
                "INSERT INTO requirement_sets VALUES ('project_demo','req_revision',%s)",
                (Jsonb(reqs),),
            )
            db.execute(
                "INSERT INTO rule_packs VALUES ('project_demo','rule_revision',%s)",
                (Jsonb(rules),),
            )
        ok(
            write(
                client,
                "PUT",
                BRANCH + "/context",
                {
                    **context,
                    "requirement_set_version_id": "req_revision",
                    "rule_pack_version_id": "rule_revision",
                },
                etag=etag,
            )
        )
    branch = client.get(BRANCH)
    return {
        "review_context_id": ok(branch)["active_review_context_id"],
        "branch_id": "branch_main",
        "requested_count": 3,
        "objective_profile_ids": ["minimal_change", "green_shade", "walk_access"],
        "locked_entity_ids": ["facility_001"],
        "movable_entity_ids": ["route_main", "tree_001", "tree_002"],
        "work_area": [0, 0, 120, 80],
        "search_radius_m": 1.5,
        "time_limit_seconds": 120,
        "seed": 7,
    }, branch.headers["etag"]


def start(client, body, etag, **kwargs):
    return ok(write(client, "POST", GEN, body, etag=etag, **kwargs), 202)["job_id"]


def run(client, jid):
    with connect() as db:
        job = worker.claim(db)
    assert job["job_id"] == jid
    generation_jobs.run_job(job)
    stored = ok(client.get(GEN + "/" + jid))
    assert stored["status"] == "succeeded", stored["warnings"]
    return stored


def approve(client, item, etag, key=None):
    preview = item["preview"]
    body = {
        k: preview[k]
        for k in (
            "base_review_context_id",
            "preview_id",
            "candidate_sha256",
            "payload_sha256",
        )
    }
    return write(
        client,
        "POST",
        BRANCH + "/change-sets/" + item["change_set_id"] + "/apply",
        {**body, "acknowledged_finding_ids": []},
        etag=etag,
        key=key,
    )


def test_generation_revision_reweight_apply_history_and_undo(client):
    body, etag = inputs(client)
    replay_key = str(uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, duplicate = list(
            pool.map(lambda _: start(client, body, etag, key=replay_key), range(2))
        )
    assert first == duplicate
    saved = run(client, first)
    items = saved["alternatives"]
    assert (
        len(items)
        == len({i["preview"]["candidate_review_context_id"] for i in items})
        == 3
    )
    assert len({str(i["commands"]) for i in items}) == 3
    for alt in items:
        assert alt["constraint_status"] != "violated"
        rows = {r["key"]: r for r in alt["metrics"]}
        assert rows["path_paving"]["value"] == 130 * 1.8
    assert client.get(BRANCH).headers["etag"] == etag
    (summary,) = ok(client.get(GEN))["items"]
    assert summary["generation_run_id"] == first and summary["status"] == "succeeded"
    assert "alternatives" not in summary
    for bid, item in zip(saved["candidate_branch_ids"], items, strict=True):
        independent = ok(client.get(DEMO + "/branches/" + bid))
        assert (
            independent["head_revision_id"]
            == item["preview"]["candidate_scene_revision_id"]
        )
        assert (
            independent["active_review_context_id"]
            == item["preview"]["candidate_review_context_id"]
        )
        assert (
            write(
                client,
                "POST",
                GEN,
                {
                    **body,
                    "branch_id": bid,
                    "review_context_id": independent["active_review_context_id"],
                },
                etag='"1"',
            ).json()["code"]
            == "EVALUATED_BRANCH"
        )
    path = GEN + "/" + first
    comparison = ok(
        write(client, "POST", path + "/comparisons", {"weights": {"movement_m": 1}}),
        201,
    )
    old = saved["comparison"]
    assert ok(client.get(path + "/comparisons/" + old["comparison_id"])) == old
    assert comparison["comparison_id"] != old["comparison_id"]
    item = items[0]
    revisions = path + "/alternatives/" + item["alternative_id"] + "/revisions"
    shift = {
        "type": "translate_entity",
        "entity_id": "tree_002",
        "delta_m": [0.25, 0, 0],
        "requirement_ids": [],
    }
    latest = ok(
        write(
            client,
            "POST",
            revisions,
            {"commands": [*item["commands"], shift]},
            etag=etag,
        ),
        201,
    )
    amended = latest["alternatives"][-1]
    assert amended["parent_id"] == item["alternative_id"]
    assert item in latest["alternatives"]
    assert approve(client, item, etag).json()["code"] == "ALTERNATIVE_SUPERSEDED"
    changed = ok(
        client.get(
            DEMO + "/scenes/" + amended["preview"]["candidate_scene_revision_id"]
        )
    )
    assert len([e for e in changed["entities"] if e["kind"] == "tree"]) == 8
    dedup = str(uuid4())
    receipt = ok(approve(client, amended, etag, dedup))
    assert ok(approve(client, amended, etag, dedup)) == receipt
    latest_branch = client.get(BRANCH)
    assert ok(latest_branch)["head_revision_id"] == changed["scene_revision_id"]
    assert ok(client.get(path))["freshness"] == "stale"
    assert approve(client, items[1], latest_branch.headers["etag"]).status_code == 409
    undo = ok(
        write(
            client,
            "POST",
            BRANCH + "/undo-proposals",
            {
                "receipt_id": receipt["receipt_id"],
                "base_review_context_id": receipt["review_context_id"],
            },
        ),
        201,
    )
    change_id = undo["change_set_id"]
    preview = ok(
        write(client, "POST", DEMO + "/change-sets/" + change_id + "/preview", None)
    )
    restored = ok(
        approve(
            client,
            {"change_set_id": change_id, "preview": preview},
            latest_branch.headers["etag"],
        )
    )
    context = ok(client.get(DEMO + "/contexts/" + restored["review_context_id"]))
    assert context["requirement_set_version_id"] == "req_revision"
    entities = ok(client.get(DEMO + "/scenes/" + restored["scene_revision_id"]))[
        "entities"
    ]
    base = ok(
        client.get(
            DEMO + "/scenes/" + saved["pins"]["base_context"]["scene_revision_id"]
        )
    )
    assert entities == base["entities"]


def test_scope_fence_and_no_solution(client):
    body, etag = inputs(client)
    assert write(client, "POST", GEN, body).status_code == 428
    assert write(client, "POST", GEN, body, etag='"0"').status_code == 412
    assert (
        write(client, "POST", GEN, body, etag=etag, actor="local-viewer").status_code
        == 403
    )
    assert (
        write(
            client, "POST", GEN, {**body, "movable_entity_ids": ["foreign"]}, etag=etag
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            GEN,
            {**body, "objective_profile_ids": ["unavailable"]},
            etag=etag,
        ).status_code
        == 422
    )
    jid = start(client, {**body, "locked_entity_ids": body["movable_entity_ids"]}, etag)
    with connect() as db:
        lease = worker.claim(db)
    ok(write(client, "POST", DEMO + "/jobs/" + jid + "/cancel", {"reason": "중지"}))
    generation_jobs.run_job(lease)
    assert ok(client.get(GEN + "/" + jid))["alternatives"] == []
    assert (
        ok(write(client, "POST", DEMO + "/jobs/" + jid + "/retry", {}))["status"]
        == "queued"
    )
    result = run(client, jid)
    assert (
        result["alternatives"] == []
        and result["warnings"]
        and result["solver_status"] == "infeasible"
    )
    assert result["unmet_requirement_ids"] == ["req_width"]
    assert [(e["attempt"], e["status"]) for e in result["attempt_history"]] == [
        (0, "queued"),
        (1, "running"),
        (1, "cancelled"),
        (1, "queued"),
        (2, "running"),
        (2, "succeeded"),
    ]


@pytest.mark.parametrize("fence", ["revoked", "expired", "changed", "cancelled"])
def test_publication_fence_while_work_in_flight(client, monkeypatch, fence):
    body, etag = inputs(client, updated=False)
    body["requested_count"] = 1
    jid = start(client, body, etag)
    calculate = generation_jobs.calculate

    def concurrent_state_change(db, p, run):
        calculate(db, p, run)
        # Use a separate transaction during calculation. A cancelled or revoked
        # run must roll back its scenes, all analyses and all result links.
        with connect() as other:
            other.execute("SET LOCAL lock_timeout='2s'")
            if fence == "revoked":
                other.execute(
                    "UPDATE memberships SET role='viewer' WHERE project_id=%s AND user_id=%s",
                    (p, run["actor"]),
                )
            elif fence == "expired":
                other.execute(
                    "UPDATE jobs SET lease_until=clock_timestamp() WHERE project_id=%s AND job_id=%s",
                    (p, jid),
                )
            elif fence == "changed":
                other.execute(
                    "UPDATE branches SET branch_version=branch_version+1 WHERE project_id=%s AND branch_id='branch_main'",
                    (p,),
                )
            else:
                ok(
                    write(
                        client,
                        "POST",
                        DEMO + "/jobs/" + jid + "/cancel",
                        {"reason": "실행 중 취소"},
                    )
                )

    monkeypatch.setattr(generation_jobs, "calculate", concurrent_state_change)
    assert worker.run_one()
    result = ok(client.get(GEN + "/" + jid))
    if fence == "changed":
        assert (
            result["status"] == "succeeded"
            and result["freshness"] == "stale"
            and result["alternatives"]
        )
    else:
        assert (
            result["status"]
            == {"revoked": "failed", "expired": "running", "cancelled": "cancelled"}[
                fence
            ]
        )
        assert result["alternatives"] == [] and result["comparison"] is None
        with connect() as db:
            assert (
                db.execute("SELECT count(*) AS n FROM change_sets").fetchone()["n"] == 0
            )
        if fence in ("expired", "revoked"):
            monkeypatch.setattr(generation_jobs, "calculate", calculate)
            if fence == "revoked":
                with connect() as db:
                    db.execute(
                        "UPDATE memberships SET role='editor' WHERE project_id='project_demo' AND user_id='local-editor'"
                    )
                ok(write(client, "POST", DEMO + "/jobs/" + jid + "/retry", {}))
            retried = run(client, jid)
            history = [
                (row["attempt"], row["status"], row["error_code"])
                for row in retried["attempt_history"]
            ]
            assert (
                (1, "expired", "LEASE_EXPIRED") in history
                if fence == "expired"
                else (1, "failed", "FORBIDDEN") in history
            )
            assert history[-1] == (2, "succeeded", None)


def test_same_layout_different_commands_and_spoofed_origin(client, monkeypatch):
    from services.backend.app import alternative_engine

    body, etag = inputs(client, updated=False)
    body["requested_count"] = 2
    shift = {
        "type": "translate_entity",
        "entity_id": "tree_001",
        "delta_m": [0.5, 0, 0],
        "requirement_ids": [],
    }
    half = {**shift, "delta_m": [0.25, 0, 0]}
    monkeypatch.setattr(
        alternative_engine,
        "plans",
        lambda *args: (
            [
                {
                    "objective_profile_id": "minimal_change",
                    "commands": [shift],
                    "evidence_ids": [],
                },
                {
                    "objective_profile_id": "walk_access",
                    "commands": [half, half],
                    "evidence_ids": [],
                },
            ],
            [],
        ),
    )
    jid = start(client, body, etag)
    saved = run(client, jid)
    (item,) = saved["alternatives"]
    assert any("DUPLICATE_LAYOUT" in w for w in saved["warnings"])
    assert len(item["layout_sha256"]) == 64
    repeat = run(client, start(client, body, etag))
    assert repeat["alternatives"][0]["layout_sha256"] == item["layout_sha256"]
    evaluated = ok(client.get(DEMO + "/change-sets/" + item["change_set_id"]))
    assert (
        write(
            client,
            "POST",
            DEMO + "/change-sets",
            {**evaluated, "change_set_id": str(uuid4())},
        ).json()["code"]
        == "UNSUPPORTED_COMMAND"
    )
    revision = (
        GEN + "/" + jid + "/alternatives/" + item["alternative_id"] + "/revisions"
    )
    assert (
        write(client, "POST", revision, {"commands": [half, half]}, etag=etag).json()[
            "code"
        ]
        == "DUPLICATE_LAYOUT"
    )


def test_single_slow_candidate_respects_search_deadline(client, monkeypatch):
    from services.backend.app import alternative_metrics

    body, etag = inputs(client, updated=False)
    jid = start(client, {**body, "time_limit_seconds": 1}, etag)

    def slow(db, *args, **kwargs):
        db.execute("SELECT pg_sleep(2)")
        pytest.fail("The candidate exceeded its own database time budget.")

    monkeypatch.setattr(alternative_metrics, "assess", slow)
    saved = run(client, jid)
    assert not saved["alternatives"] and any(
        "시간 한도" in n for n in saved["warnings"]
    )
    with connect() as db:
        assert db.execute("SELECT count(*) AS n FROM change_sets").fetchone()["n"] == 0


def test_source_policy_blocks_history_results_direct_links_and_replay(client):
    body, etag = inputs(client, updated=False)
    body["requested_count"] = 1
    # Synthetic fixture bytes are classified as restricted to exercise policy changes.
    with connect() as db:
        db.execute(
            """UPDATE projects SET document=document||'{"data_policy":"external_ai_disabled"}' WHERE project_id='project_demo'"""
        )
        db.execute(
            """UPDATE source_versions SET document=document||'{"synthetic":false}' WHERE project_id='project_demo'"""
        )
    key = str(uuid4())
    jid = start(client, body, etag, key=key)
    saved = run(client, jid)
    compare_key = str(uuid4())
    path = GEN + "/" + jid + "/comparisons"
    compare_body = {"weights": {"movement_m": 1}}
    compared = ok(write(client, "POST", path, compare_body, key=compare_key), 201)
    queued = start(client, body, etag)
    retry = DEMO + "/jobs/" + queued + "/retry"
    retry_key = str(uuid4())
    branch_body = {
        "name": "검토 자료 복사",
        "from_review_context_id": body["review_context_id"],
    }
    branch_key = str(uuid4())
    study = ok(
        write(client, "POST", DEMO + "/branches", branch_body, key=branch_key), 201
    )
    ok(write(client, "POST", DEMO + "/jobs/" + queued + "/cancel", {"reason": "시험"}))
    ok(write(client, "POST", retry, {}, key=retry_key))
    prior_main = client.get(BRANCH)
    with connect() as db:
        db.execute(
            """UPDATE projects SET document=document||'{"data_policy":"synthetic_only"}' WHERE project_id='project_demo'"""
        )
    assert not ok(client.get(GEN))["items"]
    assert not ok(client.get(DEMO + "/branches"))["items"]
    member_main = client.get(BRANCH, headers={"Authorization": "Bearer local-viewer"})
    assert ok(member_main) == ok(prior_main)
    assert member_main.headers["etag"] == prior_main.headers["etag"]
    assert "is_evaluated" not in member_main.json()
    outsider = client.get(BRANCH, headers={"Authorization": "Bearer local-reviewer"})
    assert outsider.status_code == 403
    assert (
        write(
            client, "POST", DEMO + "/branches", branch_body, key=branch_key
        ).status_code
        == 403
    )
    assert write(client, "POST", DEMO + "/branches", branch_body).status_code == 403
    item = saved["alternatives"][0]
    for url in [
        GEN + "/" + jid,
        DEMO + "/jobs/" + jid,
        path + "/" + compared["comparison_id"],
        DEMO + "/change-sets/" + item["change_set_id"],
        DEMO + "/branches/" + item["alternative_id"],
        DEMO + "/branches/" + study["branch_id"],
        DEMO + "/contexts/" + item["preview"]["candidate_review_context_id"],
        DEMO + "/scenes/" + item["preview"]["candidate_scene_revision_id"],
    ]:
        assert client.get(url).status_code == 403
    assert write(client, "POST", GEN, body, etag=etag, key=key).status_code == 403
    assert write(client, "POST", path, compare_body, key=compare_key).status_code == 403
    assert approve(client, item, etag).status_code == 403
    ok(
        write(
            client,
            "POST",
            DEMO + "/jobs/" + queued + "/cancel",
            {"reason": "정책 변경 후 중지"},
        )
    )
    assert write(client, "POST", retry, {}, key=retry_key).status_code == 403
    assert write(client, "POST", retry, {}).status_code == 403


def test_final_authorization_is_serialized_with_publication(client, monkeypatch):
    body, etag = inputs(client, updated=False)
    jid = start(client, {**body, "requested_count": 1}, etag)
    finish = worker.finish
    observed = []

    def race(db, job, status, error=None):
        if job["job_id"] == jid and status == "succeeded":
            with pytest.raises(LockNotAvailable), connect() as other:
                other.execute("SET LOCAL lock_timeout='100ms'")
                other.execute(
                    "DELETE FROM memberships WHERE project_id=%s AND user_id='local-editor'",
                    (job["project_id"],),
                )
            observed.append("final authorization retained its row lock")
        return finish(db, job, status, error)

    monkeypatch.setattr(worker, "finish", race)
    assert run(client, jid)["alternatives"] and observed
    with connect() as db:
        db.execute(
            "DELETE FROM memberships WHERE project_id='project_demo' AND user_id='local-editor'"
        )
    assert client.get(GEN + "/" + jid).status_code == 403


def test_unversioned_input_change_is_not_published(client):
    body, etag = inputs(client, updated=False)
    jid = start(client, body, etag)
    # Simulate a storage integrity fault, rather than a legitimate new immutable profile.
    with connect() as db:
        db.execute(
            """UPDATE analysis_profiles SET document=jsonb_set(document,'{assumptions}','["changed in place"]')
                      WHERE project_id='project_demo' AND id=%s""",
            (BUNDLE["analysis_profile"]["analysis_profile_version_id"],),
        )
    assert worker.run_one()
    result = ok(client.get(GEN + "/" + jid))
    assert not result["alternatives"] and result["warnings"] == ["SNAPSHOT_MISMATCH"]
    assert result["attempt_history"][-1]["error_code"] == "SNAPSHOT_MISMATCH"


def test_layout_hash_equates_integer_and_decimal_property_display():
    base = BUNDLE["scene"]
    candidate = deepcopy(base)
    path = next(e for e in candidate["entities"] if e["entity_id"] == "route_main")
    width = next(prop for prop in path["properties"] if prop["key"] == "width_m")
    width["value"] = 2
    first = generation_jobs.layout_signature(base, candidate, ["route_main"])
    width["value"] = 2.0
    assert generation_jobs.layout_signature(base, candidate, ["route_main"]) == first
