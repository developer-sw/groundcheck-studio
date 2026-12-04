"""Exercise recalibrating an already accepted IFC element through the public commands."""

from uuid import uuid4

import pytest

from services.backend.app.store import ROOT, connect
from services.backend.tests.test_import_flow import (
    apply,
    branch_info,
    draft,
    new_project,
    result,
    start,
    upload,
)
from services.backend.tests.test_projects import state, write


def pin(client, project, sid, calibration):
    context, etag = state(client, project)
    manifest = client.get(
        project + "/source-manifests/" + context["source_manifest_version_id"]
    ).json()
    manifest.update(
        source_manifest_version_id=str(uuid4()),
        source_version_ids=list(dict.fromkeys([*manifest["source_version_ids"], sid])),
        calibration_version_ids=[calibration] if calibration else [],
    )
    assert write(client, "POST", project + "/source-manifests", manifest).status_code == 201
    context["source_manifest_version_id"] = manifest["source_manifest_version_id"]
    saved = write(client, "PUT", project + "/branches/branch_main/context", context, etag=etag)
    assert saved.status_code == 200, saved.text
    return saved.json()["active_review_context_id"]


def undo(client, project, receipt):
    context, _ = branch_info(client, project)
    response = write(
        client,
        "POST",
        project + "/branches/branch_main/undo-proposals",
        {
            "receipt_id": receipt["receipt_id"],
            "base_review_context_id": context["review_context_id"],
        },
    )
    return apply(client, project, response)


def manual(client, project, commands):
    ctx, _ = branch_info(client, project)
    return write(
        client,
        "POST",
        project + "/change-sets",
        {
            "change_set_id": str(uuid4()),
            "project_id": ctx["project_id"],
            "branch_id": "branch_main",
            "base_scene_revision_id": ctx["scene_revision_id"],
            "base_review_context_id": ctx["review_context_id"],
            "origin": "manual",
            "commands": commands,
            "evidence_ids": [],
            "reason": "검수자의 현장 변경",
        },
    )


@pytest.fixture()
def imported(client, request):
    project = new_project(client)
    data = (ROOT / "fixtures/imports/ifc/landscape-mm.ifc").read_bytes()
    source = upload(
        client,
        project,
        "landscape-mm.ifc",
        "application/x-step",
        "ifc",
        data,
        synthetic=getattr(request, "param", True),
    )
    sid = source["source_version_id"]
    first_job = start(client, project, sid)
    _, first_items = result(client, project, first_job)
    first = next(c for c in first_items if c["entity"])

    ctx, _ = branch_info(client, project)
    baseline = client.get(project + "/scenes/" + ctx["scene_revision_id"]).json()
    calibration = {
        "calibration_version_id": str(uuid4()),
        "frame_version_id": baseline["frame_version_id"],
        "source_version_id": sid,
        "source_axis": "y_up",
        "source_unit": "mm",
        "model": "similarity_2d",
        "status": "confirmed",
        "evidence_ids": [],
        "matrix_row_major": [0.001, 0, 100, 0, 0.001, 200, 0, 0, 1],
        "control_points": [
            {"source": [0, 0], "target": [100, 200]},
            {"source": [1000, 0], "target": [101, 200]},
        ],
        "residual_m": None,
    }
    saved = write(client, "POST", project + "/calibrations", calibration)
    assert saved.status_code == 201, saved.text
    cal = saved.json()["calibration_version_id"]
    second_job = start(client, project, sid, cal)
    _, second_items = result(client, project, second_job)
    second = next(c for c in second_items if c["entity"])

    context = pin(client, project, sid, None)
    receipt = apply(client, project, draft(client, project, first_job, first, context))
    pin(client, project, sid, cal)
    return project, first, second, receipt


def propose(client, project, candidate):
    ctx, _ = branch_info(client, project)
    return draft(
        client, project, candidate["import_result_id"], candidate, ctx["review_context_id"]
    )


