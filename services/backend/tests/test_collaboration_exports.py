"""P6 integration tests use the seeded synthetic site and a per-test PostGIS schema."""

import csv
import hashlib
import io
import json
import struct
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from xml.etree import ElementTree

import ezdxf
import pytest

from services.backend.app import fixed_exports, worker
from services.backend.app.store import connect
from services.backend.tests.test_projects import DEMO, write
from services.backend.tests.test_scene_flow import BRANCH, prepare


def ok(response, status=200):
    assert response.status_code == status, response.text[:1000]
    return response.json()


def snapshot(client):
    branch = ok(client.get(BRANCH))
    return ok(
        client.get(
            DEMO + "/briefing",
            params={"review_context_id": branch["active_review_context_id"]},
        )
    )["snapshot"]


def enqueue(client, snap, fmt="json", **changes):
    body = {
        **snap["request"],
        "format": fmt,
        "template_version": "p6-v1",
        "include_sections": [],
        **changes,
    }
    return ok(write(client, "POST", DEMO + "/exports", body), 202)["job_id"]


def artifact(client, rid):
    path = DEMO + "/artifacts/" + rid
    info = ok(client.get(path))
    link = ok(client.get(path + "/download"))
    resp = client.get(link["download_url"])
    assert resp.status_code == 200
    assert hashlib.sha256(resp.content).hexdigest() == info["sha256"]
    return info, resp.content


def drain():
    while worker.run_one():
        pass


@pytest.mark.parametrize("fmt", ["pdf", "json", "csv", "svg", "glb", "dxf"])
def test_six_output_formats_preserve_scene(client, fmt):
    s = snapshot(client)
    rid = enqueue(client, s, fmt)
    drain()
    info, data = artifact(client, rid)
    assert info["review_context_id"] == s["context"]["review_context_id"]
    entities = s["docs"]["scene"]["entities"]
    if fmt == "pdf":
        assert data.startswith(b"%PDF-") and b"/FontFile2" in data
    if fmt == "json":
        assert json.loads(data)["review"]["docs"]["scene"] == s["docs"]["scene"]
        href = DEMO + "/exports/reopen"
        assert ok(client.get(href, params={"sha256": info["sha256"]})) == info
        assert (
            client.get(
                href, params={"sha256": hashlib.sha256(data + b" ").hexdigest()}
            ).status_code
            == 404
        )
    if fmt == "csv":
        assert list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))[0][0] == "구분"
    if fmt == "svg":
        assert {
            e.attrib["id"]
            for e in ElementTree.fromstring(data).iter()
            if "id" in e.attrib
        } == {e["entity_id"] for e in entities}
    if fmt == "glb":
        assert struct.unpack_from("<4sII", data) == (b"glTF", 2, len(data))
        length = struct.unpack_from("<I", data, 12)[0]
        g = json.loads(data[20 : 20 + length])
        assert {n["extras"]["entity_id"] for n in g["nodes"]} == {
            e["entity_id"] for e in entities
        }
    if fmt == "dxf":
        doc = ezdxf.read(io.StringIO(data.decode()))
        assert doc.units == 6 and not doc.audit().errors
        mapped = {
            e.get_xdata("GROUNDCHECK")[0].value: e
            for e in doc.modelspace()
            if e.has_xdata("GROUNDCHECK")
        }
        assert mapped.keys() == {e["entity_id"] for e in entities}
        for e in entities:
            out = mapped[e["entity_id"]]
            g = e["geometry"]
            if g["type"] == "point":
                assert tuple(out.dxf.insert)[:2] == pytest.approx(g["coordinates"])
            elif e["kind"] == "path":
                assert [tuple(x[:2]) for x in out.get_points()] == [
                    tuple(x) for x in g["coordinates"]
                ]
                assert out.dxf.const_width == next(
                    p["value"] for p in e["properties"] if p["key"] == "width_m"
                )


