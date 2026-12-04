"""A transform measured on one PDF sheet must never place a different sheet."""

from uuid import uuid4

import pytest

from services.backend.app.store import ROOT, connect
from services.backend.tests.test_import_flow import (
    activate,
    apply,
    branch_info,
    draft,
    new_project,
    result,
    start,
    upload,
)
from services.backend.tests.test_projects import write


def calibration_for(client, project, source):
    context, _ = branch_info(client, project)
    scene = client.get(project + "/scenes/" + context["scene_revision_id"]).json()
    return {
        "calibration_version_id": str(uuid4()),
        "source_version_id": source["source_version_id"],
        "frame_version_id": scene["frame_version_id"],
        "model": "similarity_2d",
        "source_unit": "pt" if source["kind"] == "pdf" else "px",
        "source_axis": "y_down",
        "status": "confirmed",
        "evidence_ids": [],
        "control_points": [
            {"source": [0, 0], "target": [10, 50]},
            {"source": [100, 0], "target": [20, 50]},
        ],
        "matrix_row_major": [0.1, 0, 10, 0, -0.1, 50, 0, 0, 1],
        "residual_m": None,
    }


def test_only_calibrated_pdf_page_can_reach_scene(client):
    project = new_project(client)
    data = (ROOT / "fixtures/imports/documents/garden-notes.pdf").read_bytes()
    source = upload(client, project, "garden-notes.pdf", "application/pdf", "pdf", data)
    sid = source["source_version_id"]
    before = branch_info(client, project)
    _, uncalibrated = result(client, project, start(client, project, sid))
    assert all(c["entity"] is None for c in uncalibrated)

    body = calibration_for(client, project, source)
    path = project + "/calibrations"
    for bad_page in ({}, {"page": None}, {"page": 3}):
        denied = write(client, "POST", path, {**body, **bad_page})
        assert (denied.status_code, denied.json()["code"]) == (422, "INVALID_CALIBRATION_PAGE")
    cid = body["calibration_version_id"]
    assert client.get(path + "/" + cid).status_code == 404
    saved = write(client, "POST", path, {**body, "page": 1})
    assert saved.status_code == 201, saved.text
    assert client.get(path + "/" + cid).json()["page"] == 1

    job = start(client, project, sid, cid)
    report, candidates = result(client, project, job)
    assert report["candidate_entity_count"] == 1
    outlines = {}
    for candidate in candidates:
        if candidate["feature"]["layer"] == "page_outline":
            evidence_id = candidate["feature"]["evidence_id"]
            anchor = client.get(project + "/evidence/" + evidence_id).json()
            assert anchor["source_version_id"] == sid
            outlines[anchor["page"]] = candidate
    assert set(outlines) == {1, 2}
    assert outlines[1]["entity"] and outlines[2]["entity"] is None
    assert branch_info(client, project) == before

    active = activate(client, project, sid, cid)
    wrong = draft(client, project, job, outlines[2], active)
    assert (wrong.status_code, wrong.json()["code"]) == (422, "INVALID_SELECTION")
    receipt = apply(client, project, draft(client, project, job, outlines[1], active))
    scene = client.get(project + "/scenes/" + receipt["scene_revision_id"]).json()
    assert [e["entity_id"] for e in scene["entities"]] == [outlines[1]["entity"]["entity_id"]]
    # Authoring fixture defines page one's CropBox as 408 by 300 points.
    # At 0.1 m/pt only this page has a measured footprint of 1,224 m².
    with connect() as db:
        record = db.execute(
            """SELECT ST_Area(v.shape) AS area FROM scene_entities s
               JOIN entity_versions v USING (project_id, entity_id, version_id)
               WHERE s.project_id=%s AND s.scene_revision_id=%s""",
            (source["project_id"], receipt["scene_revision_id"]),
        ).fetchone()
    assert record["area"] == pytest.approx(1224)


def test_image_rejects_pdf_page_binding(client):
    project = new_project(client)
    data = (ROOT / "fixtures/imports/documents/garden-plan.png").read_bytes()
    image = upload(client, project, "garden-plan.png", "image/png", "image", data)
    body = calibration_for(client, project, image)
    rejected = write(client, "POST", project + "/calibrations", {**body, "page": 1})
    assert (rejected.status_code, rejected.json()["code"]) == (422, "INVALID_CALIBRATION_PAGE")
    saved = write(client, "POST", project + "/calibrations", body)
    assert saved.status_code == 201, saved.text


@pytest.mark.parametrize("legacy_page", [None, 2], ids=["unscoped", "different-sheet"])
def test_stored_pdf_entity_requires_its_own_evidence_page(client, legacy_page):
    project = new_project(client)
    data = (ROOT / "fixtures/imports/documents/garden-notes.pdf").read_bytes()
    source = upload(client, project, "garden-notes.pdf", "application/pdf", "pdf", data)
    sid = source["source_version_id"]
    result(client, project, start(client, project, sid))
    calibration = {**calibration_for(client, project, source), "page": 1}
    cid = calibration["calibration_version_id"]
    assert write(client, "POST", project + "/calibrations", calibration).status_code == 201
    job = start(client, project, sid, cid)
    _, candidates = result(client, project, job)
    outline = next(c for c in candidates if c["feature"]["key"] == "p1-page_outline-1")
    assert outline["entity"] is not None
    active = activate(client, project, sid, cid)
    before = branch_info(client, project)

    # Simulate historical persisted records from the source-wide projection. The
    # scene candidate exists; its page-one anchor still records its real origin.
    with connect() as db:
        db.execute(
            """UPDATE calibrations SET document = CASE WHEN %s::integer IS NULL
               THEN document - 'page' ELSE jsonb_set(document, '{page}', to_jsonb(%s::int)) END
               WHERE project_id=%s AND id=%s""",
            (legacy_page, legacy_page, source["project_id"], cid),
        )
        db.execute(
            """UPDATE import_candidates SET document=document #- '{feature,attributes,page}'
               WHERE project_id=%s AND id=%s""",
            (source["project_id"], outline["candidate_id"]),
        )
    rejected = draft(client, project, job, outline, active)
    assert (rejected.status_code, rejected.json()["code"]) == (422, "INVALID_CALIBRATION_PAGE")
    assert branch_info(client, project) == before
