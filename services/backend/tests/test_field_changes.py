"""Field revisions, human decisions, independent work reports, and ordinary Apply receipts."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from services.backend.app import field_changes
from services.backend.app.store import connect
from services.backend.tests.test_change_impact_runs import comparison, ok, ready
from services.backend.tests.test_impact_graph import preview_edit
from services.backend.tests.test_import_flow import upload
from services.backend.tests.test_projects import write

__all__ = ["comparison"]


def post(client, endpoint, record, suffix, body, actor="local-editor", key=None):
    return write(
        client,
        "POST",
        endpoint + "/" + record["field_id"] + "/" + suffix,
        {"revision_id": record["revision_id"], **body},
        actor=actor,
        key=key,
        etag=f'"{record["version"]}"',
    )


@pytest.fixture
def field_case(client, comparison):
    p, b_etag, body = comparison
    endpoint = p + "/field-changes"
    run_id = ready(
        client, p, ok(write(client, "POST", p + "/change-impact-runs", body, etag=b_etag), 202)
    )
    run = ok(client.get(p + "/change-impact-runs/" + run_id))
    mismatch = next(f for f in run["graph"]["findings"] if f["status"] == "mismatch")
    anchor = mismatch["evidence"][0]["evidence_id"]
    draft = {
        "branch_id": "branch_main",
        "request_kind": "verbal",
        "procurement_stage": "ordered",
        "reason": "현장 담당자 구두 전달",
        "request_text": "수목 근원직경 변경 요청",
        "target_entity_ids": ["T-A"],
        "base_review_context_id": body["base_review_context_id"],
        "impact_basis_version_id": body["impact_basis_version_id"],
        "evidence_ids": [anchor],
        "photo_version_ids": [],
        "measurements": [],
    }
    record = ok(write(client, "POST", endpoint, draft, etag=b_etag), 201)
    approval = {k: body[k] for k in ("preview_id", "candidate_sha256", "payload_sha256")}
    approval.update(
        status="approved",
        reason="대상과 승인 원문 및 발주 차이 검토",
        impact_run_id=run_id,
        review_notes=[
            {"finding_index": i, "note": "발주 원문을 확인하고 담당자가 발주 규격을 재검토한다."}
            for i, f in enumerate(run["graph"]["findings"])
            if f["status"] in ("mismatch", "missing", "unverified")
        ],
    )
    v2 = {**draft, "impact_run_id": run_id, "request_text": "승인한 수목 치수로 변경 요청"}
    del v2["branch_id"]
    return p, endpoint, b_etag, body, record, v2, approval


def reviewing(client, endpoint, record, v2):
    linked = ok(post(client, endpoint, record, "revisions", v2))
    submitted = ok(
        post(client, endpoint, linked, "decisions", {"status": "submitted", "reason": "검토 제출"})
    )
    return ok(
        post(
            client,
            endpoint,
            submitted,
            "decisions",
            {"status": "in_review", "reason": "근거 확인 중"},
        )
    )


def test_work_ahead_history_and_atomic_approved_apply(client, field_case):
    p, endpoint, branch_etag, preview, record, v2, approval = field_case
    unchanged = ok(client.get(p + "/branches/branch_main"))
    report = {
        "kind": "work_ahead",
        "status": "reported_done",
        "note": "선시공 완료 구두 신고",
        "evidence_ids": [],
        "photo_version_ids": [],
        "measurements": [],
    }
    reported = ok(post(client, endpoint, record, "actions", report))
    assert (reported["review_status"], reported["action_status"], reported["application"]) == (
        "draft",
        "reported_done",
        None,
    )
    assert (
        post(client, endpoint, reported, "actions", {**report, "status": "verified"}).status_code
        == 409
    )
    with connect() as db:
        assert not field_changes.approved_changes(
            db, record["project_id"], "branch_main", preview["base_review_context_id"]
        )
    active = reviewing(client, endpoint, reported, v2)
    assert [r["request_text"] for r in active["revisions"]] == [
        record["revisions"][0]["request_text"],
        v2["request_text"],
    ]
    assert (
        post(
            client, endpoint, active, "decisions", {**approval, "candidate_sha256": "0" * 64}
        ).status_code
        == 409
    )
    assert (
        post(client, endpoint, active, "decisions", {**approval, "review_notes": []}).status_code
        == 422
    )
    assert (
        post(
            client,
            endpoint,
            active,
            "decisions",
            {**approval, "revision_id": record["revision_id"]},
        ).status_code
        == 409
    )
    regular = {
        k: preview[k]
        for k in ("base_review_context_id", "preview_id", "candidate_sha256", "payload_sha256")
    }
    ordinary = p + "/branches/branch_main/change-sets/" + preview["change_set_id"] + "/apply"
    assert (
        write(
            client, "POST", ordinary, {**regular, "acknowledged_finding_ids": []}, etag=branch_etag
        ).status_code
        == 409
    )
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(
            lambda _: ok(post(client, endpoint, active, "decisions", approval, key=key)), range(2)
        )
    assert a == b and a["application"] is None and a["action_status"] == "reported_done"
    assert ok(client.get(p + "/branches/branch_main")) == unchanged
    decision = a["decisions"][-1]
    assert decision["status"] == "approved" and decision["impact_run_id"] == v2["impact_run_id"]
    apply = {"decision_id": decision["decision_id"]}
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(
            lambda _: ok(post(client, endpoint, a, "apply", apply, key=key)), range(2)
        )
    assert first == second
    saved = first["application"]["receipt"]
    assert saved["review_context_id"] == preview["candidate_review_context_id"]
    assert saved["change_set_id"] == preview["change_set_id"]
    assert (
        ok(client.get(p + "/branches/branch_main"))["head_revision_id"]
        == saved["scene_revision_id"]
    )
    with connect() as db:
        links = field_changes.approved_changes(
            db, record["project_id"], "branch_main", saved["review_context_id"]
        )
        assert [l["receipt_id"] for l in links] == [saved["receipt_id"]]
        row = db.execute(
            "SELECT response FROM command_receipts WHERE project_id=%s AND operation='apply_change_set' AND response->>'receipt_id'=%s",
            (record["project_id"], saved["receipt_id"]),
        ).fetchone()
        assert row["response"] == saved
    assert post(client, endpoint, first, "apply", apply).status_code == 409
    assert (
        post(
            client,
            endpoint,
            first,
            "actions",
            {**report, "status": "verified", "evidence_ids": v2["evidence_ids"]},
        ).status_code
        == 409
    )
    pixels = BytesIO()
    Image.new("RGB", (4, 4), (0, 80, 40)).save(pixels, format="PNG")
    photo = upload(client, p, "synthetic-work-report.png", "image/png", "image", pixels.getvalue())
    verified = ok(
        post(
            client,
            endpoint,
            first,
            "actions",
            {**report, "status": "verified", "photo_version_ids": [photo["source_version_id"]]},
        )
    )
    assert (
        verified["review_status"] == "approved" and verified["application"] == first["application"]
    )
    assert ok(client.get(endpoint))["items"] == [verified]
    assert verified["design_status"] == "current"
    branch = p + "/branches/branch_main"
    inverse = ok(
        write(
            client,
            "POST",
            branch + "/undo-proposals",
            {
                "receipt_id": saved["receipt_id"],
                "base_review_context_id": saved["review_context_id"],
            },
        ),
        201,
    )
    undo_id = inverse["change_set_id"]
    undo_preview = ok(write(client, "POST", p + "/change-sets/" + undo_id + "/preview", None))
    undo_body = {
        k: undo_preview[k]
        for k in ("base_review_context_id", "candidate_sha256", "payload_sha256", "preview_id")
    }
    undone = ok(
        write(
            client,
            "POST",
            branch + "/change-sets/" + undo_id + "/apply",
            {**undo_body, "acknowledged_finding_ids": []},
            etag=client.get(branch).headers["etag"],
        )
    )
    latest = ok(client.get(endpoint + "/" + record["field_id"]))
    assert (
        latest["design_status"] == "reverted" and latest["application"] == verified["application"]
    )
    with connect() as db:
        assert not field_changes.approved_changes(
            db, record["project_id"], "branch_main", undone["review_context_id"]
        )
        historical = field_changes.approved_changes(
            db, record["project_id"], "branch_main", saved["review_context_id"]
        )
        assert [v["receipt_id"] for v in historical] == [saved["receipt_id"]]


def test_invalid_links_roles_and_revoked_approval(client, field_case):
    p, endpoint, etag, _body, record, v2, approval = field_case
    assert (
        post(
            client, endpoint, record, "revisions", {**v2, "target_entity_ids": ["T-B"]}
        ).status_code
        == 409
    )
    assert (
        post(
            client, endpoint, record, "revisions", {**v2, "evidence_ids": ["foreign-evidence"]}
        ).status_code
        == 404
    )
    assert (
        post(
            client, endpoint, record, "revisions", {**v2, "photo_version_ids": ["foreign-photo"]}
        ).status_code
        == 404
    )
    with connect() as db:
        db.execute(
            "INSERT INTO memberships(project_id,user_id,role) VALUES (%s,'local-reviewer','reviewer'),(%s,'local-viewer','editor')",
            (record["project_id"], record["project_id"]),
        )
    active = reviewing(client, endpoint, record, v2)
    assert (
        post(client, endpoint, active, "decisions", approval, actor="local-viewer").status_code
        == 403
    )
    approved = ok(post(client, endpoint, active, "decisions", approval, actor="local-reviewer"))
    with connect() as db:
        db.execute(
            "UPDATE memberships SET role='viewer' WHERE project_id=%s AND user_id='local-reviewer'",
            (record["project_id"],),
        )
    apply = {"decision_id": approved["decisions"][-1]["decision_id"]}
    assert post(client, endpoint, approved, "apply", apply).status_code == 403
    assert (
        post(client, endpoint, approved, "apply", apply, actor="local-reviewer").status_code == 403
    )
    assert ok(client.get(endpoint + "/" + record["field_id"]))["application"] is None
    assert client.get(p + "/branches/branch_main").headers["etag"] == etag
    foreign = client.get("/api/v1/projects/project_demo/field-changes/" + record["field_id"])
    assert foreign.status_code == 404


def test_stale_basis_revision_and_decision(client, field_case):
    p, endpoint, etag, _body, record, v2, approval = field_case
    active = reviewing(client, endpoint, record, v2)
    assert (
        post(
            client,
            endpoint,
            record,
            "actions",
            {
                "kind": "temporary",
                "status": "reported_in_progress",
                "note": "안전 구획",
                "evidence_ids": [],
                "photo_version_ids": [],
                "measurements": [],
            },
        ).status_code
        == 412
    )
    ok(
        write(
            client,
            "PUT",
            p + "/branches/branch_main/impact-basis",
            {"impact_basis_version_id": None},
            etag=etag,
        )
    )
    assert post(client, endpoint, active, "decisions", approval).status_code == 409
    rejected = ok(
        post(
            client,
            endpoint,
            active,
            "decisions",
            {"status": "rejected", "reason": "새 업무 기준 필요"},
        )
    )
    assert rejected["review_status"] == "rejected" and rejected["application"] is None
    next_rev = ok(
        post(
            client,
            endpoint,
            rejected,
            "revisions",
            {**v2, "impact_run_id": None, "impact_basis_version_id": None},
        )
    )
    withdrawn = ok(
        post(
            client,
            endpoint,
            next_rev,
            "decisions",
            {"status": "withdrawn", "reason": "현장 조정으로 철회"},
        )
    )
    assert (
        withdrawn["review_status"] == "withdrawn" and withdrawn["action_status"] == "not_reported"
    )
    assert active["revisions"] == withdrawn["revisions"][:2]


def test_later_move_keeps_the_original_applied_specification_receipt(client, field_case):
    project, endpoint, _etag, _body, record, v2, approval = field_case
    review = reviewing(client, endpoint, record, v2)
    approved = ok(post(client, endpoint, review, "decisions", approval))
    applied = ok(
        post(
            client,
            endpoint,
            approved,
            "apply",
            {"decision_id": approved["decisions"][-1]["decision_id"]},
        )
    )
    receipt = applied["application"]["receipt"]
    move = preview_edit(
        client,
        record["project_id"],
        [
            {
                "type": "translate_entity",
                "entity_id": "T-A",
                "delta_m": [1, 0, 0],
                "requirement_ids": [],
            }
        ],
    )
    branch = project + "/branches/branch_main"
    args = {
        k: move[k]
        for k in ("base_review_context_id", "preview_id", "candidate_sha256", "payload_sha256")
    }
    moved = ok(
        write(
            client,
            "POST",
            branch + "/change-sets/" + move["change_set_id"] + "/apply",
            {**args, "acknowledged_finding_ids": []},
            etag=client.get(branch).headers["etag"],
        )
    )
    current = ok(client.get(endpoint + "/" + record["field_id"]))
    assert (
        current["application"] == applied["application"]
        and current["design_status"] == "changed_since_apply"
    )
    with connect() as db:
        prior = field_changes.approved_changes(
            db, record["project_id"], "branch_main", receipt["review_context_id"]
        )
        later = field_changes.approved_changes(
            db, record["project_id"], "branch_main", moved["review_context_id"]
        )
        assert prior[0]["design_status"] == "current" and later == [
            {**prior[0], "design_status": "changed_since_apply"}
        ]
