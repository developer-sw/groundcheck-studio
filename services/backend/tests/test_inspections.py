"""Inspection publication, role-specific evidence and replay on a real PostGIS transaction."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from services.backend.app import inspections
from services.backend.app.inspection_sources import measurement, states
from services.backend.app.store import Problem, connect
from services.backend.tests.test_change_impact_runs import comparison, ok, ready  # noqa: F401
from services.backend.tests.test_collaboration_exports import drain
from services.backend.tests.test_import_flow import result, start, upload
from services.backend.tests.test_projects import write


@pytest.fixture
def applied(client, comparison):  # noqa: F811
    p, etag, body = comparison
    job = ok(write(client, "POST", p + "/change-impact-runs", body, etag=etag), 202)
    ready(client, p, job)
    basis = {
        k: body[k]
        for k in (
            "base_review_context_id",
            "preview_id",
            "candidate_sha256",
            "payload_sha256",
        )
    }
    receipt = ok(
        write(
            client,
            "POST",
            p + "/branches/branch_main/change-sets/" + body["change_set_id"] + "/apply",
            {**basis, "acknowledged_finding_ids": []},
            etag=etag,
        )
    )
    request = {
        "action": "inspect",
        "run_id": None,
        "branch_id": "branch_main",
        "review_context_id": receipt["review_context_id"],
    }
    return p, request, f'"{receipt["branch_version"]}"'


def test_inspection_transaction_and_corrections(client, applied, monkeypatch):
    p, req, etag = applied
    project = p.split("/")[-1]

    def post(body, key=None, match=etag):
        return write(client, "POST", p + "/inspections", body, key=key, etag=match)

    def counts():
        with connect() as db:
            return tuple(
                db.execute(
                    "SELECT count(*) AS n FROM " + table + " WHERE project_id=%s",
                    (project,),
                ).fetchone()["n"]
                for table in (
                    "inspection_runs",
                    "inspection_decisions",
                    "command_receipts",
                    "inspection_bindings",
                    "contexts",
                    "jobs",
                )
            )

    def fail(name, value):
        if name == "InspectionHistory":
            raise Problem(422, "PREPUBLICATION_REJECTED", "Invalid final envelope")
        return checked(name, value)

    checked = inspections.checked
    key = str(uuid4())

    def rejected(command):
        before = counts()
        with monkeypatch.context() as patch:
            patch.setattr(inspections, "checked", fail)
            assert post(command, key).json()["code"] == "PREPUBLICATION_REJECTED"
        assert counts() == before

    rejected(req)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, again = pool.map(lambda _: ok(post(req, key)), range(2))
    assert first == again
    (run,) = first["runs"]
    assert run["impact_run_id"]
    a, b, x = sorted(run["items"], key=lambda item: item["entity_id"])
    assert a["approval"]["page"] == 1 and a["approval"]["mm"] == "1200"
    assert a["order"]["locator"] == a["quantity"]["locator"] == "R2C4"
    assert a["order"]["source_sha256"] != a["quantity"]["source_sha256"]
    assert a["order"]["row_key"] == "PO-A" and a["quantity"]["row_key"] == "AB-A"
    assert a["drawing"]["locator"] == "45" and a["references"][0]["locator"] == "37"
    assert a["tree_id"] == "T-A" and "T-A" in a["relation"]["quote"]
    assert all(a[k]["delta_mm"] == "600" for k in ("order", "quantity", "drawing"))
    assert (
        b["order_state"] == "match" and x["order_state"] == x["ab_state"] == "unknown"
    )
    assert post(req).status_code == 409
    decision = dict(
        req,
        run_id=run["run_id"],
        action="decide",
        entity_id=a["entity_id"],
        scope="order",
        decision="reject",
        reason="발주 정정",
    )
    assert post(decision, key).status_code == 409
    assert post(dict(decision, reason=" ")).status_code == 422
    assert post(dict(decision, decision="approve")).status_code == 409
    key = str(uuid4())
    rejected(decision)
    saved = ok(post(decision, key))
    assert len(saved["decisions"]) == 1 and post(decision).status_code == 409
    assert post(decision, key).json() == saved

    def replace(content):
        src = upload(
            client, p, "purchase-order.csv", "text/csv", "csv", content.encode()
        )
        sid = src["source_version_id"]
        result(client, p, start(client, p, sid))
        return dict(
            req,
            run_id=run["run_id"],
            action="replace",
            role="order",
            source_version_id=sid,
        )

    header = "procurement_item_id,entity_id,label,ordered_height_mm\n"
    row = "PO-A,S-A,지주,1200\n"
    assert post(replace(header + row + row)).status_code == 422
    body = replace(header + 'PO-B,S-B,"첫 줄\n둘째 줄",1800\n' + row)
    assert post(dict(body, role="drawing")).status_code == 422
    assert post(dict(body, role="quantity")).status_code == 422
    key = str(uuid4())
    rejected(body)
    pending = ok(post(body, key))
    assert pending["pending"] and pending["runs"] == [run]
    new = pending["branch"]
    token = f'"{new["branch_version"]}"'
    assert post(decision).status_code == 412
    assert (
        post(
            dict(decision, review_context_id=new["active_review_context_id"]),
            match=token,
        ).status_code
        == 422
    )
    saved2 = ok(
        post(
            dict(
                req,
                review_context_id=new["active_review_context_id"],
                run_id=run["run_id"],
            ),
            match=token,
        )
    )
    old, current = saved2["runs"]
    assert old == run and current["prior_run_id"] == old["run_id"]
    assert current["design_receipt"] == old["design_receipt"]
    item = next(i for i in current["items"] if i["entity_id"] == "S-A")
    assert (item["order"]["delta_mm"], item["order"]["locator"]) == ("0", "R3C4")
    assert item["quantity"] == a["quantity"] and item["drawing"] == a["drawing"]
    approval = dict(
        decision,
        run_id=current["run_id"],
        review_context_id=current["review_context_id"],
        decision="approve",
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(
            pool.map(lambda _: post(approval, match=token).status_code, range(2))
        ) == [200, 409]
    selection = {
        "run_id": run["run_id"],
        "decision_ids": [saved["decisions"][0]["decision_id"]],
    }
    output = {
        "branch_id": run["branch_id"],
        "review_context_id": run["review_context_id"],
        "format": "json",
        "template_version": "p6-v1",
        "report_type": "as_built",
        "inspection_report": selection,
        "include_sections": [],
        "selection": {},
        "analysis_run_ids": [],
        "quantity_run_id": None,
        "check_run_ids": [],
    }

    def export(payload):
        return write(client, "POST", p + "/exports", payload)

    assert (
        export(dict(output, review_context_id=current["review_context_id"])).status_code
        == 422
    )
    assert (
        export(
            dict(output, inspection_report=dict(selection, decision_ids=[]))
        ).status_code
        == 422
    )
    job = ok(export(output), 202)
    drain()
    assert job["job_id"] == ok(export(output), 202)["job_id"]
    assert ok(client.get(p + "/jobs/" + job["job_id"]))["status"] == "succeeded"


@pytest.mark.parametrize(
    ("raw", "unit", "expected"),
    [
        ("1.2", "m", "0"),
        ("1200", "mm", "0"),
        ("1", "m", "-200"),
        ("1.2000000000000001", "m", "0.0000000000001"),
        ("1.2", "inch", None),
        ("", "mm", None),
        ("-1", "m", None),
    ],
)
def test_exact_differences(raw, unit, expected):
    src = {"source_version_id": "file", "sha256": "a" * 64, "name": "input"}
    value = measurement(src, raw=raw, unit=unit, baseline={"mm": "1200"})
    assert value["delta_mm"] == expected
    match = {"mm": "1200", "delta_mm": "0"}
    assert states(value, match, value)[1] == (
        "unknown" if expected is None else "match" if expected == "0" else "conflict"
    )


def test_branch_receipts_and_decision_authority(client, applied):
    from services.backend.tests.test_impact_graph import make_study
    from services.backend.tests.test_study_branches import fork

    p, req, etag = applied
    cid = req["review_context_id"]
    branch = ok(
        fork(
            client,
            p,
            cid,
            from_branch_id="branch_main",
            from_branch_version=int(etag.strip('"')),
        ),
        201,
    )
    other_branch = branch["branch_id"]
    action = p + "/inspections"
    view = ok(
        client.get(action, params={"branch_id": other_branch, "review_context_id": cid})
    )
    assert not view["design_receipt"] and not view["runs"]
    assert (
        write(
            client, "POST", action, dict(req, branch_id=other_branch), etag='"1"'
        ).json()["code"]
        == "DESIGN_REQUIRED"
    )
    first = ok(write(client, "POST", action, req, etag=etag))["runs"][0]
    d = dict(
        req,
        action="decide",
        run_id=first["run_id"],
        scope="order",
        entity_id="S-A",
        decision="hold",
        reason="범위 확인",
    )
    assert (
        write(
            client, "POST", action, dict(d, branch_id=other_branch), etag='"1"'
        ).status_code
        == 422
    )
    other = make_study(client)
    path = "/api/v1/projects/" + other["project_id"]
    assert (
        write(
            client,
            "POST",
            path + "/inspections",
            d,
            etag=client.get(path+"/branches/branch_main").headers["etag"],
        ).status_code
        == 409
    )
    for role in ("viewer", "editor", "reviewer"):
        assert (
            write(client, "PUT", p + "/members/local-viewer", {"role": role}).json()[
                "role"
            ]
            == role
        )
        r = write(client, "POST", action, d, actor="local-viewer", etag=etag)
        assert r.status_code == (200 if role == "reviewer" else 403), r.text[:160]
    assert r.json()["decisions"][0]["actor"] == "local-viewer"
    with connect() as db:
        project = p.split("/")[-1]
        for target, bid in [
            (project, other_branch),
            (other["project_id"], "branch_main"),
        ]:
            with pytest.raises(Problem, match="Choose completed records"):
                inspections.review_snapshot.receipt(
                    db, target, first["design_receipt"]["receipt_id"], bid
                )


def test_supersession_requires_unbroken_scope_and_property():
    from services.backend.app.inspection_sources import descends_from, drawing_values

    class Versions:
        def __init__(self):
            self.versions = {}

        def doc(self, table, key):
            assert table == "requirement_sets"
            return self.versions[key]

    versions = Versions()
    for current, prior in (("first", None), ("second", "first"), ("third", "second")):
        versions.versions[current] = {
            "previous_set_version_id": prior,
            "requirements": [
                {
                    "requirement_id": current,
                    "supersedes_requirement_id": prior,
                    "scope_entity_ids": ["p"],
                    "status": "accepted",
                    "values": [{"key": "height_m"}],
                }
            ],
        }
    assert descends_from(versions, "third", "third", "first", "p")
    versions.versions["second"]["requirements"][0]["scope_entity_ids"] = ["other"]
    assert not descends_from(versions, "third", "third", "first", "p")
    versions.versions["second"]["requirements"][0].update(
        scope_entity_ids=["p"], values=[{"key": "height_cm"}]
    )
    assert not descends_from(versions, "third", "third", "first", "p")
    with pytest.raises(Problem):
        drawing_values(
            [({"locator_type": "dxf_entity", "quote": "A reported 1.1 m"}, {})] * 2
        )