def test_frozen_output_and_actor_tickets(client):
    s = snapshot(client)
    key = str(uuid4())
    body = {
        **s["request"],
        "format": "json",
        "template_version": "p6-v1",
        "include_sections": [],
    }
    with ThreadPoolExecutor(2) as pool:
        first, second = list(
            pool.map(
                lambda _: ok(
                    write(client, "POST", DEMO + "/exports", body, key=key), 202
                ),
                range(2),
            )
        )
    assert first == second
    rid = first["job_id"]
    endpoint, request, _ = prepare(client)
    ok(write(client, "POST", endpoint, request, etag='"1"'))
    drain()
    _, data = artifact(client, rid)
    assert json.loads(data)["review"]["docs"]["scene"] == s["docs"]["scene"]
    assert (
        ok(client.get(BRANCH))["head_revision_id"] != s["context"]["scene_revision_id"]
    )
    link = ok(client.get(DEMO + "/artifacts/" + rid + "/download"))["download_url"]
    assert (
        client.get(link, headers={"Authorization": "Bearer local-viewer"}).status_code
        == 403
    )
    with connect() as db:
        db.execute("UPDATE artifact_tickets SET expires_at=clock_timestamp()")
    assert client.get(link).status_code == 403
    assert (
        write(client, "POST", DEMO + "/exports", body, actor="local-viewer").status_code
        == 403
    )
    assert (
        write(
            client,
            "POST",
            DEMO + "/exports",
            {**body, "quantity_run_id": "foreign-run"},
        ).status_code
        == 404
    )


@pytest.mark.parametrize("interrupt", ["revoke", "expire", "cancel", "policy"])
def test_publication_rechecks_authority_and_lease(client, monkeypatch, interrupt):
    s = snapshot(client)
    rid = enqueue(client, s)
    with connect() as db:
        job = worker.claim(db)
    original = fixed_exports.render
    if interrupt == "policy":
        # Use an actual existing version in the pin and narrow the project policy during rendering.
        with connect() as db:
            ids = s["sources_used"]
            if not ids:
                pytest.fail("synthetic site requires source references")
            db.execute(
                "UPDATE source_versions SET document=jsonb_set(document,'{synthetic}','false') WHERE id=%s",
                (ids[0],),
            )

    def render(*args):
        result = original(*args)
        if interrupt == "cancel":
            ok(
                write(
                    client,
                    "POST",
                    DEMO + "/jobs/" + rid + "/cancel",
                    {"reason": "검토 중 취소"},
                )
            )
        else:
            with connect() as db:
                if interrupt == "expire":
                    db.execute(
                        "UPDATE jobs SET lease_until=clock_timestamp() WHERE job_id=%s",
                        (rid,),
                    )
                if interrupt == "revoke":
                    db.execute(
                        "UPDATE memberships SET role='viewer' WHERE user_id='local-editor'"
                    )
                if interrupt == "policy":
                    db.execute(
                        "UPDATE projects SET document=jsonb_set(document,'{data_policy}','\"synthetic_only\"') WHERE project_id='project_demo'"
                    )
        return result

    monkeypatch.setattr(fixed_exports, "render", render)
    fixed_exports.run_job(job)
    with connect() as db:
        assert not db.execute(
            "SELECT 1 FROM export_artifacts WHERE id=%s", (rid,)
        ).fetchone()
        state = db.execute(
            "SELECT status FROM jobs WHERE job_id=%s", (rid,)
        ).fetchone()["status"]
        assert (
            state
            == {
                "expire": "running",
                "revoke": "failed",
                "policy": "failed",
                "cancel": "cancelled",
            }[interrupt]
        )
    if interrupt in ("expire", "cancel"):
        if interrupt == "cancel":
            ok(write(client, "POST", DEMO + "/jobs/" + rid + "/retry", None))
        monkeypatch.setattr(fixed_exports, "render", original)
        drain()
        artifact(client, rid)


