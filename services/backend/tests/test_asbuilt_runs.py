"""Submission CAS, planning approval, grant/lease fencing and independent reviewer history."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from services.backend.app import (
    asbuilt_jobs,
    asbuilt_registry,
    source_spatial,
    spatial_jobs,
    worker,
)
from services.backend.app.foundation_refs import document
from services.backend.app.store import connect, insert_row, read_one
from services.backend.tests.test_impact_graph import make_study
from services.backend.tests.test_import_flow import new_project, upload
from services.backend.tests.test_projects import write


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def ready(client, project, job):
    assert worker.run_one()
    result = ok(client.get(project + "/jobs/" + job["job_id"]))
    assert result["status"] == "succeeded", result
    return result["result_id"]


@pytest.fixture
def review(client):
    return prepare_review(client, new_project(client))


def prepare_review(client, project):
    branch = client.get(project + "/branches/branch_main")
    etag = branch.headers["etag"]
    cid = branch.json()["active_review_context_id"]
    check = ok(
        write(client, "POST", project + "/checks", {"review_context_id": cid}), 202
    )
    rid = ready(client, project, check)
    findings = ok(client.get(project + "/checks/" + rid))["findings"]
    unresolved = [
        f["finding_id"]
        for f in findings
        if f["enforcement"] == "hard" and f["outcome"] in ("fail", "unknown")
    ]
    approval = {
        "branch_id": "branch_main",
        "review_context_id": cid,
        "decision": "approved_with_conditions"
        if unresolved
        else "approved_for_planning",
        "check_run_ids": [rid],
        "unresolved_finding_ids": unresolved,
        "reason": "합성 저장 장면 및 확인 자료 검수",
    }
    assert (
        write(
            client,
            "POST",
            project + "/approvals",
            approval,
            actor="local-viewer",
            etag=etag,
        ).status_code
        == 403
    )
    assert (
        write(
            client,
            "POST",
            project + "/approvals",
            {**approval, "check_run_ids": []},
            etag=etag,
        ).status_code
        == 422
    )
    approved = ok(
        write(client, "POST", project + "/approvals", approval, etag=etag), 201
    )
    version = upload(
        client,
        project,
        "준공-1.csv",
        "text/csv",
        "csv",
        b"entity_id,quantity,unit\nT-A,1,EA\n",
    )
    mapping = {
        "branch_id": "branch_main",
        "review_context_id": cid,
        "series_id": "garden-completion",
        "scope": "garden",
        "supersedes_mapping_id": None,
        "review_note": "도면 제출 전 수량표만 접수",
        "sources": [
            {
                "source_version_id": version["source_version_id"],
                "import_result_id": None,
                "scope": "garden",
                "role": "quantity",
                "coverage": "partial",
            }
        ],
        "entries": [],
    }
    published = ok(
        write(client, "POST", project + "/as-built-mappings", mapping, etag=etag), 201
    )
    body = {
        "branch_id": "branch_main",
        "review_context_id": cid,
        "approval_id": approved["approval_id"],
        "impact_basis_version_id": None,
        "field_decision_ids": [],
        "mapping_id": published["mapping_id"],
    }
    return project, etag, body, mapping, approval


def test_worker_rechecks_active_business_sources_without_field_changes(
    client, monkeypatch
):
    pack = make_study(client)
    project = pack["project_id"]
    path = "/api/v1/projects/" + project
    order = next(
        f["source_version_id"]
        for f in pack["files"]
        if f["name"] == "purchase-order.csv"
    )
    with connect() as db:
        # Set up distinct, valid source sets in this disposable schema. Only the business
        # manifest contains the purchase order marked as a restricted source for this test.
        branch = read_one(db, "branches", "branch_id", project, "branch_main")
        ctx = read_one(
            db,
            "contexts",
            "review_context_id",
            project,
            branch["active_review_context_id"],
        )
        original = document(
            db, project, "source_manifests", ctx["source_manifest_version_id"]
        )
        synthetic_design_sources = {
            s["id"]
            for s in db.execute(
                """SELECT id FROM source_versions WHERE project_id=%s
                   AND document->>'synthetic'='true' AND id<>%s""",
                (project, order),
            )
        }
        design = source_spatial.manifest(
            db,
            project,
            {
                **original,
                "source_manifest_version_id": "design-only",
                "source_version_ids": [
                    sid
                    for sid in original["source_version_ids"]
                    if sid in synthetic_design_sources
                ],
                "calibration_version_ids": [],
                "mapping_profile_versions": [],
            },
        )
        insert_row(
            db,
            "contexts",
            {
                **ctx,
                "review_context_id": "design-only-ctx",
                "source_manifest_version_id": design["source_manifest_version_id"],
            },
        )
        db.execute(
            "UPDATE branches SET active_review_context_id='design-only-ctx' WHERE project_id=%s AND branch_id='branch_main'",
            (project,),
        )
        db.execute(
            """UPDATE source_versions SET document=jsonb_set(document,'{synthetic}','false')
            WHERE project_id=%s AND id=%s""",
            (project, order),
        )
        db.execute(
            """UPDATE projects SET document=jsonb_set(document,'{data_policy}','"external_ai_disabled"')
            WHERE project_id=%s""",
            (project,),
        )
    _, etag, body, _, _ = prepare_review(client, path)
    body["impact_basis_version_id"] = pack["impact_basis_version_id"]
    job = ok(write(client, "POST", path + "/as-built-reviews", body, etag=etag), 202)
    calculate = asbuilt_jobs.calculate

    def restrict_after_calculation(db, project_id, run):
        result = calculate(db, project_id, run)
        with connect() as admin:
            admin.execute(
                """UPDATE projects SET document=jsonb_set(document,'{data_policy}','"synthetic_only"')
                WHERE project_id=%s""",
                (project_id,),
            )
        return result

    monkeypatch.setattr(asbuilt_jobs, "calculate", restrict_after_calculation)
    assert worker.run_one()
    final = ok(client.get(path + "/jobs/" + job["job_id"]))
    with connect() as db:
        run = read_one(db, "as_built_runs", "id", project, job["job_id"])
        assert run["pins"]["applied_changes"] == []
        spatial_jobs.authorize_run(db, project, run["actor"], run["context_id"], None)
        asbuilt_registry.source_policy(db, project, run["mapping_id"])
    assert (final["status"], final["error_code"]) == ("failed", "SOURCE_POLICY_DENIED")
    assert client.get(path + "/as-built-reviews/" + job["job_id"]).status_code == 409
    assert (
        write(client, "POST", path + "/as-built-reviews", body, etag=etag).status_code
        == 403
    )


def test_revisions_history_and_review_are_independent(client, review):
    project, etag, body, mapping, approval = review
    path = project + "/as-built-reviews"
    key = str(uuid4())

    def launch(_):
        return ok(write(client, "POST", path, body, key=key, etag=etag), 202)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(launch, range(2))
    listed=ok(client.get(project + "/jobs?scope=all&limit=10"))
    assert a["job_id"] in {j["job_id"] for j in listed["items"]}
    assert a == b
    rid = ready(client, project, a)
    first = ok(client.get(path + "/" + rid))
    assert first["freshness"] == "current" and first["coverage"]["unknown"] > 0
    assert first["coverage"]["mismatch"] == first["coverage"]["pass"] == 0
    finding = first["findings"][0]
    notes = path + "/" + rid + "/findings/" + finding["finding_id"] + "/notes"
    handled = ok(
        write(
            client,
            "POST",
            notes,
            {
                "state": "resolved",
                "reason": "보완 자료 요청 전달",
                "assignee": "local-editor",
            },
            etag='"0"',
        )
    )
    assert handled["findings"] == first["findings"] and handled["review_version"] == 1
    assert (
        write(
            client,
            "POST",
            notes,
            {"state": "open", "reason": "다른 사용자", "assignee": None},
            etag='"0"',
        ).status_code
        == 412
    )
    second_source = upload(
        client,
        project,
        "asbuilt-corrected.csv",
        "text/csv",
        "csv",
        b"entity_id,quantity,unit\nT-A,2,EA\n",
    )
    revised = {
        **mapping,
        "supersedes_mapping_id": body["mapping_id"],
        "sources": [
            {
                **mapping["sources"][0],
                "source_version_id": second_source["source_version_id"],
            }
        ],
    }
    second = ok(
        write(client, "POST", project + "/as-built-mappings", revised, etag=etag), 201
    )
    assert (
        write(
            client, "POST", project + "/as-built-mappings", revised, etag=etag
        ).status_code
        == 409
    )
    assert ok(client.get(path + "/" + rid)) == {**handled, "freshness": "stale"}
    assert write(client, "POST", path, body, etag=etag).status_code == 409
    assert (
        write(
            client,
            "POST",
            notes,
            {"state": "open", "reason": "낡은 판본", "assignee": None},
            etag='"1"',
        ).status_code
        == 409
    )
    new_body = {**body, "mapping_id": second["mapping_id"]}
    assert (
        write(
            client,
            "POST",
            path,
            {**new_body, "field_decision_ids": ["unapproved-action"]},
            etag=etag,
        ).status_code
        == 422
    )
    assert write(client, "POST", path, new_body, etag='"99"').status_code == 412
    newer = ready(
        client, project, ok(write(client, "POST", path, new_body, etag=etag), 202)
    )
    assert ok(client.get(path, params={"limit": 1}))["items"][0]["run_id"] == newer
    assert ok(client.get(path, params={"cursor": newer}))["items"][0]["run_id"] == rid
    ok(
        write(
            client,
            "POST",
            project + "/approvals",
            {**approval, "decision": "changes_requested"},
            etag=etag,
        ),
        201,
    )
    assert ok(client.get(path + "/" + newer))["freshness"] == "stale"
    assert write(client, "POST", path, new_body, etag=etag).status_code == 409
    assert (
        client.get("/api/v1/projects/project_demo/as-built-reviews/" + rid).status_code
        == 404
    )


def test_late_review_and_foreign_source_are_isolated(client, review):
    project, etag, body, mapping, _ = review
    path = project + "/as-built-reviews"
    old = ok(write(client, "POST", path, body, etag=etag), 202)
    with connect() as db:
        lease = worker.claim(db)
    assert lease["job_id"] == old["job_id"]
    foreign = upload(
        client,
        "/api/v1/projects/project_demo",
        "other.csv",
        "text/csv",
        "csv",
        b"id,qty\nF,8\n",
    )
    next_mapping = {**mapping, "supersedes_mapping_id": body["mapping_id"]}
    alien = {**mapping["sources"][0], "source_version_id": foreign["source_version_id"]}
    assert (
        write(
            client,
            "POST",
            project + "/as-built-mappings",
            {**next_mapping, "sources": [alien]},
            etag=etag,
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            path,
            {**body, "mapping_id": "from-another-project"},
            etag=etag,
        ).status_code
        == 404
    )
    newer_mapping = ok(
        write(client, "POST", project + "/as-built-mappings", next_mapping, etag=etag),
        201,
    )
    second = ok(
        write(
            client,
            "POST",
            path,
            {**body, "mapping_id": newer_mapping["mapping_id"]},
            etag=etag,
        ),
        202,
    )
    newest = ready(client, project, second)
    asbuilt_jobs.run_job(lease)
    new_result, old_result = ok(client.get(path))["items"]
    assert (new_result["run_id"], new_result["freshness"]) == (newest, "current")
    assert (old_result["run_id"], old_result["freshness"]) == (old["job_id"], "stale")
    assert new_result["pins"]["mapping_id"] != old_result["pins"]["mapping_id"]


@pytest.mark.parametrize("interruption", ["cancel", "expire", "revoke"])
def test_unauthorized_or_late_result_is_not_published(
    client, review, monkeypatch, interruption
):
    project, etag, body, _, _ = review
    job = ok(write(client, "POST", project + "/as-built-reviews", body, etag=etag), 202)
    rid = job["job_id"]
    orig = asbuilt_jobs.calculate

    def interrupt(db, p, run):
        calculated = orig(db, p, run)
        if interruption == "cancel":
            ok(
                write(
                    client,
                    "POST",
                    project + "/jobs/" + rid + "/cancel",
                    {"reason": "검토 취소"},
                )
            )
        else:
            with connect() as other:
                if interruption == "expire":
                    other.execute(
                        "UPDATE jobs SET lease_until=clock_timestamp() WHERE project_id=%s AND job_id=%s",
                        (p, rid),
                    )
                else:
                    other.execute(
                        "UPDATE memberships SET role='viewer' WHERE project_id=%s AND user_id='local-editor'",
                        (p,),
                    )
        return calculated

    monkeypatch.setattr(asbuilt_jobs, "calculate", interrupt)
    assert worker.run_one()
    assert client.get(project + "/as-built-reviews/" + rid).status_code == 409
    if interruption == "revoke":
        assert ok(client.get(project + "/jobs/" + rid))["status"] == "failed"
        return
    if interruption == "cancel":
        ok(write(client, "POST", project + "/jobs/" + rid + "/retry", {}))
    monkeypatch.setattr(asbuilt_jobs, "calculate", orig)
    assert ready(client, project, job) == rid
