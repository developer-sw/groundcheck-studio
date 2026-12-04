"""Requirement jobs use persisted import anchors and never activate a scene or requirement set."""

from hashlib import sha256
from uuid import uuid4

import pytest

from services.backend.app import requirements_extractions as extraction
from services.backend.app import worker
from services.backend.app.adapters import CURRENT_VERSIONS
from services.backend.app.store import ROOT, connect
from services.backend.tests.test_import_flow import (
    branch_info,
    new_project,
    result,
    start,
    upload,
)
from services.backend.tests.test_projects import write


def test_file_can_forbid_ai_in_allowed_project_and_concurrent_upload_cannot_change_it(
    client,
):
    project = new_project(client)
    data = (ROOT / "fixtures/requirements/brief-draft.dxf").read_bytes()
    request = {
        "name": "요구.dxf",
        "kind": "dxf",
        "size_bytes": len(data),
        "mime_type": "image/vnd.dxf",
        "synthetic": True,
        "sha256": sha256(data).hexdigest(),
        "allow_external_ai": True,
    }
    reserve = lambda dto: write(client, "POST", project + "/uploads", dto)
    assert reserve(request).status_code == 403
    assert (
        write(
            client, "PATCH", project, {"data_policy": "external_ai_allowed"}
        ).status_code
        == 200
    )
    local = reserve({**request, "allow_external_ai": False}).json()
    external = reserve(request).json()
    assert local["source_version_id"] == external["source_version_id"]
    for entry in (local, external):
        assert (
            client.put(
                entry["upload_url"],
                content=data,
                headers={
                    "Idempotency-Key": str(uuid4()),
                    "Content-Type": "application/octet-stream",
                },
            ).status_code
            == 200
        )

    def finalize(entry):
        return write(
            client,
            "POST",
            project + "/uploads/finalize",
            {"upload_id": entry["upload_id"], "sha256": request["sha256"]},
        )

    source = finalize(local).json()
    assert source["data_policy"] == "external_ai_disabled"
    assert finalize(external).json()["code"] == "SOURCE_POLICY_CONFLICT"
    assert reserve(request).json()["code"] == "SOURCE_POLICY_CONFLICT"
    assert (
        queue(client, project, request_for(client, project, [source], "live")).json()[
            "code"
        ]
        == "EXTERNAL_AI_DENIED"
    )


def brief(client, project, name="brief-draft.dxf"):
    data = (ROOT / "fixtures/requirements" / name).read_bytes()
    src = upload(client, project, name, "image/vnd.dxf", "dxf", data)
    result(client, project, start(client, project, src["source_version_id"]))
    return src


def request_for(client, project, sources, mode):
    ctx, _ = branch_info(client, project)
    return {
        "source_version_ids": [s["source_version_id"] for s in sources],
        "base_review_context_id": ctx["review_context_id"],
        "mode": mode,
        "instructions": "원문 근거와 불확실성을 유지하세요.",
    }


def queue(client, project, body, **kwargs):
    return write(client, "POST", project + "/requirement-extractions", body, **kwargs)


def job(client, project, jid):
    found = client.get(project + "/jobs/" + jid)
    assert found.status_code == 200, found.text
    return found.json()