def test_issue_thread_assignment_and_frozen_decision(client):
    s = snapshot(client)
    doc = {
        "review_context_id": s["context"]["review_context_id"],
        "entity_ids": [],
        "finding_ids": [],
        "title": "검토 의견",
        "description": "원문 확인",
        "position": [1, 2],
        "due_on": "2026-12-12",
        "assignee_user_id": "local-editor",
    }
    issue = ok(write(client, "POST", DEMO + "/issues", doc), 201)
    path = DEMO + "/issues/" + issue["issue_id"]
    comment = ok(write(client, "POST", path + "/comments", {"body": "검토 질문"}), 201)
    answer = ok(
        write(
            client,
            "POST",
            path + "/comments",
            {"body": "도면 재확인", "reply_to": comment["comment_id"]},
        ),
        201,
    )
    assert ok(client.get(path + "/comments"))["items"] == [comment, answer]
    assert (
        write(
            client,
            "POST",
            path + "/comments",
            {"body": "권한 확인"},
            actor="local-viewer",
        ).status_code
        == 403
    )
    state = {
        "status": "acknowledged",
        "resolution_reason": "수정 요청",
        "assignee_user_id": None,
        "expected_version": 1,
    }
    assert ok(write(client, "PATCH", path, state))["review_version"] == 2
    assert write(client, "PATCH", path, state).status_code == 412
    assert (
        write(
            client,
            "PATCH",
            path,
            {**state, "expected_version": 2, "status": "resolved"},
        ).status_code
        == 403
    )
    assert snapshot(client)["issues"][0]["comments"] == [comment, answer]


def move(client, branch, eid, dy):
    state = ok(client.get(DEMO + "/branches/" + branch))
    change_id = str(uuid4())
    change = dict(
        project_id="project_demo",
        branch_id=branch,
        change_set_id=change_id,
        base_review_context_id=state["active_review_context_id"],
        base_scene_revision_id=state["head_revision_id"],
        origin="manual",
        reason="합성 위치 검토",
        evidence_ids=[],
        commands=[
            dict(
                type="translate_entity",
                entity_id=eid,
                delta_m=[0, dy, 0],
                requirement_ids=[],
            )
        ],
    )
    ok(write(client, "POST", DEMO + "/change-sets", change), 201)
    pv = ok(
        write(client, "POST", DEMO + "/change-sets/" + change_id + "/preview", None)
    )
    return approve_preview(client, branch, change_id, pv, state["branch_version"])


def approve_preview(client, branch, change_id, pv, version):
    receipt = {
        k: pv[k]
        for k in (
            "preview_id",
            "candidate_sha256",
            "payload_sha256",
            "base_review_context_id",
        )
    }
    return write(
        client,
        "POST",
        DEMO + "/branches/" + branch + "/change-sets/" + change_id + "/apply",
        {**receipt, "acknowledged_finding_ids": []},
        etag=f'"{version}"',
    )


