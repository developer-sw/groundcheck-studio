"""Natural-language requests exercise the real project API, worker, and immutable PostGIS scenes."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import httpx
import pytest

from services.backend.app import worker
from services.backend.app.store import connect
from services.backend.tests.test_extraction_jobs import brief
from services.backend.tests.test_import_flow import new_project
from services.backend.tests.test_projects import write
from services.backend.tests.test_requirement_review import (
    candidates,
    review,
    review_body,
    set_body,
)
from services.backend.tests.test_requirements_provider import mock_http
from services.backend.tests.test_scene_editing import commit, propose, scene_now
from services.backend.tests.test_scene_flow import BRANCH, CHANGES, P, post, prepare

PROPOSALS = P + "/proposals"


def request(client, text, ids=("route_main",), **extras):
    return {
        "review_context_id": client.get(BRANCH).json()["active_review_context_id"],
        "request_text": text,
        "scope_entity_ids": list(ids),
        "evidence_ids": [],
        **extras,
    }


def enqueue(client, text, ids=("route_main",), **extras):
    response = post(client, PROPOSALS, request(client, text, ids, **extras))
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def result(client, job):
    assert worker.run_one()
    done = client.get(f"{P}/jobs/{job}").json()
    assert done["status"] == "succeeded", done
    assert done["result_type"] == "proposal" and done["result_id"] == job
    proposal = client.get(PROPOSALS + "/" + done["result_id"])
    assert proposal.status_code == 200, proposal.text
    return proposal.json()


def preview_request(client, change_id):
    response = post(client, f"{CHANGES}/{change_id}/preview")
    assert response.status_code == 200, response.text
    preview = response.json()
    body = {
        k: preview[k]
        for k in (
            "preview_id",
            "payload_sha256",
            "candidate_sha256",
            "base_review_context_id",
        )
    } | {"acknowledged_finding_ids": []}
    return f"{BRANCH}/change-sets/{change_id}/apply", body, preview


def width(entities, eid="route_main"):
    entity = next(e for e in entities if e["entity_id"] == eid)
    return next(p["value"] for p in entity["properties"] if p["key"] == "width_m")


def publish_revised_width(client):
    with connect() as db:
        db.execute("UPDATE memberships SET role='owner' WHERE user_id='local-editor'")
    source = brief(client, P, "brief-revised.dxf")
    imported = candidates(client, P, [source])
    width_candidate = next(
        c for c in imported if c["requirement"]["values"][0]["key"] == "min_width"
    )
    body = review_body(client, P, width_candidate)
    body["requirement"].update(
        scope_entity_ids=["route_main"],
        supersedes_requirement_id="req_width",
        strength="hard",
    )
    approved = review(client, P, width_candidate, body)
    assert approved.status_code == 200, approved.text
    req = approved.json()["requirement"]
    assert req["values"][0]["value"] == 1.8
    published = write(
        client,
        "POST",
        P + "/requirement-sets",
        set_body(client, P, [approved.json()]),
        etag=client.get(BRANCH).headers["etag"],
    )
    assert published.status_code == 201, published.text
    return req, published.json()


def test_recent_approved_width_preview_concurrent_apply_and_exact_undo(client):
    req, published = publish_revised_width(client)
    original = client.get(BRANCH)
    scene_before = scene_now(client)
    assert width(scene_before) == 1.5
    dto = request(client, "선택한 보행로를 방금 승인한 1.8m 기준에 맞춰 줘")
    key = {"Idempotency-Key": str(uuid4())}
    queued = post(client, PROPOSALS, dto, **key)
    assert (
        queued.status_code == 202
        and post(client, PROPOSALS, dto, **key).json() == queued.json()
    )
    proposal = result(client, queued.json()["job_id"])
    assert (
        proposal["outcome"] == "change"
        and proposal["fingerprint"]["execution_mode"] == "local_rules"
    )
    assert proposal["fingerprint"]["model_id"] is None
    [edit] = proposal["edits"]
    assert (
        edit["entity_id"],
        edit["property_key"],
        edit["before"],
        edit["after"],
        edit["unit"],
    ) == ("route_main", "width_m", 1.5, 1.8, "m")
    assert req["requirement_id"] in edit["requirement_ids"]
    assert set(req["evidence_ids"]) <= set(edit["evidence_ids"])
    [change_id] = proposal["candidate_change_set_ids"]
    change = client.get(f"{CHANGES}/{change_id}").json()
    assert change["origin"] == "ai_proposal"
    assert (
        post(client, CHANGES, {**change, "change_set_id": str(uuid4())}).status_code
        == 422
    )
    path, apply_body, preview = preview_request(client, change_id)
    assert (
        client.get(BRANCH).json() == original.json()
        and scene_now(client) == scene_before
    )
    candidate = client.get(
        P + "/scenes/" + preview["candidate_scene_revision_id"]
    ).json()
    assert width(candidate["entities"]) == 1.8
    approval_key = {
        "Idempotency-Key": str(uuid4()),
        "If-Match": original.headers["etag"],
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(
            pool.map(lambda _: post(client, path, apply_body, **approval_key), range(2))
        )
    assert [r.status_code for r in receipts] == [200, 200]
    receipt = receipts[0].json()
    assert (
        receipt
        == receipts[1].json()
        == post(client, path, apply_body, **approval_key).json()
    )
    assert (
        post(
            client, path, apply_body, **{"If-Match": original.headers["etag"]}
        ).status_code
        == 412
    )
    assert width(scene_now(client)) == 1.8
    assert client.get(BRANCH + "/receipts/latest").json()["receipt"] == receipt
    restored = commit(client, propose(client, receipt))
    assert scene_now(client) == scene_before
    restored_context = client.get(
        f"{P}/contexts/{restored['review_context_id']}"
    ).json()
    assert (
        restored_context["requirement_set_version_id"]
        == published["requirement_set_version_id"]
    )
    assert client.get(PROPOSALS + "/" + proposal["proposal_id"]).json() == proposal


def test_revisions_limit_fields_recompute_and_supersede_old_previews(client):
    original = result(client, enqueue(client, "선택한 보행로 폭을 2m로 변경해 줘"))
    assert original["outcome"] == "change", original
    [cid] = original["candidate_change_set_ids"]
    old_path, old_body, old_preview = preview_request(client, cid)
    endpoint = PROPOSALS + "/" + original["proposal_id"] + "/revisions"
    change = {
        "base_review_context_id": original["review_context_id"],
        "edits": [{"entity_id": "route_main", "property_key": "width_m", "value": 2.4}],
    }
    for extra in (
        {"entity_id": "facility_001", "property_key": "width_m", "value": 2.4},
        {"entity_id": "route_main", "property_key": "length_m", "value": 9},
        {"entity_id": "route_main", "property_key": "width_m", "value": 1.2},
    ):
        invalid = post(client, endpoint, {**change, "edits": [extra]})
        assert invalid.status_code == 422, invalid.text
    assert (
        post(client, endpoint, change, Authorization="Bearer local-viewer").status_code
        == 403
    )
    key = {"Idempotency-Key": str(uuid4())}
    modified = post(client, endpoint, change, **key)
    assert modified.status_code == 201, modified.text
    assert post(client, endpoint, change, **key).json() == modified.json()
    revised = modified.json()
    assert revised["parent_proposal_id"] == original["proposal_id"]
    assert revised["fingerprint"]["execution_mode"] == "manual"
    assert original["edits"][0]["after"] == 2 and revised["edits"][0]["after"] == 2.4
    assert post(client, endpoint, change).json()["code"] == "PROPOSAL_SUPERSEDED"
    assert (
        post(client, f"{CHANGES}/{cid}/preview").json()["code"] == "PROPOSAL_SUPERSEDED"
    )
    assert (
        post(client, old_path, old_body, **{"If-Match": '"1"'}).json()["code"]
        == "PROPOSAL_SUPERSEDED"
    )
    assert width(scene_now(client)) == 1.5
    [new_cid] = revised["candidate_change_set_ids"]
    assert cid != new_cid
    new_path, new_body, new_preview = preview_request(client, new_cid)
    assert new_preview["preview_id"] != old_preview["preview_id"]
    assert (
        post(client, new_path, old_body, **{"If-Match": '"1"'}).json()["code"]
        == "STALE_PREVIEW"
    )
    assert post(client, new_path, new_body, **{"If-Match": '"1"'}).status_code == 200
    assert width(scene_now(client)) == 2.4
    assert client.get(PROPOSALS + "/" + original["proposal_id"]).json() == original


def test_two_independently_reviewed_proposals_only_commit_one_head(client):
    proposals = [
        result(client, enqueue(client, f"선택한 보행로 폭을 {value}m로 변경해 줘"))
        for value in (2, 3)
    ]
    other_project = new_project(client)
    for doc in proposals:
        assert (
            client.get(other_project + "/proposals/" + doc["proposal_id"]).status_code
            == 404
        )
        assert (
            client.get(other_project + "/jobs/" + doc["proposal_id"]).status_code == 404
        )
    candidates = [
        preview_request(client, doc["candidate_change_set_ids"][0]) for doc in proposals
    ]
    original = client.get(BRANCH)

    def approve(candidate):
        path, body, _ = candidate
        return post(client, path, body, **{"If-Match": original.headers["etag"]})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(approve, candidates))
    assert sorted(r.status_code for r in responses) == [200, 412]
    winner = next(i for i, r in enumerate(responses) if r.status_code == 200)
    assert width(scene_now(client)) == proposals[winner]["edits"][0]["after"]
    path, body, _ = candidates[1 - winner]
    assert (
        post(
            client, path, body, **{"If-Match": client.get(BRANCH).headers["etag"]}
        ).json()["code"]
        == "CONTEXT_CONFLICT"
    )
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM events WHERE project_id='project_demo'"
            ).fetchone()["count"]
            == 1
        )


def test_subset_revision_on_trees_preserves_other_entities_and_unknown_state(client):
    selected = ["tree_001", "tree_002"]
    before = scene_now(client)
    proposal = result(
        client, enqueue(client, "선택한 수목 모두의 높이를 6m로 변경해 줘", selected)
    )
    assert proposal["outcome"] == "change", proposal
    assert [(e["entity_id"], e["before"], e["after"]) for e in proposal["edits"]] == [
        ("tree_001", None, 6),
        ("tree_002", None, 6),
    ]
    path = PROPOSALS + "/" + proposal["proposal_id"] + "/revisions"
    item = {"entity_id": "tree_002", "property_key": "height_m", "value": 7}
    body = {"base_review_context_id": proposal["review_context_id"], "edits": [item]}
    assert (
        post(client, path, {**body, "edits": [{**item, "value": 10**350}]}).status_code
        == 422
    )
    updated = post(client, path, body)
    assert updated.status_code == 201, updated.text
    edits = updated.json()["edits"]
    assert (
        len(edits) == 1
        and edits[0]["entity_id"] == "tree_002"
        and edits[0]["after"] == 7
    )
    [cid] = updated.json()["candidate_change_set_ids"]
    apply_path, apply_body, _ = preview_request(client, cid)
    assert scene_now(client) == before
    saved = post(
        client,
        apply_path,
        apply_body,
        **{"If-Match": client.get(BRANCH).headers["etag"]},
    )
    assert saved.status_code == 200, saved.text
    after = scene_now(client)
    assert [e for e in after if e["entity_id"] != "tree_002"] == [
        e for e in before if e["entity_id"] != "tree_002"
    ]
    tree = next(e for e in after if e["entity_id"] == "tree_002")
    assert any(p["key"] == "height_m" and p["value"] == 7 for p in tree["properties"])
    commit(client, propose(client, saved.json()))
    assert scene_now(client) == before


@pytest.mark.parametrize(
    ("text", "scope", "expected"),
    [
        (
            "선택한 보행로의 현재 폭과 승인 조건을 설명해 줘",
            ["route_main"],
            "explanation",
        ),
        ("조금 넓게", ["route_main"], "clarification"),
        ("선택한 보행로 폭을 1.2m로 변경해 줘", ["route_main"], "blocked"),
        ("선택한 휴게시설의 길이를 3m로 변경해 줘", ["facility_001"], "blocked"),
    ],
)
def test_non_edit_outcomes_keep_original_scene_and_no_change_set(
    client, text, scope, expected
):
    original = client.get(BRANCH).json()
    doc = result(client, enqueue(client, text, scope))
    assert doc["outcome"] == expected, doc
    assert not doc["edits"] and not doc["candidate_change_set_ids"]
    if expected == "clarification":
        assert doc["clarification_questions"]
    if expected == "blocked":
        assert doc["issues"]
    assert client.get(BRANCH).json() == original
    with connect() as db:
        for table in ("events", "change_sets", "previews"):
            assert db.execute("SELECT count(*) FROM " + table).fetchone()["count"] == 0


def test_proposal_refs_roles_and_source_policy_before_dispatch(client):
    for overrides in ({"scope_entity_ids": ["missing"]}, {"evidence_ids": ["missing"]}):
        invalid = post(
            client, PROPOSALS, request(client, "보행로 폭을 변경", **overrides)
        )
        assert invalid.json()["code"] == "CROSS_PROJECT_REFERENCE"
    assert (
        post(
            client, PROPOSALS, request(client, "보행로 폭", review_context_id="old")
        ).status_code
        == 409
    )
    dto = request(client, "보행로 폭", mode="live")
    assert (
        post(client, PROPOSALS, dto, Authorization="Bearer local-viewer").status_code
        == 403
    )
    assert post(client, PROPOSALS, dto).json()["code"] == "EXTERNAL_AI_DENIED"
    with connect() as db:
        db.execute(
            """UPDATE projects SET document=jsonb_set(document,'{data_policy}','"external_ai_allowed"')"""
        )
        db.execute("""UPDATE source_versions SET document=jsonb_set(document,'{data_policy}','"external_ai_allowed"')
                      WHERE id='source_scene_v1'""")
    assert post(client, PROPOSALS, dto).json()["code"] == "EXTERNAL_AI_DENIED"
    with connect() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()["count"] == 0


def allow_live():
    # These file permissions apply only to the disposable synthetic test schema.
    with connect() as db:
        db.execute(
            """UPDATE projects SET document=jsonb_set(document,'{data_policy}','"external_ai_allowed"')"""
        )
        db.execute(
            """UPDATE source_versions SET document=jsonb_set(document,'{data_policy}','"external_ai_allowed"')"""
        )


def provider_response(request):
    inputs = json.loads(json.loads(request.content)["input"])
    assert [e["entity_id"] for e in inputs["entities"]] == ["route_main"]
    assert "entity_index" not in inputs and "evidence" not in inputs
    reading = {
        "action": "set_dimension",
        "entity_ids": ["route_main"],
        "property_key": "width_m",
        "value_quote": "2m",
    }
    return httpx.Response(
        200,
        json={
            "status": "completed",
            "model": "synthetic-http-test",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": json.dumps(reading)}],
                }
            ],
        },
    )


def test_live_failure_requires_explicit_retry_and_policy_rechecked_at_apply(
    client, monkeypatch
):
    allow_live()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    text = "선택한 보행로 폭을 2m로 변경해 줘"
    failed = enqueue(client, text, mode="live")
    assert worker.run_one()
    job = client.get(f"{P}/jobs/{failed}").json()
    assert (
        job["status"] == "failed"
        and job["error_code"] == "AI_NOT_CONFIGURED"
        and job["result_id"] is None
    )
    mock_http(monkeypatch, provider_response)
    monkeypatch.setenv("OPENAI_MODEL", "synthetic-requested-test")
    doc = result(client, enqueue(client, text, mode="live"))
    assert doc["outcome"] == "change" and doc["proposal_id"] != failed
    assert (
        doc["fingerprint"]["execution_mode"] == "live"
        and doc["fingerprint"]["model_id"] == "synthetic-http-test"
    )
    [cid] = doc["candidate_change_set_ids"]
    path, body, _ = preview_request(client, cid)
    with connect() as db:
        db.execute(
            """UPDATE projects SET document=jsonb_set(document,'{data_policy}','"external_ai_disabled"')"""
        )
    refused = post(client, path, body, **{"If-Match": '"1"'})
    assert refused.status_code == 403 and refused.json()["code"] == "EXTERNAL_AI_DENIED"
    assert width(scene_now(client)) == 1.5


@pytest.mark.parametrize("change", ["branch", "policy", "member", "lease"])
def test_delayed_provider_never_holds_project_lock_or_publishes_after_revocation(
    client, monkeypatch, change
):
    allow_live()
    entered, release = Event(), Event()
    calls = []

    def delayed(request):
        calls.append(request.method)
        entered.set()
        assert release.wait(25)
        return provider_response(request)

    mock_http(monkeypatch, delayed)
    monkeypatch.setenv("OPENAI_MODEL", "synthetic-test")
    job = enqueue(client, "선택한 보행로 폭을 2m로 변경해 줘", mode="live")
    path, body, _ = prepare(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(worker.run_one)
        try:
            assert entered.wait(8)
            if change == "branch":
                saved = pool.submit(
                    post, client, path, body, **{"If-Match": '"1"'}
                ).result(timeout=5)
                assert saved.status_code == 200
            else:
                with connect() as db:
                    db.execute("SET LOCAL lock_timeout='3s'")
                    if change == "policy":
                        db.execute(
                            """UPDATE projects SET document=jsonb_set(document,'{data_policy}','"external_ai_disabled"')"""
                        )
                    elif change == "member":
                        db.execute(
                            "UPDATE memberships SET role='viewer' WHERE user_id='local-editor'"
                        )
                    else:
                        db.execute(
                            "UPDATE jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE job_id=%s",
                            (job,),
                        )
        finally:
            release.set()
        assert running.result(timeout=10)
    if change == "lease":
        assert (
            not worker.run_one()
        )  # expired proposals never redispatch a provider call
    assert calls == ["POST"]
    state = client.get(f"{P}/jobs/{job}").json()
    assert state["status"] == "failed" and state["result_id"] is None
    assert (
        state["error_code"]
        == {
            "branch": "CONTEXT_CONFLICT",
            "policy": "EXTERNAL_AI_DENIED",
            "member": "FORBIDDEN",
            "lease": "PROPOSAL_INTERRUPTED",
        }[change]
    )
    with connect() as db:
        assert (
            db.execute("SELECT count(*) FROM scene_proposals").fetchone()["count"] == 0
        )
        assert (
            db.execute(
                "SELECT count(*) FROM change_sets WHERE document->>'origin'='ai_proposal'"
            ).fetchone()["count"]
            == 0
        )