def test_replay_provenance_manual_history_and_scope(client):
    project = new_project(client)
    other = new_project(client)
    draft = brief(client, project)
    revised = brief(client, project, "brief-revised.dxf")
    before = branch_info(client, project)
    body = request_for(client, project, [draft, revised], "replay")
    key = str(uuid4())
    first = queue(client, project, body, key=key)
    assert first.status_code == 202, first.text
    assert queue(client, project, body, key=key).json() == first.json()
    jid = first.json()["job_id"]
    base = project + "/requirement-extractions"
    assert client.get(base + "/" + jid).status_code == 409
    assert worker.run_one()
    assert job(client, project, jid)["status"] == "succeeded"
    output = client.get(base + "/" + jid).json()
    assert output["source_version_ids"] == body["source_version_ids"]
    assert output["fingerprint"]["execution_mode"] == "replay"
    assert output["fingerprint"]["model_id"] is None
    assert output["fingerprint"]["input_sha256"] == first.json()["input_sha256"]
    ids = output["requirement_candidate_ids"]
    assert ids
    seen = set()
    for cid in ids:
        candidate = client.get(project + "/requirement-candidates/" + cid)
        assert candidate.status_code == 200, candidate.text
        for anchor_id in candidate.json()["evidence_ids"]:
            anchor = client.get(project + "/evidence/" + anchor_id).json()
            assert anchor["source_version_id"] in body["source_version_ids"]
            seen.add((anchor["locator"], anchor["quote"]))
    assert ("30", "주 출입구에서 놀이터까지 보행로 폭 1.5m 이상") in seen
    assert ("30", "주 출입구에서 놀이터까지 보행로 폭은 같은 구간 1.8m 이상") in seen
    assert ("31", "기존 수목 8개 유지") in seen and ("32", "관로 깊이 미상") in seen
    assert branch_info(client, project) == before

    for path in (
        "/requirement-extractions/" + jid,
        "/jobs/" + jid,
        "/requirement-candidates/" + ids[0],
    ):
        assert client.get(other + path).status_code == 404
        assert (
            client.get(
                project + path, headers={"Authorization": "Bearer local-viewer"}
            ).status_code
            == 403
        )
    assert (
        queue(client, other, request_for(client, other, [draft], "manual")).status_code
        == 404
    )

    manual = queue(client, project, {**body, "mode": "manual"}).json()
    assert (
        worker.run_one()
        and job(client, project, manual["job_id"])["status"] == "succeeded"
    )
    out = client.get(base + "/" + manual["job_id"]).json()
    assert (
        out["fingerprint"]["execution_mode"] == "manual"
        and out["fingerprint"]["model_id"] is None
    )
    page = client.get(base + "?limit=1").json()
    assert [r["job_id"] for r in page["items"]] == [manual["job_id"]]
    assert page["items"][0]["instructions"] == body["instructions"]
    assert [
        r["job_id"]
        for r in client.get(base + "?limit=1&cursor=" + page["next_cursor"]).json()[
            "items"
        ]
    ] == [jid]
    assert client.get(base + "/" + jid).json() == output
    assert branch_info(client, project) == before


def test_extraction_uses_current_dxf_coordinates_after_late_legacy_retry(client, monkeypatch):
    project = new_project(client)
    name = "text-alignment-m.dxf"
    data = (ROOT / "fixtures/imports/dxf" / name).read_bytes()
    source = upload(client, project, name, "image/vnd.dxf", "dxf", data)
    sid = source["source_version_id"]
    request = request_for(client, project, [source], "manual")
    before = branch_info(client, project)

    def extract():
        queued = queue(client, project, request)
        assert queued.status_code == 202, queued.text
        assert worker.run_one()
        return queued.json()["job_id"]

    def trace(jid):
        saved = client.get(project + "/requirement-extractions/" + jid).json()
        for cid in saved["requirement_candidate_ids"]:
            candidate = client.get(project + "/requirement-candidates/" + cid).json()
            if candidate["requirement"]["text"] == "보행 폭 2m":
                evidence = client.get(project + "/evidence/" + candidate["evidence_ids"][0]).json()
                result_id = evidence["import_result_id"]
                items = client.get(project + "/imports/" + result_id + "/candidates").json()["items"]
                feature = next(c["feature"] for c in items if c["candidate_id"] == evidence["candidate_id"])
                return result_id, feature["attributes"]["source_anchor"]
        pytest.fail("Expected the located Korean width note")

    with monkeypatch.context() as old_api:
        old_api.setitem(CURRENT_VERSIONS, "dxf", 1)
        original = start(client, project, sid)
        result(client, project, original)
        historic_run = extract()
        assert trace(historic_run) == (original, [0, 0])
        # A pending v1 job with different mapping retains its version on retry.
        mid = str(uuid4())
        profile = {"source_kind": "dxf", "mapping_profile_id": mid, "version": "1", "entries": []}
        assert write(client, "POST", project + "/mapping-profiles", profile).status_code == 201
        late = start(client, project, sid, mid=mid)
        job_url = project + "/jobs/" + late
        assert write(client, "POST", job_url + "/cancel", {"reason": "defer"}).status_code == 200

    rejected = queue(client, project, request)
    assert (rejected.status_code, rejected.json()["code"]) == (409, "SOURCE_REIMPORT_REQUIRED")
    assert sid in rejected.json()["message"]
    current = start(client, project, sid)
    result(client, project, current)
    assert write(client, "POST", job_url + "/retry", None).status_code == 200
    late_result, _ = result(client, project, late)
    assert late_result["adapter_version"] == 1
    assert trace(extract()) == (current, [53, 27])
    assert trace(historic_run) == (original, [0, 0])
    assert branch_info(client, project) == before


