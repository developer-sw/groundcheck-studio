"""Authored synthetic source geometry with independent, measurable areas."""

from io import StringIO

import ezdxf
import pytest

from services.backend.app import spatial_quantities, worker
from services.backend.app.asbuilt_comparison import Comparison
from services.backend.app.cad_bundles import _display
from services.backend.app.cad_registration import REGISTRATION_INPUT, CadRegistration
from services.backend.app.spatial_rules import Evaluation
from services.backend.app.store import connect, scene
from services.backend.tests.test_import_flow import (
    activate,
    apply,
    branch_info,
    new_project,
    result,
    upload,
)
from services.backend.tests.test_projects import write
from services.backend.tests.test_spatial_runs import result as run_result


def accept_boundaries(client, project, filename, offsets, mapping):
    dxf = ezdxf.new("R2013")
    dxf.header["$INSUNITS"] = 6
    dxf.layers.new("Beds")
    for x in offsets:
        dxf.modelspace().add_lwpolyline(
            [(x, 0), (x + 4, 0), (x + 4, 2), (x, 2)],
            close=True,
            dxfattribs={"layer": "Beds"},
        )
    buffer = StringIO()
    dxf.write(buffer)
    src = upload(
        client, project, filename, "image/vnd.dxf", "dxf", buffer.getvalue().encode()
    )
    sid = src["source_version_id"]
    job = write(
        client,
        "POST",
        project + "/imports",
        {
            "source_version_id": sid,
            "mapping_profile_id": mapping,
            "calibration_version_id": None,
            "cad_mode": "instances",
        },
    )
    assert job.status_code == 202, job.text
    jid = job.json()["job_id"]
    _, candidates = result(client, project, jid)
    beds = [
        c for c in candidates if (c.get("entity") or {}).get("kind") == "planting_area"
    ]
    assert len(beds) == len(offsets)
    cid = activate(client, project, sid, mid=mapping)
    drafted = write(
        client,
        "POST",
        project + "/imports/" + jid + "/change-sets",
        {
            "base_review_context_id": cid,
            "import_result_id": jid,
            "selected_candidate_ids": [c["candidate_id"] for c in beds],
        },
    )
    return apply(client, project, drafted), [c["entity"]["entity_id"] for c in beds]


def test_quantity_ignores_touching_edges_and_withholds_overlap_and_unregistered_aggregate(
    client,
):
    p = new_project(client)
    pid = p.rsplit("/", 1)[1]
    mid = "reviewed-beds"
    mp = {
        "mapping_profile_id": mid,
        "version": mid,
        "source_kind": "dxf",
        "entries": [
            {
                "source_path": "Beds",
                "target_field": "planting_area",
                "source_unit": "m",
                "target_unit": "m",
            }
        ],
    }
    posted = write(client, "POST", p + "/mapping-profiles", mp)
    assert posted.status_code == 201, posted.text
    saved, ids = accept_boundaries(client, p, "plan.dxf", [0, 4, 5], mid)
    ctx, _ = branch_info(client, p)

    def quantity():
        req = write(
            client,
            "POST",
            p + "/quantities",
            {"review_context_id": ctx["review_context_id"]},
        )
        assert req.status_code == 202
        for _ in range(4):
            assert worker.run_one()
            if (
                client.get(p + "/jobs/" + req.json()["job_id"]).json()["status"]
                != "queued"
            ):
                break
        doc = run_result(client, p, "quantities", req.json()["job_id"])
        assert doc["fingerprint"]["engine_version"].startswith("1.2+postgis.")
        return next(row for row in doc["rows"] if row["category"] == "planting_area")

    overlap = quantity()
    assert overlap["quantity"] is overlap["subtotal"] is None
    assert {v["entity_id"]: v["area_m2"] for v in overlap["cad_measured_areas"]} == {
        i: 8 for i in ids
    }
    assert any("겹치는" in w for w in overlap["warnings"])
    with connect() as db:
        snapshot = scene(db, pid, saved["scene_revision_id"])
        # Exclude the rightmost bed so only the edge-touching pair remains.
        far = max(
            snapshot["entities"],
            key=lambda e: min(p[0] for p in e["geometry"]["rings"][0]),
        )
        rows, _ = spatial_quantities.compute(
            db,
            pid,
            ctx,
            snapshot,
            {"items": []},
            policy={"excluded_entity_ids": [far["entity_id"]]},
        )
        assert rows[0]["quantity"] == pytest.approx(16)
    _, different = accept_boundaries(client, p, "second.dxf", [40], mid)
    ctx, _ = branch_info(client, p)
    row = quantity()
    assert REGISTRATION_INPUT in row["warnings"] and row["quantity"] is None
    with connect() as db:
        snapshot = scene(db, pid, ctx["scene_revision_id"])
        check = Evaluation(db, pid, ctx, snapshot, {"items": []})
        assert not check.registration.needs_controls(ids)
        assert check.registration.needs_controls([ids[0], different[0]])
        rule = {
            "rule_id": "test-distance",
            "evaluator_key": "object_spacing",
            "severity": "warning",
            "enforcement": "advisory",
            "evidence_ids": [],
        }
        check.compare(
            rule, "간격", [check.by_id[ids[0]], check.by_id[different[0]]], 40, 3, "m"
        )
        assert (
            check.findings[-1]["outcome"] == "unknown"
            and check.findings[-1]["measured_value"] is None
        )
        rule["evaluator_key"] = "entity_count"
        check.compare(rule, "객체 수", check.objects, 4, 4, "count", "eq")
        assert check.findings[-1]["outcome"] == "pass"


