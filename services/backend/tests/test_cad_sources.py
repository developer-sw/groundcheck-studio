"""Synthetic drawing editions, immutable conversions, and project-scoped XREF placements."""

import hashlib
from io import StringIO

import ezdxf
import pytest

from services.backend.app import worker
from services.backend.app.store import checked
from services.backend.tests.test_import_flow import new_project, upload
from services.backend.tests.test_projects import write


def drawing(name, references=()):
    doc = ezdxf.new("R2013")
    doc.header["$INSUNITS"] = 4
    sym = doc.blocks.new(name)
    sym.add_line((0, 0), (5, 5))
    doc.modelspace().add_blockref(name, (2, 3))
    for key, path, positions in references:
        xref = doc.blocks.new(key)
        xref.block.dxf.flags = 4
        xref.block.dxf.xref_path = path
        for x, y, *rotation in positions:
            doc.modelspace().add_blockref(
                key, (x, y), dxfattribs={"rotation": rotation[0] if rotation else 0}
            )
    buffer = StringIO()
    doc.write(buffer)
    return buffer.getvalue().encode()


def import_cad(client, p, name, data):
    src = upload(client, p, name, "image/vnd.dxf", "dxf", data)
    req = {
        "source_version_id": src["source_version_id"],
        "mapping_profile_id": None,
        "calibration_version_id": None,
        "cad_mode": "instances",
    }
    job = write(client, "POST", p + "/imports", req)
    assert job.status_code == 202, job.text
    jid = job.json()["job_id"]
    assert worker.run_one()
    result = client.get(p + "/jobs/" + jid).json()
    assert result["status"] == "succeeded", result.get("error_code")
    return src, jid


def test_pre_attribute_model_placement_remains_readable_on_remapping(
    client, monkeypatch
):
    from services.backend.app import cad_store, import_jobs
    from services.backend.app.adapters.dxf import parse
    from services.backend.app.store import Problem, connect

    project = new_project(client)
    doc = ezdxf.new("R2013")
    doc.blocks.new("symbol").add_circle((0, 0), 1)
    insert = doc.modelspace().add_blockref("symbol", (2, 4))
    insert.add_attrib("COUNT", "2")
    output = StringIO()
    doc.write(output)
    raw = output.getvalue().encode()
    # Reproduce both reads of the immutable pre-attribute v3 asset.
    monkeypatch.setattr(import_jobs, "DXF_INSTANCES", 3)
    current_placement = cad_store._placement
    with monkeypatch.context() as old_reader:

        def legacy(attrs):
            result = current_placement(attrs)
            result.pop("attached_attributes", None)
            return result

        old_reader.setattr(cad_store, "_placement", legacy)
        src, _ = import_cad(client, project, "placed.dxf", raw)
    sid = src["source_version_id"]
    url = project + "/sources/" + sid + "/cad-definitions"
    prior = client.get(url)
    assert prior.status_code == 200
    mapping = {
        "mapping_profile_id": "rechecked",
        "version": "2",
        "source_kind": "dxf",
        "source_version_id": sid,
        "entries": [],
    }
    assert (
        write(client, "POST", project + "/mapping-profiles", mapping).status_code == 201
    )
    run = write(
        client,
        "POST",
        project + "/imports",
        {
            "source_version_id": sid,
            "cad_mode": "instances",
            "mapping_profile_id": "rechecked",
            "calibration_version_id": None,
        },
    ).json()
    assert worker.run_one()
    assert (
        client.get(project + "/jobs/" + run["job_id"]).json()["status"] == "succeeded"
    )
    refreshed = client.get(url)
    assert refreshed.content == prior.content
    feature = client.get(project + "/imports/" + run["job_id"] + "/candidates").json()[
        "items"
    ][0]["feature"]
    assert feature["attributes"]["attached_attributes"][0]["value"] == "2"
    parsed = parse(raw, version=3)
    parsed["items"][0]["attributes"]["insert_point"][0] += 1
    with (
        connect() as db,
        pytest.raises(Problem, match="immutable definition") as conflict,
    ):
        cad_store.save_definitions(
            db, src["project_id"], sid, parsed["cad_definitions"], parsed["items"]
        )
    assert conflict.value.code == "CAD_DEFINITION_CONFLICT"


