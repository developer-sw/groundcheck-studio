"""Scale decisions at import, approval and measurement using a synthetic conversion record."""

from io import StringIO

import ezdxf
import pytest

from services.backend.app import worker
from services.backend.app.cad_units import check_error, requires_review
from services.backend.tests.test_import_flow import (
    activate,
    apply,
    branch_info,
    draft,
    new_project,
    result,
    upload,
)
from services.backend.tests.test_projects import write
from services.backend.tests.test_spatial_runs import result as spatial_result


def drawing(client, p):
    doc = ezdxf.new("R2013", units=ezdxf.units.M)
    doc.layers.new("Outline")
    doc.modelspace().add_lwpolyline(
        [(0, 0), (6, 0), (6, 4), (0, 4)], close=True, dxfattribs={"layer": "Outline"}
    )
    output = StringIO()
    doc.write(output)
    source = upload(
        client, p, "study.dxf", "image/vnd.dxf", "dxf", output.getvalue().encode()
    )
    mapping = {
        "mapping_profile_id": "area",
        "version": "1",
        "source_kind": "dxf",
        "source_version_id": source["source_version_id"],
        "entries": [
            {
                "source_path": "Outline",
                "target_field": "planting_area",
                "source_unit": None,
                "target_unit": None,
            }
        ],
    }
    response = write(client, "POST", p + "/mapping-profiles", mapping)
    assert response.status_code == 201, response.text
    return source


def audit(client, p, source):
    # The dummy archive is for upload and SHA matching only. No real DWG was converted.
    original = upload(
        client, p, "test.dwg", "image/vnd.dwg", "dwg", b"AC1027\x00" + b"dummy" * 32
    )
    body = {
        "conversion_id": "audit",
        "original_source_version_id": original["source_version_id"],
        "derived_source_version_id": source["source_version_id"],
        "original_sha256": original["sha256"],
        "derived_sha256": source["sha256"],
        "tool": "Synthetic fixture",
        "tool_version": "1",
        "options": [],
        "converted_at": "2026-01-02T10:00:00Z",
        "source_unit": "mm",
        "coordinate_note": "Intentionally disagrees with the DXF header",
        "handle_audit": {
            "assessed_scope": "No actual handle audit",
            "unchanged": [],
            "changed": [],
            "missing": [],
            "added": [],
        },
        "warnings": ["Synthetic original for metadata testing only."],
    }
    response = write(client, "POST", p + "/cad/conversions", body)
    assert response.status_code == 201, response.text


def ingest(client, p, sid, cal=None):
    request = {
        "source_version_id": sid,
        "cad_mode": "instances",
        "mapping_profile_id": "area",
        "calibration_version_id": cal,
    }
    queued = write(client, "POST", p + "/imports", request)
    assert queued.status_code == 202, queued.text
    jid = queued.json()["job_id"]
    report, (candidate,) = result(client, p, jid)
    return jid, report, candidate


def quantity(client, p, context, *, full=False):
    enqueued = write(client, "POST", p + "/quantities", {"review_context_id": context})
    assert enqueued.status_code == 202, enqueued.text
    jid = enqueued.json()["job_id"]
    while client.get(p + "/jobs/" + jid).json()["status"] == "queued":
        assert worker.run_one()
    run = spatial_result(client, p, "quantities", jid)
    if full:
        return run
    return next(row for row in run["rows"] if row["category"] == "planting_area")


def test_conversion_added_after_preview_blocks_old_apply_and_invalidates_cache(client):
    p = new_project(client)
    source = drawing(client, p)
    sid = source["source_version_id"]
    old_job, initial, candidate = ingest(client, p, sid)
    assert initial["source_unit"] == "m" and candidate["entity"] is not None
    ctx = activate(client, p, sid, mid="area")
    proposal = draft(client, p, old_job, candidate, ctx)
    assert proposal.status_code == 201, proposal.text
    change = proposal.json()["change_set_id"]
    endpoint = p + "/change-sets/" + change + "/preview"
    preview = write(client, "POST", endpoint, None)
    assert preview.status_code == 200, preview.text
    before, etag = branch_info(client, p)
    audit(client, p, source)
    body = {
        key: preview.json()[key]
        for key in (
            "preview_id",
            "payload_sha256",
            "candidate_sha256",
            "base_review_context_id",
        )
    }
    denied = write(
        client,
        "POST",
        p + "/branches/branch_main/change-sets/" + change + "/apply",
        {**body, "acknowledged_finding_ids": []},
        etag=etag,
    )
    assert denied.status_code == 422 and denied.json()["code"] == "CAD_SCALE_REVIEW"
    assert branch_info(client, p) == (before, etag)
    assert write(client, "POST", endpoint, None).json()["code"] == "CAD_SCALE_REVIEW"
    assert (
        draft(client, p, old_job, candidate, ctx).json()["code"] == "CAD_SCALE_REVIEW"
    )
    new_job, report, held = ingest(client, p, sid)
    assert new_job != old_job and ingest(client, p, sid)[0] == new_job
    assert report["calibration_required"] and report["source_unit"] == "m"
    assert any(w.startswith("CAD_SCALE_REVIEW") for w in report["warnings"])
    assert (
        held["entity"] is None
        and held["feature"]["geometry"] == candidate["feature"]["geometry"]
    )
    assert result(client, p, old_job) == (initial, [candidate])
    anchor = client.get(p + "/evidence/" + candidate["feature"]["evidence_id"]).json()
    assert anchor["source_version_id"] == sid and anchor["import_result_id"] == old_job