def test_recalibrating_updates_one_immutable_entity_version_and_undo_restores_it(client, imported):
    project, first, second, prior = imported
    current = first["entity"]
    proposed = second["entity"]
    assert current["entity_id"] == proposed["entity_id"]
    assert current["evidence_ids"] != proposed["evidence_ids"]
    before = branch_info(client, project)
    assert propose(client, project, first).json()["code"] == "SOURCE_MANIFEST_REQUIRED"
    update = propose(client, project, second)
    assert update.status_code == 201, update.text
    change = update.json()
    assert change["commands"] == [
        {
            "type": "update_imported_entity",
            "entity": proposed,
            "previous_candidate_id": first["candidate_id"],
            "candidate_id": second["candidate_id"],
            "requirement_ids": [],
        }
    ]
    assert manual(client, project, change["commands"]).json()["code"] == "UNSUPPORTED_COMMAND"
    forged = {**change, "change_set_id": str(uuid4())}
    assert (
        write(client, "POST", project + "/change-sets", forged).json()["code"]
        == "UNSUPPORTED_COMMAND"
    )
    cid = change["change_set_id"]
    response = write(client, "POST", project + f"/change-sets/{cid}/preview", None)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["changed_entity_ids"] == [current["entity_id"]]
    revised = client.get(project + "/scenes/" + preview["candidate_scene_revision_id"]).json()
    assert revised["entities"] == [proposed]
    assert branch_info(client, project) == before

    payload = {
        k: preview[k]
        for k in ("preview_id", "payload_sha256", "candidate_sha256", "base_review_context_id")
    }
    payload["acknowledged_finding_ids"] = []
    path = project + f"/branches/branch_main/change-sets/{cid}/apply"
    key = str(uuid4())
    applied = write(client, "POST", path, payload, key=key, etag=before[1])
    assert applied.status_code == 200, applied.text
    receipt = applied.json()
    assert write(client, "POST", path, payload, key=key, etag=before[1]).json() == receipt
    assert propose(client, project, second).json()["code"] == "SOURCE_ELEMENT_EXISTS"
    latest = client.get(project + "/branches/branch_main/receipts/latest")
    assert latest.json()["receipt"] == receipt

    restored = undo(client, project, receipt)
    revisions = [r["scene_revision_id"] for r in (prior, receipt, restored)]
    for revision, expected in zip(revisions, (current, proposed, current), strict=True):
        assert client.get(project + "/scenes/" + revision).json()["entities"] == [expected]
        evidence = client.get(project + "/evidence/" + expected["evidence_ids"][0]).json()
        assert evidence["locator"] == "2Rk6dWkVj0kxqQyWmR4T02"
    # Persisted source geometry A and B differ by (100,200)m. Undo restores A's
    # exact version pointer, including its physical shape, mesh matrix and evidence.
    with connect() as db:
        states = [
            db.execute(
                """SELECT version_id,ST_X(ST_Centroid(shape)) AS x,ST_Y(ST_Centroid(shape)) AS y
               FROM scene_entities JOIN entity_versions USING(project_id,entity_id,version_id)
               WHERE project_id=%s AND scene_revision_id=%s""",
                (before[0]["project_id"], rev),
            ).fetchone()
            for rev in revisions
        ]
    assert [(s["x"], s["y"]) for s in states] == [(7, 22), (107, 222), (7, 22)]
    assert states[0] == states[2] and states[1]["version_id"] != states[0]["version_id"]
    assert propose(client, project, second).status_code == 201


@pytest.mark.parametrize("imported", [False], indirect=True, ids=["uploaded-data-policy"])
def test_source_policy_rechecked_for_import_update_and_undo(client, imported):
    project, _, second, _ = imported
    change = propose(client, project, second)
    assert change.status_code == 201, change.text
    change_id = change.json()["change_set_id"]
    preview_path = project + f"/change-sets/{change_id}/preview"
    assert write(client, "POST", preview_path, None).status_code == 200
    before = branch_info(client, project)
    assert write(client, "PATCH", project, {"data_policy": "synthetic_only"}).status_code == 200
    for denied in (propose(client, project, second), write(client, "POST", preview_path, None)):
        assert (denied.status_code, denied.json()["code"]) == (403, "SOURCE_POLICY_DENIED")
    assert branch_info(client, project) == before
    assert (
        write(client, "PATCH", project, {"data_policy": "external_ai_disabled"}).status_code == 200
    )
    receipt = apply(client, project, change)
    inverse = write(
        client,
        "POST",
        project + "/branches/branch_main/undo-proposals",
        {
            "receipt_id": receipt["receipt_id"],
            "base_review_context_id": receipt["review_context_id"],
        },
    )
    assert inverse.status_code == 201
    assert write(client, "PATCH", project, {"data_policy": "synthetic_only"}).status_code == 200
    denied = write(
        client,
        "POST",
        project + "/change-sets/" + inverse.json()["change_set_id"] + "/preview",
        None,
    )
    assert (denied.status_code, denied.json()["code"]) == (403, "SOURCE_POLICY_DENIED")


def test_recalibration_never_overwrites_a_lock_or_manual_edit(client, imported):
    project, first, second, _ = imported
    base = {"entity_id": first["entity"]["entity_id"], "requirement_ids": []}
    locked = apply(
        client,
        project,
        manual(
            client,
            project,
            [
                {
                    **base,
                    "type": "set_lock",
                    "locked": True,
                    "reason": "승인 보류",
                }
            ],
        ),
    )
    ctx = branch_info(client, project)
    denied = propose(client, project, second)
    assert (denied.status_code, denied.json()["code"]) == (422, "LOCKED_ENTITY")
    assert branch_info(client, project) == ctx
    undo(client, project, locked)
    reviewed = propose(client, project, second)
    assert reviewed.status_code == 201, reviewed.text
    preview_path = project + "/change-sets/" + reviewed.json()["change_set_id"] + "/preview"
    preview = write(client, "POST", preview_path, None).json()
    assert "preview_id" in preview

    prop = {"key": "rotation_deg", "value": 45, "unit": "deg", "state": "known", "evidence_ids": []}
    edited = apply(
        client,
        project,
        manual(client, project, [{**base, "type": "set_property", "property": prop}]),
    )
    ctx = branch_info(client, project)
    denied = propose(client, project, second)
    assert (denied.status_code, denied.json()["code"]) == (409, "SOURCE_ELEMENT_EDIT_CONFLICT")
    assert write(client, "POST", preview_path, None).json()["code"] == "CONTEXT_CONFLICT"
    apply_body = {
        k: preview[k]
        for k in ("preview_id", "payload_sha256", "candidate_sha256", "base_review_context_id")
    }
    apply_path = (
        project + "/branches/branch_main/change-sets/" + reviewed.json()["change_set_id"] + "/apply"
    )
    stale = write(
        client, "POST", apply_path, {**apply_body, "acknowledged_finding_ids": []}, etag=ctx[1]
    )
    assert stale.status_code == 409
    assert branch_info(client, project) == ctx
    assert client.get(project + "/scenes/" + edited["scene_revision_id"]).json()["entities"][0][
        "properties"
    ] == [prop]
