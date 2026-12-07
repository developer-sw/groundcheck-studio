"""Physical analysis through HTTPS-style handlers, private source storage and PostGIS."""

import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Event
from uuid import uuid4

import pytest

from services.backend.app import spatial_jobs, worker
from services.backend.app.physical_fixture import seed_study
from services.backend.app.specialist_results import parse
from services.backend.app.store import ROOT, connect
from services.backend.tests.test_import_flow import (
    activate,
    branch_info,
    new_project,
    reserve,
    upload,
)
from services.backend.tests.test_projects import write
from services.backend.tests.test_scene_flow import P, post, prepare


def profile(client):
    ctx, _ = branch_info(client, P)
    return client.get(
        P + "/analysis-profiles/" + ctx["analysis_profile_version_id"]
    ).json()


def select_profile(client, doc, project_path=P):
    ctx, tag = branch_info(client, project_path)
    data = {
        k: v
        for k, v in ctx.items()
        if k.endswith("_version_id") or k == "scene_revision_id"
    }
    data.update(
        base_review_context_id=ctx["review_context_id"],
        analysis_profile_version_id=doc["analysis_profile_version_id"],
    )
    return write(
        client, "PUT", project_path + "/branches/branch_main/context", data, etag=tag
    )


def queue(client, key, cid=None):
    body = {
        "review_context_id": cid or branch_info(client, P)[0]["review_context_id"],
        "analyzer_key": key,
    }
    response = post(client, P + "/analyses", body)
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def result(client, jid, project_path=P):
    for _ in range(4):
        job = client.get(project_path + "/jobs/" + jid).json()
        assert job["status"] != "failed", job
        if job["status"] == "succeeded":
            break
        assert worker.run_one()
    assert job["result_id"] == jid and job["result_type"] == "analysis_run"
    r = client.get(project_path + "/analyses/" + jid)
    assert r.status_code == 200, r.text
    return r.json()


def test_four_analyzers_on_one_pinned_survey_and_repeat_submission(client):
    project = "study_integration"
    path = "/api/v1/projects/" + project
    with connect() as db:
        assert seed_study(db, project)
    ctx, _ = branch_info(client, path)
    expected = {
        "soil_depth": ("effective_soil_depth_m", 0.9),
        "walkability": ("effective_width_m", 1.4),
        "shadow_screening": ("shadow_length_m", 5),
        "drainage_screening": ("slope_pct", 2.0),
    }
    fingerprints = set()
    for kind, (metric, value) in expected.items():
        parameters = {
            "analyzer_key": kind,
            "review_context_id": ctx["review_context_id"],
        }
        key = str(uuid4())
        first = write(client, "POST", path + "/analyses", parameters, key=key)
        again = write(client, "POST", path + "/analyses", parameters, key=key)
        assert first.status_code == again.status_code == 202
        assert first.json() == again.json()
        job = first.json()
        doc = result(client, job["job_id"], path)
        assert (doc["analyzer_key"], doc["context"], doc["freshness"]) == (
            kind,
            ctx,
            "current",
        )
        fingerprint = doc["fingerprint"]
        assert fingerprint["engine"].endswith("." + kind)
        assert fingerprint["input_sha256"] == job["input_sha256"]
        fingerprints.add(fingerprint["input_sha256"])
        assert any(
            f["metric"]["key"] == metric
            and f["metric"]["value"] == pytest.approx(value)
            and f["evidence_ids"]
            for f in doc["features"]
        )
    assert len(fingerprints) == 4
    assert len(client.get(path + "/analyses").json()["items"]) == 4
    assert branch_info(client, path)[0] == ctx


