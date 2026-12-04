"""Use a per-test PostgreSQL schema. No existing project rows are modified."""

import copy
import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from services.backend.app.api import app
from services.backend.app.manage import migrate
from services.backend.app.store import ROOT, connect, seed_bundle
from services.backend.app.worker import claim, finish, run_one

P = "/api/v1/projects/project_demo"
BRANCH = P + "/branches/branch_main"
CHANGES = P + "/change-sets"
BUNDLE = json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))
EXAMPLE = json.loads((ROOT / "fixtures/change_set.json").read_text(encoding="utf8"))


@pytest.fixture
def client(monkeypatch):
    url = os.environ["DATABASE_URL"]
    schema_name = "scene_test_" + uuid4().hex
    schema = sql.Identifier(schema_name)
    with psycopg.connect(url) as db:
        db.execute("CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public")
        db.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
    try:
        monkeypatch.setenv(
            "DATABASE_URL", make_conninfo(url, options=f"-c search_path={schema_name},public")
        )
        monkeypatch.setenv("APP_ENV", "development")
        monkeypatch.setenv("DEV_AUTH_ENABLED", "true")
        with connect() as db:
            migrate(db)
            assert seed_bundle(db, BUNDLE)
            assert not seed_bundle(db, BUNDLE)
            migrate(db)
        with TestClient(app, headers={"Authorization": "Bearer local-editor"}) as session:
            yield session
    finally:
        with psycopg.connect(url) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def post(client, path, payload=None, **headers):
    return client.post(path, json=payload, headers={"Idempotency-Key": str(uuid4()), **headers})


def prepare(client):
    change = {**EXAMPLE, "change_set_id": str(uuid4())}
    key = {"Idempotency-Key": str(uuid4())}
    created = post(client, CHANGES, change, **key)
    assert created.status_code == 201, created.text
    assert post(client, CHANGES, change, **key).json() == change
    change_id = change["change_set_id"]
    endpoint = f"{CHANGES}/{change_id}/preview"
    preview = post(client, endpoint, **key)
    assert preview.status_code == 200, preview.text
    assert post(client, endpoint, **key).json() == preview.json()
    result = preview.json()
    body = {
        k: result[k]
        for k in ("preview_id", "payload_sha256", "candidate_sha256", "base_review_context_id")
    }
    return (
        f"{BRANCH}/change-sets/{change_id}/apply",
        {**body, "acknowledged_finding_ids": []},
        result,
    )


def test_preview_apply_replay_and_atomicity(client):
    assert client.get(P + "/scenes/scene_demo_v1").json() == BUNDLE["scene"]
    original = client.get(BRANCH)
    path, body, preview = prepare(client)
    branch = client.get(BRANCH)
    assert branch.json() == original.json() and branch.headers["etag"] == '"1"'
    assert post(client, path, body).status_code == 428
    key = {"Idempotency-Key": str(uuid4()), "If-Match": branch.headers["etag"]}
    for name in ("payload_sha256", "candidate_sha256"):
        bad = post(client, path, {**body, name: "0" * 64}, **key)
        assert (bad.status_code, bad.json()["code"]) == (409, "STALE_PREVIEW")
    # Competing retries of the same successful operation observe one durable receipt.
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: post(client, path, body, **key), range(2)))
    assert all(r.status_code == 200 for r in results), [r.text for r in results]
    receipt = results[0].json()
    assert receipt == results[1].json() == post(client, path, body, **key).json()
    assert receipt["branch_version"] == 2
    assert receipt["review_context_id"] == preview["candidate_review_context_id"]
    assert receipt["scene_revision_id"] == preview["candidate_scene_revision_id"]
    current = client.get(P + "/scenes/" + receipt["scene_revision_id"]).json()
    original_entities = {e["entity_id"]: e for e in BUNDLE["scene"]["entities"]}
    for entity in current["entities"]:
        base = copy.deepcopy(original_entities[entity["entity_id"]])
        if base["entity_id"] in {"tree_001", "tree_002"}:
            base["geometry"]["coordinates"][1] += 5
        assert entity == base
    context = client.get(P + "/contexts/" + receipt["review_context_id"]).json()
    for field in (
        "requirement_set_version_id",
        "rule_pack_version_id",
        "catalog_version_id",
        "source_manifest_version_id",
        "analysis_profile_version_id",
    ):
        assert context[field] == BUNDLE["review_context"][field]
    assert (
        post(client, path, {**body, "candidate_sha256": "0" * 64}, **key).json()["code"]
        == "IDEMPOTENCY_PAYLOAD_MISMATCH"
    )
    assert post(client, path, body, **{"If-Match": '"1"'}).json()["code"] == "ETAG_MISMATCH"
    assert post(client, path, body, **{"If-Match": '"2"'}).json()["code"] == "CONTEXT_CONFLICT"
    assert post(client, path, body, **key, Authorization="Bearer local-viewer").status_code == 403
    with connect() as db:
        assert db.execute("SELECT count(*) AS n FROM events").fetchone()["n"] == 1
        assert db.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"] == 1
        db.execute("DELETE FROM memberships WHERE user_id='local-editor'")
    assert post(client, path, body, **key).status_code == 403
    assert run_one()
    with connect() as db:
        assert db.execute("SELECT status FROM jobs").fetchone()["status"] == "succeeded"