def test_late_audit_holds_measurement_even_for_a_single_previously_approved_face(
    client,
):
    p = new_project(client)
    source = drawing(client, p)
    sid = source["source_version_id"]
    jid, _, candidate = ingest(client, p, sid)
    ctx = activate(client, p, sid, mid="area")
    receipt = apply(client, p, draft(client, p, jid, candidate, ctx))
    active = receipt["review_context_id"]
    old = quantity(client, p, active, full=True)
    assert old["freshness"] == "current" and old["rows"][0]["quantity"] == 24
    audit(client, p, source)
    archived = spatial_result(client, p, "quantities", old["quantity_run_id"])
    assert archived == {**old, "freshness": "stale"}
    withheld = quantity(client, p, active)
    assert withheld["warnings"] and withheld["quantity"] is withheld["subtotal"] is None
    assert (
        branch_info(client, p)[0]["scene_revision_id"] == receipt["scene_revision_id"]
    )


def controls(extra):
    return {
        "control_points": [
            {"source": [0, 0], "target": [9, 5]},
            {"source": [6, 0], "target": [12, 5]},
            *extra,
        ],
        "matrix_row_major": [0.5, 0, 9, 0, 0.5, 5, 0, 0, 1],
    }


def test_only_independent_checks_count_and_one_bad_check_cannot_be_averaged_away():
    fit = controls([])
    assert not requires_review("m", {"m"}, fit)
    assert requires_review("m", {"m"}, controls([{"source": [3, 0], "target": [10.5, 20]}]))
    assert requires_review("m", {"unknown"}, fit)
    assert requires_review("unknown", set(), fit)
    assert requires_review("m", {"m", "mm"}, fit)
    exact = {"source": [0, 4], "target": [9, 7]}
    bad = {"source": [6, 4], "target": [12, 7.011]}
    mixed = controls([exact, bad])
    assert check_error(mixed) == pytest.approx(0.011)
    assert requires_review("m", {"mm"}, mixed)
    assert not requires_review("unknown", set(), controls([exact]))


def test_only_verified_scale_releases_import_and_bundle_and_drives_postgis_area(client):
    p = new_project(client)
    source = drawing(client, p)
    sid = source["source_version_id"]
    audit(client, p, source)
    revision = branch_info(client, p)[0]["scene_revision_id"]
    frame = client.get(p + "/scenes/" + revision).json()["frame_version_id"]
    for name, extra, ready in [
        ("two-controls", [], False),
        ("collinear", [{"source": [3, 0], "target": [10.5, 5]}], False),
        ("over", [{"source": [0, 4], "target": [9, 7.011]}], False),
        ("at-limit", [{"source": [0, 4], "target": [9, 7.01]}], True),
    ]:
        calibration = {
            "calibration_version_id": name,
            "source_version_id": sid,
            "frame_version_id": frame,
            "model": "similarity_2d",
            "source_unit": "m",
            "source_axis": "y_up",
            "status": "confirmed",
            "evidence_ids": [],
            "residual_m": None,
            **controls(extra),
        }
        posted = write(client, "POST", p + "/calibrations", calibration)
        assert posted.status_code == 201, posted.text
        jid, report, candidate = ingest(client, p, sid, name)
        assert report["calibration_required"] is not ready
        assert (candidate["entity"] is not None) is ready
        # Omitting the optional conversion ID must not hide an existing audit.
        drawing_ref = {
            "alias": "study.dxf",
            "source_version_id": sid,
            "import_result_id": jid,
            "calibration_version_id": name,
        }
        bundle = write(
            client,
            "POST",
            p + "/cad/bundles",
            {
                "bundle_id": name,
                "drawings": [drawing_ref],
            },
        )
        assert bundle.status_code == 201, bundle.text
        assert bundle.json()["registration_status"] == (
            "confirmed" if ready else "review_required"
        )
        if ready:
            ctx = activate(client, p, sid, cal=name, mid="area")
            receipt = apply(client, p, draft(client, p, jid, candidate, ctx))
            assert candidate["entity"]["geometry"]["rings"][0][2] == [12, 7]
            assert quantity(client, p, receipt["review_context_id"])["quantity"] == 6