def test_solar_profile_version_only_changes_calculation_and_retains_both_reports(
    client,
):
    project = "profile_revisions"
    path = "/api/v1/projects/" + project
    with connect() as db:
        seed_study(db, project)
    original, _ = branch_info(client, path)
    profile_id = original["analysis_profile_version_id"]
    previous = client.get(path + "/analysis-profiles/" + profile_id).json()
    revised = {
        **previous,
        "analysis_profile_version_id": "solar_30deg",
        "solar": {**previous["solar"], "fixed_altitude_deg": 30},
    }
    old_job = post(
        client,
        path + "/analyses",
        {
            "review_context_id": original["review_context_id"],
            "analyzer_key": "shadow_screening",
        },
    ).json()
    assert post(client, path + "/analysis-profiles", revised).status_code == 201
    assert select_profile(client, revised, path).status_code == 200
    current, _ = branch_info(client, path)
    assert current["scene_revision_id"] == original["scene_revision_id"]
    new_job = post(
        client,
        path + "/analyses",
        {
            "review_context_id": current["review_context_id"],
            "analyzer_key": "shadow_screening",
        },
    ).json()
    assert old_job["input_sha256"] != new_job["input_sha256"]
    old = result(client, old_job["job_id"], path)
    new = result(client, new_job["job_id"], path)
    assert old["freshness"] == "stale" and new["freshness"] == "current"

    def pole_length(doc):
        [row] = [
            f
            for f in doc["features"]
            if f["metric"]["key"] == "shadow_length_m"
            and "pole" in f["entity_ids"]
            and f["observed_at"] is None
        ]
        return row["metric"]["value"]

    assert pole_length(old) == pytest.approx(5)
    assert pole_length(new) == pytest.approx(5 * 3**0.5)
    assert client.get(path + "/analysis-profiles/" + profile_id).json() == previous


def test_profile_and_immutable_specialist_value_local_computation_and_historical_scene(
    client,
):
    source_bytes = (ROOT / "fixtures/analysis/specialist-shadow.json").read_bytes()
    source = upload(
        client,
        P,
        "외부 일조 결과.json",
        "application/json",
        "specialist_result",
        source_bytes,
    )
    assert (
        source["sha256"] == sha256(source_bytes).hexdigest()
        and source["status"] == "processed"
    )
    original, _ = branch_info(client, P)
    settings = {
        **profile(client),
        "analysis_profile_version_id": "profile_with_report",
        "specialist_source_version_ids": [source["source_version_id"]],
    }
    saved = post(client, P + "/analysis-profiles", settings)
    assert saved.status_code == 201, saved.text
    assert post(client, P + "/analysis-profiles", settings).status_code == 409
    assert (
        select_profile(client, settings).json()["code"] == "UNPINNED_SPECIALIST_SOURCE"
    )
    activate(client, P, source["source_version_id"])
    assert select_profile(client, settings).status_code == 200
    ctx, _ = branch_info(client, P)
    assert ctx["scene_revision_id"] == original["scene_revision_id"]
    jid = queue(client, "shadow_screening")
    doc = result(client, jid)
    assert doc["context"] == ctx and doc["freshness"] == "current"
    assert doc["metrics"] == [f["metric"] for f in doc["features"]]
    assert any(not f.get("external_provenance") for f in doc["features"])
    [ext] = [f for f in doc["features"] if f.get("external_provenance")]
    raw = json.loads(source_bytes)
    record = raw["features"][0]
    assert (
        ext["metric"]["value"] == record["value"] == 3.2
        and ext["metric"]["unit"] == "hour"
    )
    assert ext["external_provenance"] == {
        "source_version_id": source["source_version_id"],
        "source_sha256": source["sha256"],
        "locator": "/features/0",
        "provider": raw["provider"],
        "method": raw["method"],
        "reported_at": raw["reported_at"],
        "scene_revision_id": raw["scene_revision_id"],
        "frame_version_id": raw["frame_version_id"],
        "scope_entity_id": record["scope_entity_id"],
    }
    expected_scene = client.get(P + "/scenes/" + ctx["scene_revision_id"]).json()
    expected_scope = next(
        e
        for e in expected_scene["entities"]
        if e["entity_id"] == record["scope_entity_id"]
    )
    assert ext["geometry"] == expected_scope["geometry"]
    [eid] = ext["evidence_ids"]
    anchor = client.get(P + "/evidence/" + eid).json()
    assert (
        anchor["source_version_id"] == source["source_version_id"]
        and anchor["locator"] == "/features/0"
    )
    assert (
        json.loads(anchor["quote"]) == record
        and anchor["quote"].encode() in source_bytes
    )
    # A scene edit makes the old expert result inapplicable to this new scene.
    # Its original numeric value remains readable at the old context and pointer.
    from services.backend.tests.test_scene_editing import command, commit, draft

    commit(
        client,
        draft(client, [command("translate_entity", "tree_002", delta_m=[1, 0, 0])]),
    )
    next_job = queue(client, "shadow_screening")
    current = result(client, next_job)
    [stale_report] = [f for f in current["features"] if f.get("external_provenance")]
    assert (
        stale_report["metric"]["state"] == "unknown"
        and stale_report["metric"]["value"] is None
    )
    assert (
        stale_report["outcome"] == "unknown"
        and stale_report["geometry"] is None
        and not stale_report["entity_ids"]
    )
    assert (
        stale_report["evidence_ids"] == [eid]
        and stale_report["metric"]["missing_inputs"]
    )
    assert client.get(P + "/analyses/" + jid).json() == {**doc, "freshness": "stale"}
    assert client.get(P + "/analyses?limit=1").json() == {
        "items": [current],
        "next_cursor": next_job,
    }
    with connect() as db:
        row = db.execute(
            "SELECT document FROM spatial_results WHERE project_id='project_demo' AND run_id=%s",
            (jid,),
        ).fetchone()
        assert row["document"]["features"] == doc["features"]