def test_both_external_policies_and_missing_configuration_are_observable(
    client, monkeypatch
):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    project = new_project(client)
    local = brief(client, project)
    live = request_for(client, project, [local], "live")
    assert queue(client, project, live).status_code == 403
    assert (
        write(
            client, "PATCH", project, {"data_policy": "external_ai_allowed"}
        ).status_code
        == 200
    )
    assert queue(client, project, live).json()["code"] == "EXTERNAL_AI_DENIED"
    allowed = brief(client, project, "brief-revised.dxf")
    live = request_for(client, project, [allowed], "live")
    first = queue(client, project, live)
    assert first.status_code == 202, first.text
    jid = first.json()["job_id"]
    assert worker.run_one()
    failed = job(client, project, jid)
    assert failed["status"] == "failed" and failed["error_code"] == "AI_NOT_CONFIGURED"
    assert failed["model_id"] is None and failed["result_id"] is None
    assert failed["extraction_mode"] == "live"
    retry = queue(client, project, live)
    assert retry.status_code == 202 and retry.json()["job_id"] != jid
    # A project owner withdraws permission before the queued external call.
    assert (
        write(
            client, "PATCH", project, {"data_policy": "external_ai_disabled"}
        ).status_code
        == 200
    )
    from services.backend.app import requirements_provider as provider

    def forbidden(*args):
        pytest.fail("A disallowed source was sent to the external provider")

    monkeypatch.setattr(provider, "extract", forbidden)
    assert worker.run_one()
    retried = job(client, project, retry.json()["job_id"])
    assert (
        retried["status"] == "failed" and retried["error_code"] == "EXTERNAL_AI_DENIED"
    )
    assert job(client, project, jid) == failed


def test_worker_timeout_malformed_retry_then_explicit_manual_recovery(client, monkeypatch):
    import httpx

    from services.backend.tests.test_requirements_provider import mock_http

    project = new_project(client)
    grant = write(client, "PATCH", project, {"data_policy": "external_ai_allowed"})
    assert grant.status_code == 200
    source = brief(client, project)
    assert source["synthetic"] and source["data_policy"] == "external_ai_allowed"
    before = branch_info(client, project)
    set_path = project + "/requirement-sets/" + before[0]["requirement_set_version_id"]
    current_set = client.get(set_path).json()
    body = request_for(client, project, [source], "live")
    calls = []

    def transport(request):
        calls.append(request.method)
        if len(calls) == 1:
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        return httpx.Response(200, content=b"{not-json", request=request)

    mock_http(monkeypatch, transport)
    monkeypatch.setenv("OPENAI_MODEL", "synthetic-transport-test")
    failed_ids = []
    for expected in ("AI_TIMEOUT", "AI_INVALID_OUTPUT"):
        queued = queue(client, project, body)
        assert queued.status_code == 202, queued.text
        jid = queued.json()["job_id"]
        assert worker.run_one()
        record = job(client, project, jid)
        assert (record["status"], record["error_code"]) == ("failed", expected)
        assert record["extraction_mode"] == "live" and record["result_id"] is None
        assert client.get(project + "/requirement-extractions/" + jid).status_code == 409
        assert branch_info(client, project) == before and client.get(set_path).json() == current_set
        failed_ids.append(jid)

    manual = queue(client, project, {**body, "mode": "manual"})
    assert manual.status_code == 202, manual.text
    mid = manual.json()["job_id"]
    assert len({*failed_ids, mid}) == 3
    assert worker.run_one() and job(client, project, mid)["status"] == "succeeded"
    result = client.get(project + "/requirement-extractions/" + mid).json()
    assert result["fingerprint"]["execution_mode"] == "manual"
    assert result["fingerprint"]["model_id"] is None
    assert result["source_version_ids"] == [source["source_version_id"]]
    assert len(result["requirement_candidate_ids"]) == 3
    assert calls == ["POST", "POST"]
    history = client.get(project + "/requirement-extractions").json()["items"]
    assert [(r["job_id"], r["error_code"]) for r in history] == [
        (mid, None), (failed_ids[1], "AI_INVALID_OUTPUT"), (failed_ids[0], "AI_TIMEOUT"),
    ]
    with connect() as db:
        count = db.execute(
            "SELECT count(*) AS n FROM requirement_candidates WHERE project_id=%s AND run_id=ANY(%s)",
            (source["project_id"], failed_ids),
        ).fetchone()["n"]
    assert count == 0
    assert branch_info(client, project) == before and client.get(set_path).json() == current_set


