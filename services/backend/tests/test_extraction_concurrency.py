"""Hold an actual HTTP transport response while other actors write to the same project."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest

from services.backend.app import requirements_provider, worker
from services.backend.app.store import connect
from services.backend.tests.test_extraction_jobs import brief, job, queue, request_for
from services.backend.tests.test_import_flow import branch_info, new_project
from services.backend.tests.test_projects import write
from services.backend.tests.test_reimport import manual
from services.backend.tests.test_requirements_provider import mock_http


def prepare_placement(client, project):
    entity = {
        "entity_id": "review-control-point",
        "kind": "reference_proxy",
        "label": "검토 기준점",
        "layer_id": "survey",
        "type_schema_version": "1.0",
        "locked": False,
        "geometry": {"type": "point", "coordinates": [3, 7]},
        "properties": [],
        "evidence_ids": [],
        "catalog_item_id": None,
        "canonical_geometry_asset": None,
        "derived_mesh_asset_id": None,
        "vertical": {"status": "unknown", "z_min_m": None, "z_max_m": None, "note": None},
    }
    change = manual(
        client, project, [{"type": "add_entity", "entity": entity, "requirement_ids": []}]
    )
    assert change.status_code == 201, change.text
    path = "/change-sets/" + change.json()["change_set_id"]
    preview = write(client, "POST", project + path + "/preview", None)
    assert preview.status_code == 200 and not preview.json()["blocking_errors"], preview.text
    fields = ("preview_id", "payload_sha256", "candidate_sha256", "base_review_context_id")
    body = {name: preview.json()[name] for name in fields} | {"acknowledged_finding_ids": []}
    return project + "/branches/branch_main" + path + "/apply", body, entity


def wait_for_independent_save(future):
    # Distinguish an actual row-lock conflict from a delayed or unresponsive test client.
    deadline = time.monotonic() + 8
    with connect() as db:
        db.autocommit = True
        while not future.done() and time.monotonic() < deadline:
            blocker = db.execute(
                """SELECT w.wait_event FROM pg_stat_activity w
                   WHERE cardinality(pg_blocking_pids(w.pid))>0 AND w.wait_event_type='Lock'
                   AND EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid=w.pid AND l.relation='projects'::regclass)
                   AND w.query ILIKE 'SELECT document FROM projects%FOR UPDATE%' LIMIT 1"""
            ).fetchone()
            assert not blocker, (
                f"Scene Apply blocked during provider HTTP ({blocker['wait_event']})"
            )
            time.sleep(0.02)
    return future.result(timeout=1)


@pytest.mark.parametrize("revoke", ["none", "policy", "role"])
def test_scene_apply_during_delayed_live_response(client, monkeypatch, record_property, revoke):
    project = new_project(client)
    assert (
        write(client, "PATCH", project, {"data_policy": "external_ai_allowed"}).status_code == 200
    )
    member_path = project + "/members/local-viewer"
    assert write(client, "PUT", member_path, {"role": "reviewer"}).status_code == 200
    source = brief(client, project)
    assert source["synthetic"] and source["data_policy"] == "external_ai_allowed"
    path, apply, entity = prepare_placement(client, project)
    before, etag = branch_info(client, project)

    entered, release = Event(), Event()
    sends = []

    def slow_transport(request):
        sends.append(request.method)
        entries = json.loads(json.loads(request.content)["input"])["evidence"]
        rows, _ = requirements_provider.extract("replay", None, entries, None)
        entered.set()
        assert release.wait(35), "Delayed provider was not released"
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "synthetic-http-test",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": json.dumps({"rows": rows})}],
                    }
                ],
            },
        )

    mock_http(monkeypatch, slow_transport)
    monkeypatch.setenv("OPENAI_MODEL", "synthetic-http-test")
    queued = queue(
        client, project, request_for(client, project, [source], "live"), actor="local-viewer"
    )
    assert queued.status_code == 202, queued.text
    jid = queued.json()["job_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(worker.run_one)
        try:
            assert entered.wait(15), "Live request did not reach the delayed transport"
            started = time.monotonic()
            pending = pool.submit(write, client, "POST", path, apply, etag=etag)
            saved = wait_for_independent_save(pending)
            record_property(
                "same_project_scene_apply_ms", round((time.monotonic() - started) * 1000)
            )
            assert saved.status_code == 200, saved.text
            if revoke == "policy":
                response = write(client, "PATCH", project, {"data_policy": "external_ai_disabled"})
                assert response.status_code == 200, response.text
            elif revoke == "role":
                response = write(client, "PUT", member_path, {"role": "viewer"})
                assert response.status_code == 200, response.text
            assert not running.done() and job(client, project, jid)["status"] == "running"
        finally:
            release.set()
        assert running.result(timeout=10)
    assert sends == ["POST"]
    assert branch_info(client, project)[0]["scene_revision_id"] == saved.json()["scene_revision_id"]
    saved_scene = client.get(project + "/scenes/" + saved.json()["scene_revision_id"]).json()
    assert saved_scene["entities"] == [entity]
    finished = job(client, project, jid)
    output = client.get(project + "/requirement-extractions/" + jid)
    if revoke == "none":
        assert finished["status"] == "succeeded" and output.status_code == 200
        assert len(output.json()["requirement_candidate_ids"]) == 3
        assert output.json()["base_review_context_id"] == before["review_context_id"]
    else:
        assert finished["status"] == "failed" and output.status_code == 409
        assert (
            finished["error_code"] == {"policy": "EXTERNAL_AI_DENIED", "role": "FORBIDDEN"}[revoke]
        )
        with connect() as db:
            row = db.execute(
                """SELECT r.result IS NULL AS discarded,
                   (SELECT count(*) FROM requirement_candidates c WHERE c.project_id=r.project_id AND c.run_id=r.id) AS n
                   FROM extraction_runs r WHERE r.project_id=%s AND r.id=%s""",
                (source["project_id"], jid),
            ).fetchone()
        assert row == {"discarded": True, "n": 0}