def test_profiles_reject_foreign_evidence_wrong_geometry_and_disabled_or_unknown_analyzer(
    client,
):
    base = profile(client)
    options = {"timezone": "Asia/Seoul", "analysis_profile_version_id": "test-profile"}
    for change in (
        {"timezone": "Asia/MissingPlace"},
        {"enabled_analyzers": ["unregistered"]},
        {
            "slab_limits": [
                {
                    "zone_entity_id": "tree_001",
                    "max_soil_depth_m": 0.4,
                    "evidence_ids": [],
                }
            ]
        },
        {"solar": {"caster_ids": ["foreign-building"], "evidence_ids": []}},
        {"solar": {"latitude_deg": 100, "evidence_ids": []}},
        {"solar": {"receiver_entity_id": "site_001", "evidence_ids": ["foreign"]}},
        {"specialist_source_version_ids": ["source_scene_v1"]},
    ):
        denied = post(client, P + "/analysis-profiles", {**base, **options, **change})
        assert denied.status_code in (404, 422), denied.text
    partial = {**base, **options, "enabled_analyzers": ["soil_depth"]}
    assert (
        post(
            client,
            P + "/analysis-profiles",
            partial,
            Authorization="Bearer local-viewer",
        ).status_code
        == 403
    )
    assert post(client, P + "/analysis-profiles", partial).status_code == 201
    assert select_profile(client, partial).status_code == 200
    cid = branch_info(client, P)[0]["review_context_id"]
    assert (
        post(
            client,
            P + "/analyses",
            {"review_context_id": cid, "analyzer_key": "shadow_screening"},
        ).json()["code"]
        == "ANALYZER_DISABLED"
    )
    assert (
        post(
            client, P + "/analyses", {"review_context_id": cid, "analyzer_key": "other"}
        ).json()["code"]
        == "UNKNOWN_ANALYZER"
    )
    assert (
        post(
            client,
            P + "/analyses",
            {"review_context_id": cid, "analyzer_key": "soil_depth"},
            Authorization="Bearer local-viewer",
        ).status_code
        == 403
    )
    returned = result(client, queue(client, "soil_depth", cid))
    assert returned["features"] and returned["freshness"] == "current"
    assert all(
        f["metric"]["value"] is None
        for f in returned["features"]
        if f["metric"]["state"] == "unknown"
    )


def test_invalid_specialist_does_not_publish_source_or_evidence(client):
    original = json.loads(
        (ROOT / "fixtures/analysis/specialist-shadow.json").read_bytes()
    )
    for patch, error in (
        ({"unit": "m"}, "INVALID_SPECIALIST_REPORT"),
        ({"scope_entity_id": "tree_001"}, "SPECIALIST_SCOPE_MISMATCH"),
        ({"entity_id": "foreign"}, "SPECIALIST_SCOPE_MISMATCH"),
        ({"scope_entity_id": "building_001"}, "SPECIALIST_SCOPE_MISMATCH"),
        ({"observed_at": "2026-12-04T15:00:00"}, "INVALID_INPUT"),
    ):
        raw = json.dumps(
            {**original, "features": [{**original["features"][0], **patch}]}
        ).encode()
        reservation = reserve(
            client, P, "오류 검토.json", "application/json", "specialist_result", raw
        )
        assert reservation.status_code == 201, reservation.text
        session = reservation.json()
        body = client.put(
            session["upload_url"],
            content=raw,
            headers={
                "Idempotency-Key": str(uuid4()),
                "Content-Type": "application/octet-stream",
            },
        )
        if body.status_code == 200:
            body = post(
                client,
                P + "/uploads/finalize",
                {"upload_id": session["upload_id"], "sha256": sha256(raw).hexdigest()},
            )
        assert body.status_code == 422 and body.json()["code"] == error, body.text
        assert (
            client.get(P + "/sources/" + session["source_version_id"]).status_code
            == 404
        )
    with connect() as db:
        assert (
            db.execute("SELECT count(*) FROM specialist_reports").fetchone()["count"]
            == 0
        )