def test_tilted_reference_cannot_be_certified_from_planar_controls():
    m = [1, 0, 0, 0, 0, 0.8, 0.6, 0, 0, -0.6, 0.8, 0, 0, 0, 0, 1]
    ref = {"space": "model", "transform": m, "status": "resolved"}
    _display(ref, (1, None), (1, None), 1)
    assert ref["status"] == "registration_required" and "display_transform" not in ref


def test_collinear_controls_cannot_certify_nonuniform_scale_in_other_direction():
    placement = {
        "space": "model",
        "transform": [1, 0, 0, 0, 0, 2, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    }
    controls = [{"source": [x, 0], "target": [x, 0]} for x in (0, 1, 3)]
    cal = {
        "control_points": controls,
        "matrix_row_major": [1, 0, 0, 0, 1, 0, 0, 0, 1],
        "residual_m": 0,
        "frame_version_id": "local",
    }
    _display(placement, (1, cal), (1, cal), 0.01)
    assert placement["registration_error_m"] == 0
    assert placement["status"] == "registration_required"


def test_pinned_bundle_pair_is_blocked_even_with_two_independent_calibrations():
    registration = object.__new__(CadRegistration)
    registration.basis = {"host": ("a", "ca"), "child": ("b", "cb")}
    registration.verified = set(registration.basis.values())
    registration.unresolved_pairs = {frozenset(("a", "b"))}
    assert registration.needs_controls(["child", "host"])
    assert not registration.needs_controls(["child", "child"])
    registration.unresolved_pairs.clear()
    assert not registration.needs_controls(["child", "host"])


def test_asbuilt_disallows_position_from_uncalibrated_cad_even_if_submission_is_registered(
    client,
):
    from services.backend.tests.test_asbuilt_comparison import drawing, entry, mapping

    p = new_project(client)
    pid = p.rsplit("/", 1)[1]
    mid = "position-beds"
    mp = {
        "mapping_profile_id": mid,
        "version": mid,
        "source_kind": "dxf",
        "entries": [
            {
                "source_path": "Beds",
                "target_field": "planting_area",
                "source_unit": "m",
                "target_unit": "m",
            }
        ],
    }
    assert write(client, "POST", p + "/mapping-profiles", mp).status_code == 201
    _, [eid] = accept_boundaries(client, p, "plan.dxf", [0], mid)
    ctx, _ = branch_info(client, p)
    # Apply queued verification of this isolated test's baseline.
    while worker.run_one():
        pass
    submission, anchors = drawing(client, p, "asbuilt-r1.dxf")
    record = entry(submission, [eid], "position", [anchors["31"]], match="reviewed")
    dossier = mapping(pid, ctx["review_context_id"], [submission], [record])
    with connect() as db:
        check = Comparison(db, pid, ctx, dossier, None, None, None)
        outcome = check.compare(0, record)
        assert (
            outcome["status"] == "unknown" and outcome["reason"] == REGISTRATION_INPUT
        )
        assert (
            outcome["delta"] is None
            and outcome["design_evidence"]
            and outcome["asbuilt_evidence"]
        )
