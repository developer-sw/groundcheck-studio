"""Spatial, revision and authorization checks on disposable synthetic projects."""

import hashlib
import io
import json
from zipfile import ZipFile

import ezdxf
import pytest

from services.backend.app import site_editions, site_parser, site_review, site_trees
from services.backend.app.annex_plan import Collector
from services.backend.app.store import Problem, checked
from services.backend.tests.test_cad_buildings import ENTRY, bytes_of, drawing
from services.backend.tests.test_cad_closure import MM, line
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
from services.backend.tests.test_site_trees import drawings, plant


def sheet(doc, role):
    """Independent synthetic subjects. No identity hints in drawing numbers."""
    title, body = {
        "green": ("녹지 구적도", "녹지 면적 산출표"),
        "primary": ("교목 식재 계획도", "교목 수량표"),
        "planting": ("식재 계획도 (관목)", "관목 규격표"),
        "facility": ("시설 배치도", "시설 수량표"),
    }[role]
    doc.add_xref_def("shell.dwg", "Common")
    doc.modelspace().add_blockref("Common", (0, 0))
    page = doc.layout()
    page.add_text(title)
    page.add_text(body)
    page.add_text("QA-089")
    return doc


def confirm(client, p, binding):
    ctx, tag = branch_info(client, p)
    path = p + "/scenes/" + ctx["scene_revision_id"] + "/landscape-binding"
    selection = {
        "action": "check",
        "branch_id": "branch_main",
        "base_review_context_id": ctx["review_context_id"],
        "binding": binding,
    }
    preview = write(client, "POST", path, selection)
    assert preview.status_code == 200, preview.text
    assert preview.json()["status"] == "candidate", preview.text
    commit = {
        **selection,
        "action": "connect",
        "reason": "합성 시트 판독 확인",
        "proof_sha256": preview.json()["proof_sha256"],
    }
    result = write(client, "POST", path, commit, etag=tag)
    assert result.status_code == 200, result.text
    return result.json()


def test_registration_uses_empty_xref_definition_without_opening_its_path():
    doc = drawing()
    doc.add_xref_def("not-on-disk.dwg", "Common")
    insert = doc.modelspace().add_blockref("Common", (0, 0))
    assert len(insert.block()) == 0
    assert site_parser.registration(doc, 0.001) == "common"
    with pytest.raises(ValueError, match="CAD_UNITS_REQUIRED"):
        site_parser.registration(doc, 1)
    insert.dxf.xscale = -1
    with pytest.raises(ValueError, match="CAD_XREF_TRANSFORM_REQUIRED"):
        site_parser.registration(doc, 0.001)
    insert.dxf.xscale = 1
    doc.modelspace().add_blockref("Common", (10, 0))
    with pytest.raises(ValueError, match="CAD_COMMON_XREF_REQUIRED"):
        site_parser.registration(doc, 0.001)


def test_outline_uses_symbol_not_crown_keeps_holes_and_resolves_submillimetre_overlap():
    buildings = [
        {
            "entity_id": "outer",
            "geometry": {
                "rings": [
                    [[0, 0], [20, 0], [20, 15], [0, 15], [0, 0]],
                    [[3, 3], [6, 3], [6, 6], [3, 6], [3, 3]],
                ]
            },
        }
    ]
    trees = [
        {"path": "inside", "xy": [12, 6], "symbol_m": None},
        {"path": "courtyard", "xy": [4, 4], "symbol_m": 1},
        {"path": "tangent", "xy": [20.5, 6], "symbol_m": 1, "width_m": 5},
        {"path": "partial", "xy": [20.4996, 6], "symbol_m": 1, "width_m": 0.4},
        {"path": "crown-only", "xy": [-1, 3], "symbol_m": None, "width_m": 6},
    ]
    inside, partial = site_review.outline_checks(trees, buildings)
    assert inside["path"] == "inside" and inside["center_inside"]
    assert partial["path"] == "partial" and not partial["center_inside"]
    assert partial["symbol_overlap_m"] == pytest.approx(0.0004)