def test_model_response_version_recorded_for_live_worker_contract(client, monkeypatch):
    # This checks the worker's live adapter boundary using a test double. No
    # external credentials or model responses are used by this regression.
    from services.backend.app import requirements_provider as provider

    monkeypatch.setenv("OPENAI_MODEL", "example-configured-model")
    project = new_project(client)
    assert (
        write(
            client, "PATCH", project, {"data_policy": "external_ai_allowed"}
        ).status_code
        == 200
    )
    source = brief(client, project)
    request = request_for(client, project, [source], "live")
    queued = queue(client, project, request)
    assert queued.status_code == 202, queued.text
    assert queued.json()["model_id"] == "example-configured-model"
    fixture_provider = provider.extract

    def recorded_response(mode, model, entries, instructions):
        assert mode == "live" and model == "example-configured-model"
        assert instructions == request["instructions"] and len(entries) == 3
        assert all(e["source_sha256"] == source["sha256"] for e in entries)
        rows, _ = fixture_provider("replay", None, entries, None)
        return rows, "example-resolved-snapshot"

    monkeypatch.setattr(provider, "extract", recorded_response)
    assert worker.run_one()
    jid = queued.json()["job_id"]
    completed = job(client, project, jid)
    assert (
        completed["status"] == "succeeded"
        and completed["model_id"] == "example-resolved-snapshot"
    )
    output = client.get(project + "/requirement-extractions/" + jid).json()
    fingerprint = output["fingerprint"]
    assert (
        fingerprint["engine"] == "openai_responses"
        and fingerprint["execution_mode"] == "live"
    )
    assert fingerprint["prompt_version"] == provider.PROMPT_VERSION
    assert fingerprint["model_id"] == "example-resolved-snapshot"


def test_reviewer_revocation_and_expired_attempt_do_not_publish(client):
    project = new_project(client)
    src = brief(client, project)
    base = branch_info(client, project)
    body = request_for(client, project, [src], "manual")
    member = project + "/members/local-viewer"
    assert write(client, "PUT", member, {"role": "reviewer"}).status_code == 200
    jid = queue(client, project, body, actor="local-viewer").json()["job_id"]
    assert write(client, "PUT", member, {"role": "viewer"}).status_code == 200
    assert queue(client, project, body, actor="local-viewer").status_code == 403
    assert worker.run_one()
    assert job(client, project, jid)["error_code"] == "FORBIDDEN"
    jid = queue(client, project, body).json()["job_id"]
    with connect() as db:
        leased = worker.claim(db)
        assert leased["job_id"] == jid
        run = db.execute(
            "SELECT * FROM extraction_runs WHERE project_id=%s AND id=%s",
            (src["project_id"], jid),
        ).fetchone()
        db.execute(
            "UPDATE jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE job_id=%s",
            (jid,),
        )
    assert not worker.run_one()
    assert job(client, project, jid)["error_code"] == "EXTRACTION_INTERRUPTED"
    with pytest.raises(extraction.LeaseLost), connect() as db:
        extraction.publish(db, leased, run, [], [], None)
    assert client.get(project + "/requirement-extractions/" + jid).status_code == 409
    assert branch_info(client, project) == base
