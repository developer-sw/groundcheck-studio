"""Fixed document reviews and CAD moves on independently authored data."""

import hashlib
import io
import json

from pypdf import PdfReader

from services.backend.app import fixed_exports, inspections
from services.backend.app.store import digest
from services.backend.tests.test_change_impact_runs import comparison  # noqa: F401
from services.backend.tests.test_collaboration_exports import drain, ok
from services.backend.tests.test_export_detail_lifecycle import (
    bind_drawings,
    request_for,
    run,
    site,  # noqa: F401
)
from services.backend.tests.test_import_flow import branch_info
from services.backend.tests.test_inspections import applied  # noqa: F401
from services.backend.tests.test_projects import write


def inspection():
    def value(role, mm, delta):
        return {
            "source_version_id": f"{role}-source",
            "source_sha256": digest(role),
            "evidence_id": f"{role}-anchor",
            "locator": "R7C2",
            "quote": f"<{role}> · A & B",
            "page": None,
            "name": f"{role}.csv",
            "row_key": "fixture-line",
            "column": "height",
            "unit": "mm",
            "raw": mm,
            "mm": mm,
            "delta_mm": delta,
            "reason": None if mm else "자료에 해당 값이 없습니다.",
        }

    return {
        "run": {
            "project_id": "p",
            "branch_id": "branch",
            "scene_revision_id": "scene",
            "review_context_id": "context",
            "run_id": "run-id",
            "prior_run_id": "older",
            "actor": "inspection-actor",
            "created_at": "2026-01-01T00:00:00Z",
            "design_receipt": {
                "receipt_id": "receipt-id",
                "change_set_id": "change-id",
            },
            "items": [
                {
                    "entity_id": "post-7",
                    "label": "지주",
                    "tree_id": None,
                    "relation": None,
                    "approval": value("approval", "1500", None),
                    "order": value("order", "1570.25", "70.25"),
                    "quantity": value("quantity", "1400", "-100"),
                    "drawing": value("drawing", None, None),
                    "order_state": "mismatch",
                    "ab_state": "unknown",
                    "references": [],
                }
            ],
            "impact_run_id": None,
        },
        "decisions": [
            {
                "decision_id": "decision-1",
                "run_id": "run-id",
                "entity_id": "post-7",
                "scope": "order",
                "action": "hold",
                "actor": "tester",
                "reason": "실측 후 재검토",
                "created_at": "2026-01-01T01:00:00Z",
            }
        ],
    }


def test_document_report_displays_signed_deltas_unknowns_and_links():
    report = inspection()
    snap = {
        "format": "pdf",
        "project_name": "검토 시험",
        "created_at": "2026-01-01T03:00:00Z",
        "records": {"impacts": []},
        "docs": {"scene": {"synthetic": True}},
        "inspection_report": {
            **report,
            "payload_sha256": digest(report),
            "project_id": "p",
            "branch_id": "branch",
            "scene_revision_id": "scene",
            "review_context_id": "context",
            "report_id": "immutable-report",
        },
    }
    data, _, _ = fixed_exports.render(snap, {})
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
    for key in (
        "+70.25",
        "-100",
        "자료에 해당 값이 없습니다.",
        "<order>",
        "A & B",
        "실측 후 재검토",
        "보류",
        "미확인",
        "decision-1",
        "immutable-report",
        "receipt-id",
        "older",
        "approval-source",
        "order-source",
        "drawing-source",
    ):
        assert key in text