def test_layers_integrity_check_precedes_isolated_parsing(monkeypatch):
    monkeypatch.setattr(site_review.source_objects, "get_blob", lambda key: b"altered")
    with pytest.raises(Problem) as exc:
        site_review._layers(
            "bad",
            tuple((role, "0" * 64, role) for role in site_review.ROLES),
            tuple(MM),
        )
    assert exc.value.code == "STORAGE_INTEGRITY"


@pytest.mark.parametrize("missing", [True, False])
def test_partial_or_wrong_annex_edition_never_populates_scene_cache(
    monkeypatch, missing
):
    files = tuple(
        (r, hashlib.sha256(r.encode()).hexdigest(), r) for r in site_review.ROLES
    )
    monkeypatch.setattr(
        site_review.source_objects, "get_blob", lambda key: key.encode()
    )
    args = ("temporary-" + str(missing), files, tuple(MM))
    rows = {
        "trees": [],
        "schedule": [],
        "tree_notes": [],
        "differences": [],
        "areas": [],
        "lines": [],
        "levels": [],
        "fixtures": [],
        "ground_notes": [],
        "annex": Collector(MM).result([]),
    }
    broken = rows.copy()
    if missing:
        del broken["annex"]
    else:
        broken["annex"] = {**rows["annex"], "edition": "other-reader"}
    attempts = iter([broken, rows])
    monkeypatch.setattr(
        site_review.import_jobs, "parse_isolated", lambda *a: next(attempts)
    )
    with pytest.raises(Problem) as result:
        site_review._layers(*args)
    assert (result.value.status, result.value.code) == (503, "SITE_PLAN_VERSION")
    assert site_review._layers(*args)["annex"]["edition"] == site_editions.ANNEX_VIEW
    assert site_review._layers(*args)["annex"]["items"] == []


def _publish(client, p, doc, controls):
    sid = upload(client, p, "shell.dxf", "image/vnd.dxf", "dxf", bytes_of(doc))[
        "source_version_id"
    ]
    revision = branch_info(client, p)[0]["scene_revision_id"]
    frame = client.get(p + "/scenes/" + revision).json()["frame_version_id"]
    body = {
        "calibration_version_id": "site-anchor",
        "source_version_id": sid,
        "frame_version_id": frame,
        "model": "similarity_2d",
        "source_unit": "mm",
        "source_axis": "y_up",
        "status": "confirmed",
        "matrix_row_major": MM,
        "evidence_ids": [],
        "residual_m": None,
        "control_points": [
            {"source": [x, y], "target": [x / 1000, y / 1000]} for x, y in controls
        ],
    }
    created = write(client, "POST", p + "/calibrations", body)
    assert created.status_code == 201, created.text
    mapping = {
        "mapping_profile_id": "mapped",
        "version": "mapped",
        "source_version_id": sid,
        "source_kind": "dxf",
        "entries": [ENTRY],
    }
    assert write(client, "POST", p + "/mapping-profiles", mapping).status_code == 201
    queued = write(
        client,
        "POST",
        p + "/imports",
        {
            "source_version_id": sid,
            "cad_mode": "instances",
            "mapping_profile_id": "mapped",
            "calibration_version_id": "site-anchor",
        },
    )
    assert queued.status_code == 202, queued.text
    job = queued.json()["job_id"]
    _, candidates = result(client, p, job)
    building = next(c for c in candidates if c.get("entity"))
    ctx = activate(client, p, sid, "site-anchor", "mapped")
    receipt = apply(client, p, draft(client, p, job, building, ctx))
    return p + "/scenes/" + receipt["scene_revision_id"] + "/landscape"


def test_api_requires_independent_control_before_any_file_access(client):
    p = new_project(client)
    doc = drawing()
    line(doc, closed=True)
    endpoint = _publish(client, p, doc, [(0, 0), (1000, 0)])
    res = client.get(
        endpoint, params={k: "not-a-source" for k in site_review.ROLES[1:]}
    )
    assert res.status_code == 422 and res.json()["code"] == "SITE_FRAME_REQUIRED"


