"""Compare real P1 as-built source against the approved and applied field revision."""

from services.backend.app import worker
from services.backend.app.store import connect
from services.backend.tests.test_change_impact_runs import comparison, ok
from services.backend.tests.test_field_changes import field_case, post, reviewing
from services.backend.tests.test_projects import write

__all__ = ["comparison", "field_case"]


def test_only_applied_revision_contributes_to_review_baseline(client, field_case):
    p, endpoint, _, _, record, v2, review = field_case
    current = reviewing(client, endpoint, record, v2)
    decided = ok(post(client, endpoint, current, "decisions", review))
    decision = decided["decisions"][-1]["decision_id"]
    applied = ok(post(client, endpoint, decided, "apply", {"decision_id": decision}))
    receipt = applied["application"]["receipt"]
    cid = receipt["review_context_id"]
    assert worker.run_one()  # snapshot verification created by the ordinary Apply
    etag = client.get(p + "/branches/branch_main").headers["etag"]
    check = ok(write(client, "POST", p + "/checks", {"review_context_id": cid}), 202)
    assert worker.run_one()
    findings = ok(client.get(p + "/checks/" + check["job_id"]))["findings"]
    conditions = [
        f["finding_id"]
        for f in findings
        if f["enforcement"] == "hard" and f["outcome"] in ("fail", "unknown")
    ]
    a = ok(
        write(
            client,
            "POST",
            p + "/approvals",
            {
                "branch_id": "branch_main",
                "review_context_id": cid,
                "decision": "approved_with_conditions"
                if conditions
                else "approved_for_planning",
                "reason": "현장 변경 적용 후 저장 도면을 제품 내 준공 비교 기준으로 검토함",
                "check_run_ids": [check["job_id"]],
                "unresolved_finding_ids": conditions,
            },
            etag=etag,
        ),
        201,
    )
    with connect() as db:
        original = db.execute(
            """SELECT s.id AS sid,e.id AS eid,e.document->>'import_result_id' AS jid
          FROM source_versions s JOIN evidence e ON (s.project_id,s.id)=(e.project_id,e.source_version_id)
          WHERE s.project_id=%s AND s.document->>'name'='as-built-quantities.csv' AND e.document->>'locator'='R2C4'""",
            (record["project_id"],),
        ).fetchone()
    mapped = ok(
        write(
            client,
            "POST",
            p + "/as-built-mappings",
            {
                "branch_id": "branch_main",
                "review_context_id": cid,
                "scope": "project",
                "series_id": "조경 준공자료",
                "supersedes_mapping_id": None,
                "review_note": "발주 자료와 독립적으로 제출된 준공 수량표 행 검수",
                "sources": [
                    {
                        "source_version_id": original["sid"],
                        "import_result_id": original["jid"],
                        "coverage": "complete",
                        "role": "specification",
                        "scope": "project",
                    }
                ],
                "entries": [
                    {
                        "field": "height_m",
                        "column": "recorded_height_m",
                        "source_version_id": original["sid"],
                        "entity_ids": ["S-A"],
                        "evidence_ids": [original["eid"]],
                        "match": "exact_id",
                        "tolerance": "0",
                        "tolerance_basis": "합성 승인 규격 정확 일치",
                        "note": "원본 객체 ID 및 셀 확인",
                    }
                ],
            },
            etag=etag,
        ),
        201,
    )
    req = {
        "branch_id": "branch_main",
        "review_context_id": cid,
        "approval_id": a["approval_id"],
        "mapping_id": mapped["mapping_id"],
        "impact_basis_version_id": v2["impact_basis_version_id"],
        "field_decision_ids": [],
    }
    assert (
        write(client, "POST", p + "/as-built-reviews", req, etag=etag).status_code
        == 422
    )
    rid = ok(
        write(
            client,
            "POST",
            p + "/as-built-reviews",
            {**req, "field_decision_ids": [decision]},
            etag=etag,
        ),
        202,
    )["job_id"]
    assert worker.run_one()
    report = ok(client.get(p + "/as-built-reviews/" + rid))
    (link,) = report["pins"]["applied_changes"]
    assert (link["decision_id"], link["receipt_id"], link["revision_id"]) == (
        decision,
        receipt["receipt_id"],
        applied["revision_id"],
    )
    (f,) = report["findings"]
    assert (f["expected"], f["observed"], f["delta"], f["status"]) == (
        "1.2",
        "1.8",
        "0.6",
        "mismatch",
    )