def test_multiple_original_records_keep_exact_whitespace_unicode_and_json_escapes():
    header = json.loads(
        (ROOT / "fixtures/analysis/specialist-shadow.json").read_bytes()
    )
    first = header.pop("features")[0]
    second = {
        **first,
        "label": '원문 안의 괄호 } ] 와 "인용문"',
        "value": 3.6,
        "observed_at": "2026-12-05T15:00:00+09:00",
    }
    quotes = [json.dumps(first, ensure_ascii=False, indent=4), json.dumps(second)]
    # A key and bracket sequence inside another JSON string is not an array location.
    header["method"] = '원 파일에 표시한 "features": [] 방식'
    content = (
        json.dumps(header, ensure_ascii=False)[:-1]
        + ', "features" : [\n'
        + ",\n".join(quotes)
        + "\n]}"
    )
    parsed, original = parse(content.encode("utf8"))
    assert parsed["features"] == [first, second]
    assert original == quotes


def test_slow_physical_run_does_not_replace_new_candidate_or_head_after_edit(
    client, monkeypatch
):
    original, tag = branch_info(client, P)
    prior = queue(client, "soil_depth", original["review_context_id"])
    with connect() as db:
        job = worker.claim(db)
    path, body, preview = prepare(client)
    entered, release = Event(), Event()
    normal = spatial_jobs.compute

    def delayed(db, project, run, docs):
        if run["id"] == prior:
            entered.set()
            assert release.wait(15)
        return normal(db, project, run, docs)

    monkeypatch.setattr(spatial_jobs, "compute", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(spatial_jobs.run_job, job)
        try:
            assert entered.wait(5)
            next_id = queue(
                client, "soil_depth", preview["candidate_review_context_id"]
            )
            new = result(client, next_id)
            assert new["freshness"] == "candidate"
            assert post(client, path, body, **{"If-Match": tag}).status_code == 200
            assert client.get(P + "/analyses/" + next_id).json() == {
                **new,
                "freshness": "current",
            }
        finally:
            release.set()
        future.result(timeout=10)
    history = client.get(P + "/analyses").json()["items"]
    assert [(r["analysis_run_id"], r["freshness"]) for r in history] == [
        (next_id, "current"),
        (prior, "stale"),
    ]
    assert client.get(new_project(client) + "/analyses/" + next_id).status_code == 404


def test_cancel_and_retry_fence_previous_physical_attempt(client):
    initial, _ = branch_info(client, P)
    jid = queue(client, "walkability")
    path = P + "/jobs/" + jid
    with connect() as db:
        old = worker.claim(db)
    assert old["job_id"] == jid
    body = {"reason": "입력 확인"}
    assert post(client, path + "/cancel", body, Authorization="Bearer local-viewer").status_code == 403
    cancelled = post(client, path + "/cancel", body)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert client.get(P + "/analyses/" + jid).status_code == 409
    retried = post(client, path + "/retry")
    assert retried.status_code == 200 and retried.json()["status"] == "queued"
    with connect() as db:
        new = worker.claim(db)
    assert new["attempt"] == 2 and new["lease_token"] != old["lease_token"]
    spatial_jobs.run_job(old)
    assert client.get(P + "/analyses/" + jid).status_code == 409
    spatial_jobs.run_job(new)
    assert result(client, jid)["context"] == initial
    assert branch_info(client, P)[0] == initial


def test_queued_shadow_from_previous_engine_requires_new_run(client):
    jid = queue(client, "shadow_screening")
    with connect() as db:
        db.execute(
            """UPDATE spatial_runs SET fingerprint=jsonb_set(fingerprint,'{engine_version}',
               to_jsonb('1.0+postgis.' || postgis_lib_version())) WHERE id=%s""", (jid,)
        )
    assert worker.run_one()
    path = P + "/jobs/" + jid
    assert client.get(path).json()["error_code"] == "ENGINE_VERSION_CHANGED"
    assert post(client, path + "/retry").status_code == 409
    assert client.get(P + "/analyses/" + jid).status_code == 409
    assert result(client, queue(client, "shadow_screening"))["fingerprint"]["engine_version"].startswith("1.1+")