def test_archive_dwg_and_verified_conversion(client):
    p = new_project(client)
    # Header-shaped dummy original exercises archival, never asserted to be interpretable CAD.
    original = b"AC1027\x00" + b"synthetic archive" * 16
    orig = upload(client, p, "authored.dwg", "image/vnd.dwg", "dwg", original)
    assert orig["data_policy"] == "external_ai_disabled"
    denied = write(
        client,
        "POST",
        p + "/imports",
        {
            "source_version_id": orig["source_version_id"],
            "calibration_version_id": None,
            "mapping_profile_id": None,
        },
    )
    assert denied.status_code == 422
    raw = drawing("Demo")
    derivative = upload(client, p, "edition.dxf", "image/vnd.dxf", "dxf", raw)
    body = {
        "conversion_id": "edition-one",
        "original_source_version_id": orig["source_version_id"],
        "derived_source_version_id": derivative["source_version_id"],
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "derived_sha256": hashlib.sha256(raw).hexdigest(),
        "tool": "Synthetic fixture",
        "tool_version": "1",
        "options": ["test only"],
        "converted_at": "2026-01-02T10:00:00Z",
        "source_unit": "mm",
        "coordinate_note": "Test frame",
        "handle_audit": {
            "assessed_scope": "illustrative local audit",
            "unchanged": ["AB"],
            "changed": [{"original": "C", "derived": "D"}],
            "missing": ["11"],
            "added": ["22"],
        },
        "warnings": ["Dummy original is for archival tests only."],
    }
    route = p + "/cad/conversions"
    assert (
        write(client, "POST", route, {**body, "original_sha256": "0" * 64}).status_code
        == 422
    )
    bad = {**body, "handle_audit": {**body["handle_audit"], "missing": ["aB"]}}
    assert write(client, "POST", route, bad).status_code == 422
    created = write(client, "POST", route, body)
    assert created.status_code == 201, created.text
    assert (
        client.get(route + "/edition-one").json()
        == created.json()
        == checked("CadConversion", created.json())
    )
    assert write(client, "POST", route, {**body, "warnings": []}).status_code == 409
    other = new_project(client)
    assert write(client, "POST", other + "/cad/conversions", body).status_code == 404
    assert (
        client.get(
            route + "/edition-one", headers={"Authorization": "Bearer local-viewer"}
        ).status_code
        == 403
    )


