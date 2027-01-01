"""Real source bytes, object store, isolated parsers and fenced PostGIS transactions."""

import hashlib
from uuid import uuid4

import pytest

from services.backend.app import import_jobs, worker
from services.backend.app.adapters import CURRENT_VERSIONS
from services.backend.app.store import ROOT, connect
from services.backend.tests.test_projects import CREATE, PROJECTS, write


def new_project(client):
    p = write(client, "POST", PROJECTS, CREATE)
    assert p.status_code == 201, p.text
    return PROJECTS + "/" + p.json()["project_id"]


def reserve(client, p, name, mime, kind, data, synthetic=True):
    req = {
        "name": name,
        "kind": kind,
        "mime_type": mime,
        "synthetic": synthetic,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    return write(client, "POST", p + "/uploads", req)


def upload(client, p, name, mime, kind, data, *, synthetic=True):
    r = reserve(client, p, name, mime, kind, data, synthetic)
    assert r.status_code == 201, r.text
    sess = r.json()
    resp = client.put(
        sess["upload_url"],
        content=data,
        headers={"Content-Type": "application/octet-stream", "Idempotency-Key": str(uuid4())},
    )
    assert resp.status_code == 200, resp.text
    resp = write(
        client,
        "POST",
        p + "/uploads/finalize",
        {"upload_id": sess["upload_id"], "sha256": hashlib.sha256(data).hexdigest()},
    )
    assert resp.status_code == 200, resp.text
    src = resp.json()
    link = client.get(p + "/sources/" + src["source_version_id"] + "/download").json()
    original = client.get(link["download_url"])
    assert original.status_code == 200 and original.content == data
    return src


def start(client, p, sid, cal=None, mid=None):
    res = write(
        client,
        "POST",
        p + "/imports",
        {"source_version_id": sid, "calibration_version_id": cal, "mapping_profile_id": mid},
    )
    assert res.status_code == 202, res.text
    return res.json()["job_id"]


def result(client, p, jid):
    url = p + "/jobs/" + jid
    job = client.get(url).json()
    while job["status"] == "queued":
        assert worker.run_one(), (
            "Import is queued but the test worker found no available job."
        )
        job = client.get(url).json()
    assert job["status"] == "succeeded", job["error_code"] or job["status"]
    root = p + "/imports/" + jid
    return client.get(root).json(), client.get(root + "/candidates").json()["items"]


def test_import_result_after_another_queued_job(client):
    project = new_project(client)
    jobs = []
    for name in ("north", "south"):
        source = upload(
            client,
            project,
            name + ".csv",
            "text/csv",
            "csv",
            f"plot,count\n{name},2\n".encode(),
        )
        jobs.append(start(client, project, source["source_version_id"]))
    earlier, later = sorted(jobs)
    result(client, project, later)
    assert client.get(project + "/jobs/" + earlier).json()["status"] == "succeeded"


def branch_info(client, p):
    r = client.get(p + "/branches/branch_main")
    ctx = client.get(p + "/contexts/" + r.json()["active_review_context_id"]).json()
    return ctx, r.headers["etag"]


def activate(client, p, src, cal=None, mid=None):
    ctx, etag = branch_info(client, p)
    manifest = client.get(p + "/source-manifests/" + ctx["source_manifest_version_id"]).json()
    manifest.update(
        source_manifest_version_id=str(uuid4()),
        source_version_ids=[*manifest["source_version_ids"], src],
        calibration_version_ids=[cal] if cal else [],
        mapping_profile_versions=[mid] if mid else [],
    )
    assert write(client, "POST", p + "/source-manifests", manifest).status_code == 201
    versions = {
        k: v for k, v in ctx.items() if k.endswith("_version_id") or k == "scene_revision_id"
    }
    versions.update(
        source_manifest_version_id=manifest["source_manifest_version_id"],
        base_review_context_id=ctx["review_context_id"],
    )
    response = write(client, "PUT", p + "/branches/branch_main/context", versions, etag=etag)
    assert response.status_code == 200, response.text
    assert response.json()["head_revision_id"] == ctx["scene_revision_id"]
    return response.json()["active_review_context_id"]


def draft(client, p, jid, candidate, ctx):
    return write(
        client,
        "POST",
        p + "/imports/" + jid + "/change-sets",
        {
            "import_result_id": jid,
            "selected_candidate_ids": [candidate["candidate_id"]],
            "base_review_context_id": ctx,
        },
    )


def apply(client, p, draft_response):
    assert draft_response.status_code == 201, draft_response.text
    change = draft_response.json()["change_set_id"]
    preview = write(client, "POST", p + "/change-sets/" + change + "/preview", None)
    assert preview.status_code == 200, preview.text
    body = {
        k: preview.json()[k]
        for k in ("preview_id", "payload_sha256", "candidate_sha256", "base_review_context_id")
    }
    res = write(
        client,
        "POST",
        p + "/branches/branch_main/change-sets/" + change + "/apply",
        {**body, "acknowledged_finding_ids": []},
        etag=branch_info(client, p)[1],
    )
    assert res.status_code == 200, res.text
    return res.json()


@pytest.mark.parametrize(
    "folder,name,kind,mime",
    [
        ("documents", "garden-notes.pdf", "pdf", "application/pdf"),
        ("documents", "scanned-plan.pdf", "pdf", "application/pdf"),
        ("documents", "garden-plan.png", "image", "image/png"),
        ("dxf", "landscape-mm.dxf", "dxf", "image/vnd.dxf"),
        ("ifc", "landscape-mm.ifc", "ifc", "application/x-step"),
    ],
)
def test_real_file_flow(client, folder, name, kind, mime):
    p = new_project(client)
    other = new_project(client)
    data = (ROOT / "fixtures/imports" / folder / name).read_bytes()
    source = upload(client, p, name, mime, kind, data)
    sid = source["source_version_id"]
    assert source["sha256"] == hashlib.sha256(data).hexdigest() and source["size_bytes"] == len(
        data
    )
    assert upload(client, p, "same-bytes-" + name, mime, kind, data)["source_version_id"] == sid
    before, etag = branch_info(client, p)
    jid = start(client, p, sid)
    parsed, candidates = result(client, p, jid)
    assert start(client, p, sid) == jid
    assert parsed["source_version_id"] == sid and branch_info(client, p) == (before, etag)
    for suffix in ("/sources/" + sid, "/jobs/" + jid, "/imports/" + jid + "/candidates"):
        assert client.get(other + suffix).status_code == 404
        assert (
            client.get(p + suffix, headers={"Authorization": "Bearer local-viewer"}).status_code
            == 403
        )
    if kind in ("pdf", "image"):
        assert parsed["calibration_required"] and all(c["entity"] is None for c in candidates)
        quotes = [
            client.get(p + "/evidence/" + c["feature"]["evidence_id"]).json() for c in candidates
        ]
        wanted = "REVIEW DRAINAGE" if name == "garden-notes.pdf" else "NORTH"
        assert any(
            wanted in (v["quote"] or "").upper()
            and v["page"] >= 1
            and v["source_version_id"] == sid
            for v in quotes
        )
        if kind == "pdf":
            return
        frame = client.get(p + "/scenes/" + before["scene_revision_id"]).json()["frame_version_id"]
        cal = str(uuid4())
        mid = str(uuid4())
        body = {
            "calibration_version_id": cal,
            "source_version_id": sid,
            "frame_version_id": frame,
            "model": "similarity_2d",
            "source_unit": "px",
            "source_axis": "y_down",
            "status": "confirmed",
            "evidence_ids": [],
            "matrix_row_major": [0, 0.1, 2, 0.1, 0, 4, 0, 0, 1],
            "control_points": [
                {"source": [0, 0], "target": [2, 4]},
                {"source": [100, 0], "target": [2, 14]},
                {"source": [0, 100], "target": [12.3, 4]},
            ],
            "residual_m": None,
        }
        r = write(client, "POST", p + "/calibrations", body)
        assert r.status_code == 201, r.text
        assert r.json()["residual_m"] == pytest.approx(0.3 / (3**0.5))
        mp = {
            "mapping_profile_id": mid,
            "version": mid,
            "source_kind": "image",
            "entries": [
                {
                    "source_path": "page_outline",
                    "target_field": "zone",
                    "source_unit": "px",
                    "target_unit": "m",
                }
            ],
        }
        assert write(client, "POST", p + "/mapping-profiles", mp).status_code == 201
        jid = start(client, p, sid, cal, mid)
        parsed, candidates = result(client, p, jid)
        candidate = next(c for c in candidates if c["entity"])
        assert candidate["entity"]["geometry"]["rings"][0][:3] == [[2, 4], [2, 76], [38, 76]]
        assert candidate["entity"]["kind"] == "zone"
    else:
        cal = mid = None
        assert parsed["status"] == "partial" and parsed["unsupported_count"] >= 1
        if kind == "dxf":
            candidate = next(c for c in candidates if c["feature"]["key"] == "35")
            assert candidate["entity"]["geometry"]["coordinates"] == [[1, 1], [11, 1]]
        else:
            candidate = next(
                c for c in candidates if c["entity"] and c["entity"]["canonical_geometry_asset"]
            )
            ent = candidate["entity"]
            asset = ent["canonical_geometry_asset"]
            raw = client.get(p + "/geometry-assets/" + asset["asset_id"] + "/content")
            assert (
                raw.content.startswith(b"ISO-10303-21;")
                and hashlib.sha256(raw.content).hexdigest() == asset["sha256"]
            )
            mesh = client.get(
                p + "/geometry-assets/" + ent["derived_mesh_asset_id"] + "/content"
            ).json()
            assert len(mesh["vertices"]) == 8 and len(mesh["triangles"]) == 12
            assert (
                client.get(other + "/geometry-assets/" + asset["asset_id"] + "/content").status_code
                == 404
            )
    assert (
        draft(client, p, jid, candidate, before["review_context_id"]).json()["code"]
        == "SOURCE_MANIFEST_REQUIRED"
    )
    ctx = activate(client, p, sid, cal, mid)
    receipt = apply(client, p, draft(client, p, jid, candidate, ctx))
    entity = client.get(p + "/scenes/" + receipt["scene_revision_id"]).json()["entities"][0]
    assert (
        entity["entity_id"] == candidate["entity"]["entity_id"]
        and entity["vertical"]["status"] == "unknown"
    )
    assert (
        draft(client, p, jid, candidate, receipt["review_context_id"]).json()["code"]
        == "SOURCE_ELEMENT_EXISTS"
    )
    anchor = client.get(p + "/evidence/" + entity["evidence_ids"][0]).json()
    assert (anchor["source_version_id"], anchor["import_result_id"], anchor["candidate_id"]) == (
        sid,
        jid,
        candidate["candidate_id"],
    )


def test_versioned_dxf_reimport_preserves_old_evidence(client, monkeypatch):
    p = new_project(client)
    name = "text-alignment-m.dxf"
    data = (ROOT / "fixtures/imports/dxf" / name).read_bytes()
    sid = upload(client, p, name, "image/vnd.dxf", "dxf", data)["source_version_id"]
    branch = branch_info(client, p)

    # An old API instance enqueues v1; a worker deployed after the upgrade picks it up.
    with monkeypatch.context() as patch:
        patch.setitem(CURRENT_VERSIONS, "dxf", 1)
        old = start(client, p, sid)
    old_result, old_candidates = result(client, p, old)
    old_text = next(c["feature"] for c in old_candidates if c["feature"]["label"] == "보행 폭 2m")
    assert old_text["attributes"]["source_anchor"] == [0, 0]
    old_anchor = client.get(p + "/evidence/" + old_text["evidence_id"]).json()
    # Historic documents predate the metadata field and must not be rewritten on read.
    with connect() as db:
        db.execute(
            "UPDATE import_results SET document=document-'adapter_version' WHERE id=%s", (old,)
        )

    new = start(client, p, sid)
    assert new != old and start(client, p, sid) == new
    new_result, new_candidates = result(client, p, new)
    assert start(client, p, sid) == new
    assert (
        old_result["adapter_version"] == 1
        and new_result["adapter_version"] == CURRENT_VERSIONS["dxf"]
    )
    assert client.get(p + "/jobs/" + old).json()["adapter_version"] == 1
    assert (
        client.get(p + "/jobs/" + new).json()["adapter_version"]
        == CURRENT_VERSIONS["dxf"]
    )
    new_text = next(c["feature"] for c in new_candidates if c["feature"]["label"] == "보행 폭 2m")
    assert new_text["attributes"]["source_anchor"] == [53, 27]
    new_anchor = client.get(p + "/evidence/" + new_text["evidence_id"]).json()
    assert new_text["key"] == old_text["key"] == old_anchor["locator"] == new_anchor["locator"]
    assert (old_anchor["import_result_id"], new_anchor["import_result_id"]) == (old, new)
    assert old_anchor["source_version_id"] == new_anchor["source_version_id"] == sid
    assert client.get(p + "/imports/" + old).json() == old_result
    assert client.get(p + "/imports/" + old + "/candidates").json()["items"] == old_candidates
    assert client.get(p + "/evidence/" + old_text["evidence_id"]).json() == old_anchor
    with connect() as db:
        historical = db.execute("SELECT document FROM import_results WHERE id=%s", (old,)).fetchone()
        assert "adapter_version" not in historical["document"]
    assert branch_info(client, p) == branch


def test_failed_cancelled_or_expired_attempt_cannot_publish(client):
    p = new_project(client)
    raw = b"%PDF-1.7\ninvalid"
    src = upload(client, p, "broken.pdf", "application/pdf", "pdf", raw)
    sid = src["source_version_id"]
    jid = start(client, p, sid)
    before = branch_info(client, p)
    with connect() as db:
        old = worker.claim(db)
    assert old["job_id"] == jid
    with connect() as db:
        db.execute(
            "UPDATE jobs SET lease_until=clock_timestamp()+interval '1 second' WHERE job_id=%s",
            (jid,),
        )
    import_jobs.heartbeat(old, "parsing")
    with connect() as db:
        assert db.execute(
            "SELECT lease_until > clock_timestamp()+interval '30 seconds' AS renewed FROM jobs WHERE job_id=%s",
            (jid,),
        ).fetchone()["renewed"]
    assert (
        write(client, "POST", p + "/jobs/" + jid + "/cancel", {"reason": "입력 재검토"}).status_code
        == 200
    )
    with pytest.raises(import_jobs.LeaseLost):
        import_jobs.heartbeat(old, "parsing")
    with pytest.raises(import_jobs.LeaseLost), connect() as db:
        import_jobs.complete(db, old, error="PARSER_FAILED")
    assert write(client, "POST", p + "/jobs/" + jid + "/retry", None).status_code == 200
    with connect() as db:
        second = worker.claim(db)
    assert second["lease_token"] != old["lease_token"]
    with connect() as db:
        db.execute(
            "UPDATE jobs SET lease_until=clock_timestamp()-interval '1 ms' WHERE job_id=%s", (jid,)
        )
    valid_projection = {
        "items": [],
        "unsupported_count": 0,
        "warnings": [],
        "unit": "pt",
        "metres_per_unit": None,
        "axis": "y_down",
    }
    with pytest.raises(import_jobs.LeaseLost), connect() as db:
        import_jobs.complete(db, second, valid_projection)
    assert client.get(p + "/imports/" + jid).status_code == 404
    assert worker.run_one()
    job = client.get(p + "/jobs/" + jid).json()
    assert job["status"] == "failed" and job["error_code"] == "PDF_CORRUPT" and job["attempt"] == 3
    assert start(client, p, sid) == jid and branch_info(client, p) == before
    with connect() as db:
        history = db.execute(
            "SELECT state FROM import_attempts WHERE job_id=%s ORDER BY attempt", (jid,)
        ).fetchall()
        assert [row["state"] for row in history] == ["cancelled", "expired", "failed"]


def test_upload_and_policy_rejections(client):
    p = new_project(client)
    assert write(client, "PATCH", p, {"data_policy": "synthetic_only"}).status_code == 200
    data = b"not an image"
    assert reserve(client, p, "a.png", "image/png", "image", data, False).status_code == 403
    s = reserve(client, p, "a.png", "image/png", "image", data).json()
    for wrong in (data, b"abc"):
        r = client.put(s["upload_url"], content=wrong, headers={"Idempotency-Key": str(uuid4())})
        assert r.status_code == 422
    r = write(
        client,
        "POST",
        p + "/uploads/finalize",
        {"upload_id": s["upload_id"], "sha256": hashlib.sha256(data).hexdigest()},
    )
    assert r.status_code == 422


def test_revision_history_and_policy_tightening(client):
    p = new_project(client)
    files = ROOT / "fixtures/imports/dxf"
    old_bytes = (files / "landscape-m.dxf").read_bytes()
    # Exercise a production-policy declaration with a locally authored test drawing.
    original = upload(client, p, "layout.dxf", "image/vnd.dxf", "dxf", old_bytes, synthetic=False)
    revision = upload(
        client,
        p,
        "layout.dxf",
        "image/vnd.dxf",
        "dxf",
        (files / "landscape-mm.dxf").read_bytes(),
        synthetic=False,
    )
    sid = original["source_version_id"]
    assert revision["source_version_id"] != sid
    ticket = client.get(p + "/sources/" + sid + "/download").json()
    assert client.get(ticket["download_url"]).content == old_bytes
    jid = start(client, p, sid)
    assert write(client, "PATCH", p, {"data_policy": "synthetic_only"}).status_code == 200
    assert worker.run_one()
    assert client.get(p + "/jobs/" + jid).json()["error_code"] == "SOURCE_POLICY_DENIED"
    assert client.get(p + "/imports/" + jid).status_code == 404
    assert write(client, "PATCH", p, {"data_policy": "external_ai_disabled"}).status_code == 200
    assert write(client, "POST", p + "/jobs/" + jid + "/retry", None).status_code == 200
    _, candidates = result(client, p, jid)
    candidate = next(c for c in candidates if c["feature"]["key"] == "35")
    ctx = activate(client, p, sid)
    saved = draft(client, p, jid, candidate, ctx)
    assert saved.status_code == 201
    assert write(client, "PATCH", p, {"data_policy": "synthetic_only"}).status_code == 200
    assert draft(client, p, jid, candidate, ctx).status_code == 403
    preview = write(
        client, "POST", p + "/change-sets/" + saved.json()["change_set_id"] + "/preview", None
    )
    assert preview.status_code == 403 and branch_info(client, p)[0]["review_context_id"] == ctx