def test_report_rollback_and_retry(client, applied, monkeypatch):  # noqa: F811
    p, req, etag = applied
    prior = branch_info(client, p)
    history = ok(write(client, "POST", p + "/inspections", req, etag=etag))
    (inspection_run,) = history["runs"]
    body = request_for(client, p)
    del body["detail_glb"]
    body.update(
        format="pdf",
        report_type="as_built",
        inspection_report={"run_id": inspection_run["run_id"], "decision_ids": []},
    )
    # An order and a quantity sheet can legitimately share a row/cell address.
    # Simulate a swapped citation at the report boundary without mutating the DB.
    snapshot = inspections.snapshot
    for mode in ("role", "anchor", "quote"):

        def corrupt_input(*args, mode=mode):
            result = snapshot(*args)
            item = next(i for i in result["run"]["items"] if i["order"]["evidence_id"])
            if mode == "role":
                item["order"] = item["quantity"]
            elif mode == "anchor":
                item["order"]["evidence_id"] = item["quantity"]["evidence_id"]
            else:
                item["order"]["quote"] = "altered"
            return result

        with monkeypatch.context() as patch:
            patch.setattr(inspections, "snapshot", corrupt_input)
            blocked = write(client, "POST", p + "/exports", body)
        assert blocked.status_code == 422, mode
        assert blocked.json()["code"] == "REVIEW_VERSION_MISMATCH"
        assert ok(client.get(p + "/exports"))["items"] == []

    rid = run(client, p, body)["job_id"]
    job_path = p + "/jobs/" + rid
    artifact_path = p + "/artifacts/" + rid
    validate = fixed_exports.checked

    def fail_publication(schema, record):
        if schema == "Artifact":
            record = dict(record, sha256="corrupt")
        return validate(schema, record)

    with monkeypatch.context() as patch:
        patch.setattr(fixed_exports, "checked", fail_publication)
        drain()
    assert ok(client.get(job_path))["error_code"] == "INVALID_INPUT"
    assert client.get(artifact_path).status_code == 404
    assert branch_info(client, p) == prior
    ok(write(client, "POST", job_path + "/retry", None))
    assert run(client, p, body)["job_id"] == rid
    drain()
    artifact = ok(client.get(artifact_path))
    report = artifact["input_manifest"]["inspection_report"]
    assert report["run"] == inspection_run
    assert report["impact"]["run_id"] == inspection_run["impact_run_id"]
    data = client.get(
        ok(client.get(artifact_path + "/download"))["download_url"]
    ).content
    assert hashlib.sha256(data).hexdigest() == artifact["sha256"]
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
    for key in (
        rid,
        report["payload_sha256"],
        inspection_run["design_receipt"]["receipt_id"],
    ):
        assert key in text
    for item in inspection_run["items"]:
        assert item["entity_id"] in text
        assert item["order"]["source_version_id"] in text
    assert run(client, p, body)["job_id"] == rid
    assert branch_info(client, p) == prior


def test_cad_report_pins_decision_and_issued_receipt(client, site):  # noqa: F811
    p, _, _ = site
    binding = bind_drawings(client, p)
    ctx, etag = branch_info(client, p)
    scene = p + "/scenes/" + ctx["scene_revision_id"]
    landscape = ok(
        client.get(
            scene + "/landscape",
            params={**binding, "review_context_id": ctx["review_context_id"]},
        )
    )
    (tree,) = landscape["layers"]["trees"]

    def request():
        spec = request_for(client, p)
        del spec["detail_glb"]
        return dict(
            spec,
            format="json",
            report_type="as_built",
            tree_report={"tree_path": tree["path"], "landscape": binding},
        )

    original = request()
    bad = dict(original, format="csv")
    assert write(client, "POST", p + "/exports", bad).status_code == 422
    first = run(client, p, original)["job_id"]
    assert run(client, p, original)["job_id"] == first
    move = {
        "branch_id": "branch_main",
        "base_review_context_id": ctx["review_context_id"],
        "base_scene_revision_id": ctx["scene_revision_id"],
        "calibration_id": landscape["calibration_id"],
        "drawing_ids": [x["source_version_id"] for x in landscape["drawings"]],
        "path": tree["path"],
        "label": "test",
        "delta_m": [1, 0],
        "light": {"mode": "fixed", "azimuth_deg": 0, "elevation_deg": 32},
        "days": [],
        "inverse_of": None,
    }

    def review(action, sha=None):
        body = {
            "action": action,
            "reason": "가상 이동",
            "move": move,
            "preview_sha256": sha,
        }
        return ok(write(client, "POST", scene + "/tree-moves", body, etag=etag))

    sha = review("preview")["review"]["preview_sha256"]
    review("hold", sha)
    changed = review("apply", sha)
    after = request()
    second = run(client, p, after)["job_id"]
    pdf = run(client, p, {**after, "format": "pdf"})["job_id"]
    # Publication happens only after the original scene has been superseded.
    drain()

    def read(rid):
        path = p + "/artifacts/" + rid
        artifact = ok(client.get(path))
        data = client.get(ok(client.get(path + "/download"))["download_url"]).content
        report = artifact["input_manifest"]["tree_report"]
        assert report["report_id"] == rid
        assert report["payload_sha256"] == digest(
            {k: v for k, v in report.items() if k != "payload_sha256"}
        )
        if artifact["format"] == "json":
            assert json.loads(data)["review"]["tree_report"] == report
        return report, data

    before, _ = read(first)
    adopted, _ = read(second)
    assert before["ledger"] == []
    assert before["tree"] == tree
    assert adopted["tree"]["xy"] == [8, 2.5]
    assert adopted["tree"]["source_xy"] == tree["xy"]
    hold, apply = adopted["ledger"]
    assert hold["receipt"] is None
    assert apply["receipt"] == changed["receipt"]
    assert apply["commands"] == []
    assert apply["decision"] == changed["decision"]
    for key in ("spec_changes", "new_orders", "order_edits", "completion_claims"):
        assert adopted["impact"][key] == 0
    assert adopted["impact"]["added_cost_krw"] is None
    assert adopted["impact"]["reason"]
    _, data = read(pdf)
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
    for key in (
        "수관폭",
        "미산정",
        "발주",
        "준공",
        "보류",
        changed["receipt"]["receipt_id"],
    ):
        assert key in text
