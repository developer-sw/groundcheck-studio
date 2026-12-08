"""API, job fencing and immutable P3 business comparisons using real PostGIS previews."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest

from services.backend.app import impact_jobs, worker
from services.backend.app.store import connect, digest
from services.backend.tests.test_projects import write
from services.backend.tests.test_scene_flow import EXAMPLE


def ok(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


def ready(client, project, job):
    assert worker.run_one()
    result = ok(client.get(project + "/jobs/" + job["job_id"]))
    assert result["status"] == "succeeded", result
    return result["result_id"]


@pytest.fixture
def comparison(client):
    pack = ok(
        write(
            client,
            "POST",
            "/api/v1/data-packs/landscape-support-v1/imports",
            {"name": "합성 영향 비교", "initial_scene": "draft"},
        ),
        201,
    )
    p = "/api/v1/projects/" + pack["project_id"]
    url = p + "/branches/branch_main"
    br = client.get(url)
    branch, etag = ok(br), br.headers["etag"]
    cid = branch["active_review_context_id"]
    original = ok(client.get(p + "/scenes/" + branch["head_revision_id"]))
    tree = next(row for row in original["entities"] if row["entity_id"] == "T-A")
    prior = next(prop for prop in tree["properties"] if prop["key"] == "root_collar_diameter_m")
    assert prior["value"] == 0.2
    basis = ok(client.get(p + "/impact-bases/" + pack["impact_basis_version_id"]))
    econ = ok(client.get(p + "/economic-inputs/" + basis["input_version_id"]))
    change = {
        **EXAMPLE,
        "project_id": pack["project_id"],
        "change_set_id": str(uuid4()),
        "base_scene_revision_id": branch["head_revision_id"],
        "base_review_context_id": cid,
        "reason": "독립 합성 비교",
        "evidence_ids": [],
        "commands": [
            {
                "type": "set_property",
                "entity_id": "T-A",
                "requirement_ids": ["criterion-collar"],
                "property": {**prior, "value": 0.08, "evidence_ids": []},
            }
        ],
    }
    ok(write(client, "POST", p + "/change-sets", change), 201)
    preview = ok(
        write(client, "POST", p + "/change-sets/" + change["change_set_id"] + "/preview", None)
    )
    candidate = preview["candidate_review_context_id"]

    def quantity(context, baseline):
        body = {"review_context_id": context}
        if baseline is not None:
            body["baseline_review_context_id"] = baseline
        return ready(client, p, ok(write(client, "POST", p + "/quantities", body), 202))

    body = {
        k: preview[k]
        for k in (
            "base_review_context_id",
            "candidate_review_context_id",
            "change_set_id",
            "preview_id",
            "payload_sha256",
            "candidate_sha256",
        )
    }
    body.update(
        impact_basis_version_id=basis["impact_basis_version_id"],
        base_quantity_run_id=quantity(cid, None),
        candidate_quantity_run_id=quantity(candidate, cid),
        economic_scenario={
            "early_scope": econ["scope"],
            "late_scope": econ["scope"],
            "early_goal": candidate,
            "late_goal": candidate,
            "procurement_ref": econ["procurement"][0]["item_ref"],
            "before_line_ids": ["plan-before"],
            "after_line_ids": ["plan-after"],
            "extra_line_ids": ["wrong", "refund", "rebuild", "early"],
            "cost_components": {},
            "task_delay_days": {"A": "3"},
            "rounding_places": 0,
        },
    )
    return p, etag, body


def test_source_decision_and_frozen_result(client, comparison):
    p, etag, body = comparison
    endpoint = p + "/change-impact-runs"
    key = str(uuid4())

    def enqueue():
        return ok(write(client, "POST", endpoint, body, key=key, etag=etag), 202)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda _: enqueue(), range(2)))
    listed=ok(client.get(p + "/jobs?scope=all&limit=10"))
    assert a["job_id"] in {j["job_id"] for j in listed["items"]}
    assert a == b
    run = ready(client, p, a)
    report = ok(client.get(endpoint + "/" + run))
    assert report["freshness"] == "candidate"
    (mismatch,) = [f for f in report["graph"]["findings"] if f["status"] == "mismatch"]
    assert (mismatch["expected"], mismatch["observed"], mismatch["difference"]) == (
        "1.2",
        "1.8",
        "0.6",
    )
    assert mismatch["target"] == body["economic_scenario"]["procurement_ref"]
    assert report["economics"]["normal_change"] == "-20000"
    assert (
        report["economics"]["late"]["total"] == "1400000"
        and report["economics"]["early"]["total"] == "100000"
    )
    assert report["economics"]["potential_avoidance"] == "1300000"
    assert (
        report["schedule"]["baseline"]["finish_days"] == "5"
        and report["schedule"]["candidate"]["finish_days"] == "6"
    )
    assert client.get(p + "/branches/branch_main").headers["etag"] == etag
    apply = {
        k: body[k]
        for k in ("base_review_context_id", "preview_id", "candidate_sha256", "payload_sha256")
    }
    ok(
        write(
            client,
            "POST",
            p + "/branches/branch_main/change-sets/" + body["change_set_id"] + "/apply",
            {**apply, "acknowledged_finding_ids": []},
            etag=etag,
        )
    )
    assert ok(client.get(endpoint + "/" + run))["freshness"] == "current"
    branch = p + "/branches/branch_main"
    cur_etag = client.get(branch).headers["etag"]
    ok(
        write(
            client,
            "PUT",
            branch + "/impact-basis",
            {"impact_basis_version_id": None},
            etag=cur_etag,
        )
    )
    assert ok(client.get(endpoint + "/" + run)) == {**report, "freshness": "stale"}
    assert ok(client.get(endpoint))["items"] == [{**report, "freshness": "stale"}]
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) AS n FROM change_impact_runs WHERE project_id=%s",
                (a["project_id"],),
            ).fetchone()["n"]
            == 1
        )
        saved = db.execute(
            "SELECT document FROM change_impact_results WHERE project_id=%s AND run_id=%s",
            (a["project_id"], run),
        ).fetchone()["document"]
        assert digest(saved) == digest({k: report[k] for k in ("graph", "schedule", "economics")})
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), db.transaction():
            db.execute(
                "UPDATE change_impact_results SET document='{}' WHERE project_id=%s AND run_id=%s",
                (a["project_id"], run),
            )


def test_run_guards_and_late_finish(client, comparison):
    p, etag, body = comparison
    endpoint = p + "/change-impact-runs"
    assert write(client, "POST", endpoint, body, etag='"0"').status_code == 412
    assert write(client, "POST", endpoint, body).status_code == 428
    assert write(client, "POST", endpoint, body, actor="local-viewer", etag=etag).status_code == 403
    changed = dict(body, candidate_sha256="0" * 64)
    assert write(client, "POST", endpoint, changed, etag=etag).status_code == 409
    assert (
        write(
            client,
            "POST",
            endpoint,
            {**body, "candidate_quantity_run_id": body["base_quantity_run_id"]},
            etag=etag,
        ).status_code
        == 422
    )
    foreign = ok(
        write(
            client,
            "POST",
            "/api/v1/projects/project_demo/quantities",
            {"review_context_id": "ctx_demo_v1"},
        ),
        202,
    )
    assert (
        write(
            client, "POST", endpoint, {**body, "base_quantity_run_id": foreign["job_id"]}, etag=etag
        ).status_code
        == 404
    )
    ready(client, "/api/v1/projects/project_demo", foreign)
    bad = {
        **body["economic_scenario"],
        "procurement_ref": {
            **body["economic_scenario"]["procurement_ref"],
            "version_id": "foreign",
        },
    }
    assert (
        write(client, "POST", endpoint, {**body, "economic_scenario": bad}, etag=etag).status_code
        == 422
    )
    job = ok(write(client, "POST", endpoint, body, etag=etag), 202)
    with connect() as db:
        lease = worker.claim(db)
    assert lease["job_id"] == job["job_id"]
    ok(write(client, "POST", p + "/jobs/" + job["job_id"] + "/cancel", {"reason": "시험 취소"}))
    impact_jobs.run_job(lease)
    assert client.get(endpoint + "/" + job["job_id"]).status_code == 409
    again = ok(write(client, "POST", p + "/jobs/" + job["job_id"] + "/retry", {}))
    assert again["status"] == "queued"
    # A different basis is activated while the immutable comparison remains in flight.
    ok(
        write(
            client,
            "PUT",
            p + "/branches/branch_main/impact-basis",
            {"impact_basis_version_id": None},
            etag=etag,
        )
    )
    ready(client, p, again)
    assert ok(client.get(endpoint + "/" + job["job_id"]))["freshness"] == "stale"
    assert (
        write(
            client,
            "POST",
            endpoint,
            body,
            etag=client.get(p + "/branches/branch_main").headers["etag"],
        ).status_code
        == 409
    )


def test_newer_comparison_finishes_first(client, comparison):
    project, etag, body = comparison
    endpoint = project + "/change-impact-runs"
    candidate_check = ok(write(client, "POST", project + "/checks", {
        "review_context_id": body["candidate_review_context_id"],
        "baseline_review_context_id": body["base_review_context_id"],
    }), 202)
    body = {**body, "check_run_ids": [ready(client, project, candidate_check)]}
    first = ok(write(client, "POST", endpoint, body, etag=etag), 202)
    with connect() as db:
        older = worker.claim(db)
    assert older["job_id"] == first["job_id"]
    alternate = {
        **body,
        "economic_scenario": {**body["economic_scenario"], "task_delay_days": {"A": "1"}},
    }
    second = ready(client, project, ok(write(client, "POST", endpoint, alternate, etag=etag), 202))
    impact_jobs.run_job(older)
    newest, oldest = ok(client.get(endpoint))["items"]
    assert [newest["run_id"], oldest["run_id"]] == [second, first["job_id"]]
    assert newest["pins"] == oldest["pins"]
    assert candidate_check["job_id"] in newest["pins"]["spatial_result_hashes"]
    assert newest["fingerprint"] != oldest["fingerprint"]
    assert [r["schedule"]["candidate"]["finish_days"] for r in (newest, oldest)] == ["5", "6"]
    page = ok(client.get(endpoint, params={"limit": 1}))
    assert ok(client.get(endpoint, params={"cursor": page["next_cursor"]}))["items"] == [oldest]


@pytest.mark.parametrize("interruption", ["role_revoked", "lease_expired"])
def test_fence_before_result_storage(client, comparison, monkeypatch, interruption):
    project, etag, body = comparison
    job = ok(write(client, "POST", project + "/change-impact-runs", body, etag=etag), 202)
    calculate = impact_jobs.calculate

    def interrupt(*args):
        result = calculate(*args)
        with connect() as db:
            if interruption == "role_revoked":
                db.execute(
                    "UPDATE memberships SET role='viewer' WHERE project_id=%s AND user_id='local-editor'",
                    (job["project_id"],),
                )
            else:
                db.execute(
                    "UPDATE jobs SET lease_until=clock_timestamp() WHERE project_id=%s AND job_id=%s",
                    (job["project_id"], job["job_id"]),
                )
        return result

    monkeypatch.setattr(impact_jobs, "calculate", interrupt)
    assert worker.run_one()
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) AS n FROM change_impact_results WHERE project_id=%s AND run_id=%s",
                (job["project_id"], job["job_id"]),
            ).fetchone()["n"]
            == 0
        )
    if interruption == "lease_expired":
        monkeypatch.setattr(impact_jobs, "calculate", calculate)
        assert ready(client, project, job) == job["job_id"]
    else:
        assert ok(client.get(project + "/jobs/" + job["job_id"]))["status"] == "failed"