def test_dwg_stays_private_in_opt_in_project_and_bundle_rejects_transfer_enabled_dxf(
    client,
):
    p = new_project(client)
    assert (
        write(client, "PATCH", p, {"data_policy": "external_ai_allowed"}).status_code
        == 200
    )
    data = b"AC1027" + b"archive only" * 8
    req = {
        "name": "archive-test.dwg",
        "kind": "dwg",
        "mime_type": "image/vnd.dwg",
        "synthetic": True,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    denied = write(client, "POST", p + "/uploads", {**req, "allow_external_ai": True})
    assert denied.status_code == 403 and denied.json()["code"] == "EXTERNAL_AI_DENIED"
    stored = upload(client, p, req["name"], req["mime_type"], "dwg", data)
    assert stored["data_policy"] == "external_ai_disabled"
    src, jid = import_cad(client, p, "external-ok.dxf", drawing("Synthetic"))
    assert src["data_policy"] == "external_ai_allowed"
    res = write(
        client,
        "POST",
        p + "/cad/bundles",
        {
            "bundle_id": "review",
            "drawings": [
                {
                    "alias": "test.dxf",
                    "source_version_id": src["source_version_id"],
                    "import_result_id": jid,
                }
            ],
        },
    )
    assert res.status_code == 422 and res.json()["code"] == "CAD_SOURCE_POLICY"


def test_approved_bundle_resolves_placements_and_keeps_unsafe_paths_as_evidence(client):
    p = new_project(client)
    owner, oid = import_cad(
        client,
        p,
        "host.dxf",
        drawing(
            "SymbolOne",
            [
                ("Repeated", "Bg.dwg", [(3, 4), (13, 14)]),
                ("Absent", "not-provided.dwg", [(0, 0)]),
                ("External", "../outside.dwg", [(0, 0)]),
            ],
        ),
    )
    target, tid = import_cad(client, p, "ref.dxf", drawing("SymbolTwo"))
    sid = owner["source_version_id"]
    paged = p + "/imports/" + oid + "/candidates"
    candidates = client.get(paged).json()["items"]
    candidate = candidates[-1]
    select = {"candidate_id": candidate["candidate_id"], "limit": 1}
    assert client.get(paged, params=select).json() == {
        "items": [candidate],
        "next_cursor": None,
    }
    assert (
        client.get(p + "/imports/" + tid + "/candidates", params=select).json()["items"]
        == []
    )
    assert (
        client.get(
            paged, params={**select, "cursor": candidate["candidate_id"]}
        ).json()["items"]
        == []
    )
    endpoint = p + "/sources/" + sid + "/cad-definitions"
    definition = client.get(endpoint, params={"reader_version": 5})
    assert definition.status_code == 200
    # No fallback to the current version for the permanently pinned legacy URL.
    assert client.get(endpoint).status_code == 404
    assert client.get(endpoint, params={"reader_version": 3}).status_code == 404
    assert client.get(endpoint, params={"reader_version": 4}).status_code == 404
    data = checked("CadDefinitionSet", definition.json())
    assert sum(d["name"] == "SymbolOne" for d in data["definitions"]) == 1
    assert (
        len(
            next(
                d
                for d in data["definitions"]
                if d["definition_id"] == data["model_definition_id"]
            )["placements"]
        )
        == 5
    )
    assert (
        definition.headers["ETag"]
        == '"' + hashlib.sha256(definition.content).hexdigest() + '"'
    )
    body = {
        "bundle_id": "set-one",
        "drawings": [
            {"alias": "host.dwg", "source_version_id": sid, "import_result_id": oid},
            {
                "alias": "bg.dwg",
                "source_version_id": target["source_version_id"],
                "import_result_id": tid,
            },
        ],
    }
    url = p + "/cad/bundles"
    created = write(client, "POST", url, body)
    assert created.status_code == 201, created.text
    bundle = checked("CadBundle", created.json())
    assert bundle["registration_status"] == "review_required"
    assert [r["status"] for r in bundle["placements"]].count(
        "registration_required"
    ) == 2
    assert {r["status"] for r in bundle["placements"]} == {
        "registration_required",
        "unsafe_path",
        "missing",
    }
    placed = [r for r in bundle["placements"] if r["target_source_version_id"]]
    assert len({r["insert_handle"] for r in placed}) == 2
    assert {tuple(r["transform"][12:14]) for r in placed} == {(3, 4), (13, 14)}
    assert client.get(url + "/set-one").json() == bundle
    assert client.get(url).json()["items"] == [bundle]
    assert (
        write(
            client,
            "POST",
            url,
            {
                **body,
                "drawings": [
                    body["drawings"][0],
                    {**body["drawings"][1], "alias": "HOST.DWG"},
                ],
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            url,
            {
                **body,
                "bundle_id": "escape",
                "drawings": [{**body["drawings"][0], "alias": "C:/x.dwg"}],
            },
        ).status_code
        == 422
    )


def test_cyclic_nested_reference_preserves_transform_and_skips_recursive_expansion(
    client,
):
    p = new_project(client)
    raw = ezdxf.new("R2013")
    external = raw.blocks.new("External")
    external.block.dxf.flags = 4
    external.block.dxf.xref_path = "next.dwg"
    parent = raw.blocks.new("Group")
    parent.add_blockref("External", (4, 3))
    raw.modelspace().add_blockref(
        "Group", (2, 6), dxfattribs={"rotation": 90, "xscale": 2}
    )
    f = StringIO()
    raw.write(f)
    src, i = import_cad(client, p, "host.dxf", f.getvalue().encode())
    target, j = import_cad(
        client, p, "next.dxf", drawing("Marker", [("Host", "host.dwg", [(0, 0)])])
    )
    body = {
        "bundle_id": "cycle",
        "drawings": [
            {
                "source_version_id": src["source_version_id"],
                "import_result_id": i,
                "alias": "host.dwg",
            },
            {
                "source_version_id": target["source_version_id"],
                "import_result_id": j,
                "alias": "next.dwg",
            },
        ],
    }
    r = write(client, "POST", p + "/cad/bundles", body)
    assert r.status_code == 201, r.text
    a, b = r.json()["placements"]
    assert a["status"] == b["status"] == "cycle"
    assert len(a["insert_path"]) == 2
    assert a["transform"][12:14] == pytest.approx([-1, 14])


def test_registration_needs_verified_control_points_including_target_with_unknown_units(
    client,
):
    p = new_project(client)
    host_src, hjob = import_cad(
        client,
        p,
        "owner.dxf",
        drawing("Owner", [("Ref", "child.dwg", [(100, 0), (500, 1000, 90)])]),
    )
    raw = ezdxf.new("R2013")
    raw.header["$INSUNITS"] = 0
    raw.modelspace().add_line((0, 0), (1000, 0))
    output = StringIO()
    raw.write(output)
    child_src, cjob = import_cad(client, p, "child.dxf", output.getvalue().encode())
    members = [
        {
            "source_version_id": host_src["source_version_id"],
            "import_result_id": hjob,
            "alias": "owner.dwg",
        },
        {
            "source_version_id": child_src["source_version_id"],
            "import_result_id": cjob,
            "alias": "child.dwg",
        },
    ]
    route = p + "/cad/bundles"
    draft = write(
        client, "POST", route, {"bundle_id": "draft-refs", "drawings": members}
    )
    assert draft.status_code == 201
    first = draft.json()["placements"][0]
    assert first["status"] == "registration_required"
    assert first["display_transform"] == pytest.approx([0.001, 0, 0.1, 0, 0.001, 0])
    branch = client.get(p + "/branches/branch_main").json()
    frame = client.get(p + "/scenes/" + branch["head_revision_id"]).json()[
        "frame_version_id"
    ]
    for member, unit, offset in zip(members, ["mm", "unknown"], [0, 0.1], strict=True):
        sid = member["source_version_id"]
        cid = "cal-" + unit
        cp = [
            {"source": [x, y], "target": [offset + x * 0.001, y * 0.001]}
            for x, y in ((0, 0), (1000, 0), (500, 500))
        ]
        cal = {
            "calibration_version_id": cid,
            "source_version_id": sid,
            "frame_version_id": frame,
            "model": "similarity_2d",
            "source_unit": unit,
            "source_axis": "y_up",
            "status": "confirmed",
            "control_points": cp,
            "matrix_row_major": [0.001, 0, offset, 0, 0.001, 0, 0, 0, 1],
            "evidence_ids": [],
            "residual_m": None,
        }
        posted = write(client, "POST", p + "/calibrations", cal)
        assert posted.status_code == 201, posted.text
        member["calibration_version_id"] = cid
    confirmed = write(
        client,
        "POST",
        route,
        {
            "bundle_id": "verified-refs",
            "drawings": members,
            "registration_tolerance_m": 0.001,
        },
    )
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["registration_status"] == "review_required"
    first, second = confirmed.json()["placements"]
    assert first["status"] == "resolved" and first["registration_error_m"] < 0.001
    assert second["status"] == "registration_required"
    extra = {
        **cal,
        "calibration_version_id": "second-placement",
        "control_points": [
            {"source": [x, y], "target": [0.5 - y * 0.001, 1 + x * 0.001]}
            for x, y in ((0, 0), (1000, 0), (0, 500))
        ],
        "matrix_row_major": [0, -0.001, 0.5, 0.001, 0, 1, 0, 0, 1],
    }
    registered = write(client, "POST", p + "/calibrations", extra)
    assert registered.status_code == 201, registered.text
    override = {
        "owner_source_version_id": host_src["source_version_id"],
        "insert_path": second["insert_path"],
        "target_source_version_id": child_src["source_version_id"],
        "calibration_version_id": extra["calibration_version_id"],
    }
    request = {
        "bundle_id": "placed-twice",
        "drawings": members,
        "registration_tolerance_m": 0.001,
    }
    unverified = {**extra, "calibration_version_id": "two-only", "control_points": extra["control_points"][:2]}
    assert write(client, "POST", p + "/calibrations", unverified).status_code == 201
    held = write(
        client, "POST", route,
        {**request, "placement_calibrations": [{**override, "calibration_version_id": "two-only"}]},
    )
    assert held.status_code == 422 and "CAD_SCALE_REVIEW" in held.text
    for invalid in (
        {"insert_path": ["not-present"]},
        {"target_source_version_id": host_src["source_version_id"]},
        {"calibration_version_id": members[0]["calibration_version_id"]},
    ):
        bad = write(
            client,
            "POST",
            route,
            {**request, "placement_calibrations": [{**override, **invalid}]},
        )
        assert bad.status_code == 422, bad.text
    dup = write(
        client,
        "POST",
        route,
        {**request, "placement_calibrations": [override, override]},
    )
    assert dup.status_code == 422
    version = write(
        client, "POST", route, {**request, "placement_calibrations": [override]}
    )
    assert version.status_code == 201, version.text
    assert version.json()["registration_status"] == "confirmed"
    placements = version.json()["placements"]
    assert all(r["status"] == "resolved" for r in placements)
    assert (
        placements[0]["target_source_version_id"]
        == placements[1]["target_source_version_id"]
    )
    assert placements[0]["display_transform"] != placements[1]["display_transform"]
    assert placements[1]["calibration_version_id"] == extra["calibration_version_id"]
    assert client.get(route + "/verified-refs").json() == confirmed.json()
    assert client.get(route + "/draft-refs").json() == draft.json()