@pytest.mark.parametrize("reader", range(1, site_editions.CURRENT + 1))
def test_api_rechecks_access_after_parsing_and_on_warm_cache(
    client, tmp_path, monkeypatch, reader
):
    # Save a proof under the original reader or the current one, then
    # reopen both through today's service before revoking access.
    p = new_project(client)
    doc = drawing()
    line(doc, closed=True)
    endpoint = _publish(client, p, doc, [(0, 0), (1000, 0), (0, 1000)])
    a, b = drawings(ezdxf.units.MM)
    for layout in (a.modelspace(), b.modelspace()):
        plant(layout, (4499.6, 2000), xscale=1000, yscale=1000)
    params = {}
    for role, input_doc in zip(
        site_review.ROLES[1:], (drawing(), a, b, drawing()), strict=True
    ):
        input_doc.modelspace().add_text(role)
        sheet(input_doc, role)
        # Flag one fully synthetic test input as protected to exercise revocation.
        params[role] = upload(
            client,
            p,
            role + ".dxf",
            "image/vnd.dxf",
            "dxf",
            bytes_of(input_doc),
            synthetic=role != "planting",
        )["source_version_id"]
    with monkeypatch.context() as patch:
        patch.setattr(site_editions, "LATEST", f"site_study/{reader}")
        confirmation = confirm(client, p, params)
    params["review_context_id"] = confirmation["review_context_id"]
    before = branch_info(client, p)
    other = new_project(client)
    assert (
        client.get(
            endpoint, params=params, headers={"Authorization": "Bearer local-viewer"}
        ).status_code
        == 403
    )
    assert client.get(endpoint.replace(p, other), params=params).status_code == 404
    duplicate = client.get(endpoint, params={**params, "green": params["primary"]})
    assert duplicate.status_code == 422 and duplicate.json()["code"] == "SITE_FILE_SET"

    calls = []

    def parser(job, kind, data, version):
        assert job is None and kind == "site_study" and version == reader
        calls.append(kind)
        with ZipFile(io.BytesIO(data)) as z:
            assert sorted(z.namelist()) == sorted(
                [*site_review.ROLES, "matrix", "plan_review", "annex"]
            )
            assert z.read("plan_review") == b"site_ink/2"
            assert z.read("annex") == site_editions.ANNEX_VIEW.encode("ascii")
            assert json.loads(z.read("matrix")) == MM
            inputs = []
            for name in ("primary", "planting"):
                path = tmp_path / (name + ".dxf")
                path.write_bytes(z.read(name))
                inputs.append(path)
        # Use the real tree parser. The ground reader has its own fixture suite.
        layers = site_trees.read_trees(*inputs, MM)
        assert (
            write(client, "PATCH", p, {"data_policy": "synthetic_only"}).status_code
            == 200
        )
        return {
            **layers,
            "annex": Collector(MM).result([]),
            "areas": [],
            "lines": [],
            "levels": [],
            "fixtures": [],
            "ground_notes": [],
        }

    monkeypatch.setattr(site_review.import_jobs, "parse_isolated", parser)
    denied = client.get(endpoint, params=params)
    assert denied.status_code == 403 and denied.json()["code"] == "SOURCE_POLICY_DENIED"
    assert calls == ["site_study"]
    assert (
        write(client, "PATCH", p, {"data_policy": "external_ai_disabled"}).status_code
        == 200
    )
    report = client.get(endpoint, params=params)
    assert report.status_code == 200, report.text
    assert report.headers["cache-control"] == "private, no-store"
    item = checked("SiteStudy", report.json())
    assert item["matrix"] == MM and item["calibration_id"] == "site-anchor"
    assert item["layers"]["trees"][0]["match"] == "exact"
    (check,) = item["checks"]
    assert check["symbol_overlap_m"] == pytest.approx(0.0004)
    assert not check["center_inside"]
    assert (
        write(client, "PATCH", p, {"data_policy": "synthetic_only"}).status_code == 200
    )
    assert client.get(endpoint, params=params).status_code == 403
    assert calls == ["site_study"] and branch_info(client, p) == before
