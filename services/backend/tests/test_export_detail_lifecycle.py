"""Detailed export lifecycle on real PostGIS, storage and synthetic CAD bytes."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import ezdxf
import pytest

from services.backend.app import detail_glb, export_detail, site_review
from services.backend.app.store import connect
from services.backend.tests.test_cad_buildings import bytes_of, drawing
from services.backend.tests.test_cad_closure import line
from services.backend.tests.test_collaboration_exports import drain, ok
from services.backend.tests.test_detail_glb import Inspection
from services.backend.tests.test_import_flow import (
    apply,
    branch_info,
    new_project,
    upload,
)
from services.backend.tests.test_projects import write
from services.backend.tests.test_reimport import manual
from services.backend.tests.test_site_review import _publish, confirm, sheet
from services.backend.tests.test_site_trees import drawings, plant


def request_for(client, project):
    ctx, _ = branch_info(client, project)
    return {
        "review_context_id": ctx["review_context_id"],
        "format": "glb",
        "template_version": "p6-v1",
        "check_run_ids": [],
        "analysis_run_ids": [],
        "quantity_run_id": None,
        "include_sections": [],
        "detail_glb": {"scene_revision_id": ctx["scene_revision_id"]},
    }


def assume(client, project, metres):
    revision = branch_info(client, project)[0]["scene_revision_id"]
    (building,) = ok(client.get(project + "/scenes/" + revision))["entities"]
    command = {
        "type": "set_property",
        "entity_id": building["entity_id"],
        "requirement_ids": [],
        "property": {
            "key": "floor_height_m",
            "unit": "m",
            "state": "assumed",
            "value": metres,
            "evidence_ids": [],
        },
    }
    apply(client, project, manual(client, project, [command]))
    return request_for(client, project)


@pytest.fixture
def site(client):
    p = new_project(client)
    base = drawing()
    # The helper publishes a single mapped candidate. Omit a site limit
    # deliberately so the export must not invent one from the building.
    line(base, closed=True, number="417", floor="7F")
    _publish(client, p, base, [(0, 0), (1000, 0), (0, 1000)])
    unconfirmed = request_for(client, p)
    body = assume(client, p, 3)
    drain()
    return p, body, unconfirmed


def bind_drawings(client, project, *, attach=True):
    primary, comparison = drawings(ezdxf.units.MM)
    for doc in (primary, comparison):
        plant(
            doc.modelspace(), (7000, 2500), spec="H4.1xW2.4", xscale=2000, yscale=2000
        )
    binding = {}
    for role, doc in zip(
        site_review.ROLES[1:], (drawing(), primary, comparison, drawing()), strict=True
    ):
        sheet(doc, role)
        doc.modelspace().add_text(role)
        # Mark a synthetic file protected to exercise the policy guard after export.
        binding[role] = upload(
            client,
            project,
            role + ".dxf",
            "image/vnd.dxf",
            "dxf",
            bytes_of(doc),
            synthetic=role != "planting",
        )["source_version_id"]
    if attach:
        confirm(client, project, binding)
    return binding


def run(client, p, body, key=None):
    return ok(write(client, "POST", p + "/exports", body, key=key), 202)


def download(client, p, rid):
    path = p + "/artifacts/" + rid
    artifact = ok(client.get(path))
    ticket = ok(client.get(path + "/download"))["download_url"]
    file = client.get(ticket)
    assert file.status_code == 200
    assert file.headers["content-type"] == "model/gltf-binary"
    assert "groundcheck-detail" in file.headers["content-disposition"]
    assert hashlib.sha256(file.content).hexdigest() == artifact["sha256"]
    result = Inspection(file.content)
    assert result.info["detail_manifest"] == artifact["input_manifest"]["detail_glb"]
    return result, ticket


def test_inputs_are_confirmed_complete_and_project_scoped(client, site):
    p, body, unconfirmed = site
    other = new_project(client)
    foreign = bind_drawings(client, other, attach=False)

    def reject(doc, code, status=422):
        res = write(client, "POST", p + "/exports", doc)
        assert res.status_code == status, res.text
        assert res.json()["code"] == code

    reject(unconfirmed, "DETAIL_HEIGHT_REQUIRED")
    for key in ("check_run_ids", "analysis_run_ids", "quantity_run_id"):
        reject({k: v for k, v in body.items() if k != key}, "INVALID_INPUT")
    reject({**body, "format": "pdf"}, "DETAIL_FORMAT")
    reject({**body, "detail_glb": unconfirmed["detail_glb"]}, "REVIEW_VERSION_MISMATCH")
    details = body["detail_glb"]
    reject(
        {**body, "detail_glb": {**details, "landscape": {"primary": "x"}}},
        "INVALID_INPUT",
    )
    foreign_request = {**body, "detail_glb": {**details, "landscape": foreign}}
    assert write(client, "POST", p + "/exports", foreign_request).status_code == 404
    assert ok(client.get(p + "/exports"))["items"] == []


def test_unique_export_across_races_snapshot_edit_and_standard_output(client, site):
    p, body, _ = site
    before = branch_info(client, p)
    key = str(uuid4())
    with ThreadPoolExecutor(3) as pool:
        jobs = list(
            pool.map(lambda k: run(client, p, body, k), (key, key, str(uuid4())))
        )
    assert jobs[0] == jobs[1] == jobs[2]
    job = jobs[0]
    rid = job["job_id"]
    assert job["export_variant"] == "detail_glb" and job["status"] == "queued"
    assert len(ok(client.get(p + "/exports"))["items"]) == 1
    standard = {k: v for k, v in body.items() if k != "detail_glb"}
    assert write(client, "POST", p + "/exports", standard, key=key).status_code == 409
    regular = run(client, p, standard)
    assert regular["job_id"] != rid and "export_variant" not in regular
    assert branch_info(client, p) == before
    updated = assume(client, p, 3.2)
    new_id = run(client, p, updated)["job_id"]
    assert new_id != rid
    after = branch_info(client, p)
    drain()
    original, _ = download(client, p, rid)
    latest, _ = download(client, p, new_id)
    for model, height, doc in ((original, 21, body), (latest, 22.4, updated)):
        (node,) = model.doc["nodes"]
        assert node["extras"]["height_m"] == pytest.approx(height)
        assert model.info["scene_revision_id"] == doc["detail_glb"]["scene_revision_id"]
        assert model.info["detail_manifest"]["scope"] == "buildings"
        assert model.info["source_anchors"]
    regular_info = ok(client.get(p + "/artifacts/" + regular["job_id"]))
    assert "detail_glb" not in regular_info["input_manifest"]
    assert run(client, p, body)["job_id"] == rid
    assert branch_info(client, p) == after


def test_landscape_revalidates_cached_basis_and_access_after_download(
    client, site, monkeypatch
):
    p, body, _ = site
    binding = bind_drawings(client, p)
    body = request_for(client, p)
    details = {**body["detail_glb"], "landscape": binding}
    campus = {**body, "detail_glb": details}
    dup = {**binding, "green": binding["facility"]}
    invalid = {**body, "detail_glb": {**details, "landscape": dup}}
    assert (
        write(client, "POST", p + "/exports", invalid).json()["code"] == "SITE_FILE_SET"
    )
    rid = run(client, p, campus)["job_id"]
    original = site_review.review

    def stale(*args, **kwargs):
        return {**original(*args, **kwargs), "calibration_id": "another-calibration"}

    with monkeypatch.context() as patch:
        patch.setattr(site_review, "review", stale)
        drain()
    assert ok(client.get(p + "/jobs/" + rid))["error_code"] == "REVIEW_VERSION_MISMATCH"
    assert client.get(p + "/artifacts/" + rid).status_code == 404
    rid2 = run(client, p, campus)["job_id"]
    assert rid2 != rid
    assert run(client, p, body)["job_id"] != rid2
    drain()
    result, ticket = download(client, p, rid2)
    manifest = result.info["detail_manifest"]
    assert manifest["scope"] == "campus" and manifest["site_sha256"]
    assert {
        s["role"]: s["source_version_id"] for s in manifest["source_versions"][1:]
    } == binding
    assert result.info["site"]["ground_state"] == "withheld_no_site_boundary"
    (tree,) = [
        n["extras"] for n in result.doc["nodes"] if n["extras"]["kind"] == "tree"
    ]
    assert tree["xy"] == pytest.approx([7, 2.5])
    assert run(client, p, campus)["job_id"] == rid2
    ok(write(client, "PATCH", p, {"data_policy": "synthetic_only"}))
    assert client.get(ticket).status_code == 403
    assert write(client, "POST", p + "/exports", campus).status_code == 403
    assert rid2 not in {j["job_id"] for j in ok(client.get(p + "/exports"))["items"]}


def test_site_reader_and_export_worker_must_agree_before_reuse_or_publish(
    client, site, monkeypatch
):
    from services.backend.app import site_editions, source_objects

    p, _, _ = site
    binding = bind_drawings(client, p)
    body = request_for(client, p)
    body["detail_glb"]["landscape"] = binding
    rev = body["detail_glb"]["scene_revision_id"]
    url = p + "/scenes/" + rev + "/landscape"
    params = {**binding, "review_context_id": body["review_context_id"]}
    parser = site_review.import_jobs.parse_isolated
    reads = []

    def truncated(*args):
        result = parser(*args)
        reads.append(result["annex"].pop("street"))
        return result

    site_review._layers.cache_clear()
    with monkeypatch.context() as patch:
        patch.setattr(site_review.import_jobs, "parse_isolated", truncated)
        for _ in range(2):
            reply = client.get(url, params=params)
            assert (reply.status_code, reply.json()["code"]) == (
                503,
                "SITE_PLAN_VERSION",
            )
        assert len(reads) == 2 and site_review._layers.cache_info().currsize == 0
    assert ok(client.get(url, params=params))["layers"]["annex"]["street"] == reads[0]

    rid = run(client, p, body)["job_id"]
    path = p + "/jobs/" + rid
    uploads = []
    with monkeypatch.context() as patch:
        patch.setattr(site_editions, "ANNEX_VIEW", "other-worker-edition")
        patch.setattr(source_objects, "put_blob", lambda *args: uploads.append(True))
        drain()
    assert not uploads
    assert ok(client.get(path))["error_code"] == "SITE_PLAN_VERSION"
    assert client.get(p + "/artifacts/" + rid).status_code == 404
    ok(write(client, "POST", path + "/retry", None))
    drain()
    result, _ = download(client, p, rid)
    assert result.info["site"]["annex"]["street"] == reads[0]
    assert run(client, p, body)["job_id"] == rid


def test_errors_cancellation_retry_and_revocation_never_publish_partial_glb(
    client, site, monkeypatch
):
    p, body, _ = site
    rid = run(client, p, body)["job_id"]
    path = p + "/jobs/" + rid
    artifact = p + "/artifacts/" + rid

    def invalid(*args):
        raise ValueError("not a valid GLB")

    with monkeypatch.context() as patch:
        patch.setattr(detail_glb, "glb", invalid)
        drain()
    assert ok(client.get(path))["error_code"] == "EXPORT_RENDER_FAILED"
    assert client.get(artifact).status_code == 404
    render = export_detail.render

    def interrupt(*args):
        result = render(*args)
        ok(write(client, "POST", path + "/cancel", {"reason": "검토 보류"}))
        return result

    ok(write(client, "POST", path + "/retry", None))
    with monkeypatch.context() as patch:
        patch.setattr(export_detail, "render", interrupt)
        drain()
    assert ok(client.get(path))["status"] == "cancelled"
    assert client.get(artifact).status_code == 404
    ok(write(client, "POST", path + "/retry", None))
    drain()
    download(client, p, rid)
    changed = assume(client, p, 3.3)
    blocked = run(client, p, changed)["job_id"]

    def revoke(*args):
        result = render(*args)
        with connect() as db:
            db.execute(
                "UPDATE memberships SET role='viewer' WHERE project_id=%s AND user_id='local-editor'",
                (p.rsplit("/", 1)[1],),
            )
        return result

    monkeypatch.setattr(export_detail, "render", revoke)
    drain()
    assert ok(client.get(p + "/jobs/" + blocked))["error_code"] == "FORBIDDEN"
    assert client.get(p + "/artifacts/" + blocked).status_code == 404