def test_competing_edits_preserve_winner(client):
    edits = [prepare(client) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(lambda edit: post(client, edit[0], edit[1], **{"If-Match": '"1"'}), edits)
        )
    assert sorted(r.status_code for r in results) == [200, 412]
    receipt = next(r.json() for r in results if r.status_code == 200)
    assert client.get(BRANCH).json()["head_revision_id"] == receipt["scene_revision_id"]
    with connect() as db:
        first = claim(db)
        assert first
        assert not claim(db)
        db.execute(
            "UPDATE jobs SET lease_until=now()-interval '1 second' WHERE job_id=%s",
            (first["job_id"],),
        )
        second = claim(db)
        assert second["attempt"] == 2
        assert finish(db, first, "succeeded") == 0
        assert finish(db, second, "succeeded") == 1


def test_lease_expires_during_verification_without_reclaim(client):
    path, body, _ = prepare(client)
    assert post(client, path, body, **{"If-Match": '"1"'}).status_code == 200
    with connect() as db:
        owner = claim(db)

    with connect() as verification:
        # BEGIN and pin now() before shortening the lease in another transaction.
        verification.execute("SELECT now()")
        with connect() as scheduler:
            scheduler.execute(
                "UPDATE jobs SET lease_until=clock_timestamp()+interval '50 milliseconds' "
                "WHERE job_id=%s", (owner["job_id"],)
            )
        verification.execute("SELECT pg_sleep(0.08)")
        assert finish(verification, owner, "succeeded") == 0
        row = verification.execute("SELECT status,lease_token FROM jobs").fetchone()
        assert row == {"status": "running", "lease_token": owner["lease_token"]}


def test_spatial_and_authorization_guards(client, monkeypatch):
    key = {"Idempotency-Key": str(uuid4())}
    assert client.get(P, headers={"Authorization": "Bearer local-viewer"}).status_code == 200
    assert client.get(P, headers={"Authorization": "Bearer outsider"}).status_code == 401
    assert post(client, CHANGES, EXAMPLE, Authorization="Bearer local-viewer").status_code == 403
    with connect() as db:
        other = copy.deepcopy(BUNDLE)
        for resource in (
            other["project"],
            other["scene"],
            other["branch"],
            other["review_context"],
            other["catalog"],
            other["source_manifest"],
            other["rule_pack"],
            other["requirement_set"],
            other["analysis_profile"],
            *other["sources"],
        ):
            resource["project_id"] = "other_project"
        other["scene"]["entities"][0]["entity_id"] = "foreign_site"
        other["evidence"].append({**other["evidence"][0], "evidence_id": "foreign_evidence"})
        other["requirement_set"]["requirements"][0]["requirement_id"] = "foreign_requirement"
        seed_bundle(db, other)
        db.execute(
            "DELETE FROM memberships WHERE project_id='other_project' AND user_id='local-editor'"
        )
    assert client.get("/api/v1/projects/other_project/scenes/scene_demo_v1").status_code == 403
    assert (
        post(client, CHANGES, {**EXAMPLE, "project_id": "other_project"}).json()["code"]
        == "CROSS_PROJECT_REFERENCE"
    )
    for entity, code in (
        ("site_001", "LOCKED_ENTITY"),
        ("foreign_site", "CROSS_PROJECT_REFERENCE"),
    ):
        change = copy.deepcopy(EXAMPLE)
        change["commands"][0]["entity_id"] = entity
        assert post(client, CHANGES, change).json()["code"] == code
    assert (
        post(client, CHANGES, {**EXAMPLE, "evidence_ids": ["foreign_evidence"]}).json()["code"]
        == "CROSS_PROJECT_REFERENCE"
    )
    change = copy.deepcopy(EXAMPLE)
    change["commands"][0]["requirement_ids"] = ["foreign_requirement"]
    assert post(client, CHANGES, change).json()["code"] == "CROSS_PROJECT_REFERENCE"
    change = copy.deepcopy(EXAMPLE)
    change["commands"][0]["delta_m"] = [10**350, 0, 0]
    assert post(client, CHANGES, change).status_code == 422
    change = copy.deepcopy(EXAMPLE)
    change["commands"][0]["delta_m"] = [900, 0, 0]
    assert post(client, CHANGES, change, **key).status_code == 201
    assert post(client, CHANGES, {**change, "reason": "different"}, **key).status_code == 409
    failure = post(client, CHANGES + "/" + change["change_set_id"] + "/preview")
    assert failure.status_code == 422 and failure.json()["code"] == "INVALID_GEOMETRY"
    assert client.get(BRANCH).json()["branch_version"] == 1
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) AS n FROM scenes WHERE project_id='project_demo'"
            ).fetchone()["n"]
            == 1
        )
    monkeypatch.setenv("APP_ENV", "production")
    assert client.get(P).status_code == 401