@pytest.mark.parametrize(
    "concurrent", ["independent", "same_object", "source_advanced"]
)
def test_three_way_review_does_not_overwrite_unreviewed_edits(client, concurrent):
    cid = snapshot(client)["context"]["review_context_id"]
    source = ok(
        write(
            client,
            "POST",
            DEMO + "/branches",
            {"name": "검토 분기", "from_review_context_id": cid},
        ),
        201,
    )["branch_id"]
    src = ok(move(client, source, "tree_001", 1))
    dst = ok(
        move(
            client,
            "branch_main",
            "tree_001" if concurrent == "same_object" else "tree_002",
            2,
        )
    )
    compare = {
        "base_review_context_id": cid,
        "source_branch_id": source,
        "target_branch_id": "branch_main",
    }
    path = DEMO + "/merge-previews"
    delta = ok(write(client, "POST", path, compare))
    assert delta["ancestor_scene_revision_id"] == "scene_demo_v1"
    assert delta["conflicting_entity_ids"] == (
        ["tree_001"] if concurrent == "same_object" else []
    )
    changes = {
        **compare,
        "selected_entity_ids": ["tree_001"],
        "source_version": src["branch_version"],
        "target_version": dst["branch_version"],
    }
    etag = f'"{dst["branch_version"]}"'
    if concurrent == "same_object":
        assert ok(write(client, "POST", path, changes, etag=etag))["preview"] is None
        changes["resolutions"] = {"tree_001": "candidate"}
    pv = ok(write(client, "POST", path, changes, etag=etag))
    assert pv["preview"] and not pv["preview"]["blocking_errors"]
    if concurrent == "source_advanced":
        ok(move(client, source, "tree_003", 1))
        stale = approve_preview(
            client,
            "branch_main",
            pv["change_set_id"],
            pv["preview"],
            dst["branch_version"],
        )
        assert stale.status_code == 409 and stale.json()["code"] == "MERGE_STALE"
        return
    receipt = ok(
        approve_preview(
            client,
            "branch_main",
            pv["change_set_id"],
            pv["preview"],
            dst["branch_version"],
        )
    )

    def entities(rev):
        return {
            e["entity_id"]: e
            for e in ok(client.get(DEMO + "/scenes/" + rev))["entities"]
        }

    merged = entities(receipt["scene_revision_id"])
    assert merged["tree_001"] == entities(src["scene_revision_id"])["tree_001"]
    assert merged["tree_002"] == entities(dst["scene_revision_id"])["tree_002"]
    assert not snapshot(client)["records"]["approvals"]


def test_reviewer_decision_pins_hard_findings_and_request(client):
    from services.backend.tests.test_generation_jobs import inputs

    input_doc, etag = inputs(client, updated=True)
    with connect() as db:
        db.execute(
            "INSERT INTO memberships VALUES ('project_demo','local-reviewer','reviewer')"
        )
    cid = input_doc["review_context_id"]
    rr = ok(
        write(
            client,
            "POST",
            DEMO + "/review-requests",
            {
                "review_context_id": cid,
                "reviewer_user_ids": ["local-reviewer"],
                "note": "미해결 조건 검토",
            },
        ),
        201,
    )
    chk = ok(write(client, "POST", DEMO + "/checks", {"review_context_id": cid}), 202)[
        "job_id"
    ]
    drain()
    findings = ok(client.get(DEMO + "/checks/" + chk))["findings"]
    hard = [
        f["finding_id"]
        for f in findings
        if f["enforcement"] == "hard" and f["outcome"] in ("fail", "unknown")
    ]
    assert hard
    req = dict(
        branch_id="branch_main",
        reason="입력 자료 확인을 조건으로 검토",
        decision="approved_for_planning",
        review_context_id=cid,
        check_run_ids=[chk],
        unresolved_finding_ids=[],
        selection={"review_request_ids": [rr["review_request_id"]]},
    )

    def decide(role, doc):
        return write(client, "POST", DEMO + "/approvals", doc, actor=role, etag=etag)

    assert decide("local-viewer", req).status_code == 403
    assert decide("local-editor", req).status_code == 403
    assert decide("local-reviewer", req).status_code == 422
    for decision in ("approved_with_conditions", "changes_requested", "rejected"):
        a = ok(
            decide(
                "local-reviewer",
                {**req, "decision": decision, "unresolved_finding_ids": hard},
            ),
            201,
        )
        assert a["conditions"] == sorted(hard) and a["reviewer_user_ids"] == [
            "local-reviewer"
        ]
        assert len(a["reviewed_input_sha256"]) == 64
    previous = ok(client.get(DEMO + "/approvals"))
    ok(move(client, "branch_main", "tree_001", 1))
    assert ok(client.get(DEMO + "/approvals")) == previous
    assert not snapshot(client)["records"]["approvals"]
