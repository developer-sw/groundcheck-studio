"""Reviewed bounds and actions use a common comparison for drafts, baskets and publication."""

from copy import deepcopy

import pytest

from services.backend.app import requirement_conflicts as conflicts
from services.backend.app import worker
from services.backend.app.store import ROOT
from services.backend.tests.test_extraction_jobs import brief, queue, request_for
from services.backend.tests.test_import_flow import (
    apply,
    branch_info,
    new_project,
    result,
    start,
    upload,
)
from services.backend.tests.test_projects import write
from services.backend.tests.test_reimport import manual
from services.backend.tests.test_requirement_review import (
    candidates,
    review,
    review_body,
    set_body,
)


def bound(key, value, unit, op=None):
    return {
        "key": key,
        "value": value,
        "unit": unit,
        "state": "known",
        **({"operator": op} if op else {}),
    }


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (bound("min_width_m", 1800, "mm"), bound("max_width", 1.5, "m"), "incompatible"),
        (bound("min_width", 1.5, "m"), bound("max_width", 1800, "mm"), None),
        (bound("width", 1.5, "m", "gt"), bound("width", 1500, "mm", "lte"), "incompatible"),
        (bound("width", 1.5, "m", "gte"), bound("width", 1500, "mm", "lte"), None),
        (bound("width", 1.5, "m", "eq"), bound("max_width", 1500, "mm"), None),
        (bound("width", 1.8, "m", "eq"), bound("width", 1500, "mm", "lte"), "incompatible"),
        (bound("min_width", 1.5, "m"), bound("min_width", 1.8, "m"), "version_choice"),
        (bound("width", 2, "m", "eq"), bound("width", 2000, "mm", "eq"), "duplicate"),
        (bound("number", 2, "count", "gt"), bound("number", 3, "count", "lt"), "incompatible"),
        (bound("min_width", 1.8, "m"), bound("max_height", 1.5, "m"), None),
    ],
)
def test_unit_interval_and_boundary_comparisons(left, right, expected):
    a = {
        "requirement_id": "a",
        "target": "통로",
        "text": "",
        "strength": "hard",
        "scope_entity_ids": [],
        "values": [left],
    }
    b = {**a, "requirement_id": "b", "values": [right]}
    for first, second in ((a, b), (b, a)):
        issue = conflicts.compare(first, second)
        assert (issue.kind if issue else None) == expected


def scoped_project(client, kind):
    p = new_project(client)
    batch = []
    for index in (1, 2):
        xy = [10 * index, 0]
        entity = {
            "entity_id": f"{kind}-{index}",
            "label": f"{kind} {index}",
            "kind": kind,
            "geometry": {"type": "point", "coordinates": xy}
            if kind == "tree"
            else {"type": "polyline", "coordinates": [xy, [xy[0], 5]]},
            "type_schema_version": "1.0",
            "layer_id": "test_scope",
            "catalog_item_id": None,
            "properties": [],
            "vertical": {"status": "unknown", "z_min_m": None, "z_max_m": None, "note": None},
            "evidence_ids": [],
            "locked": False,
            "canonical_geometry_asset": None,
            "derived_mesh_asset_id": None,
        }
        batch.append({"type": "add_entity", "entity": entity, "requirement_ids": []})
    apply(client, p, manual(client, p, batch))
    assert worker.run_one()  # consume the snapshot-verification job
    return p


def inspect_draft(client, p, candidate, req):
    ctx, _ = branch_info(client, p)
    response = write(
        client,
        "POST",
        p + "/requirement-candidates/" + candidate["requirement_candidate_id"] + "/conflicts",
        {"base_review_context_id": ctx["review_context_id"], "requirement": req},
    )
    assert response.status_code == 200, response.text
    return response.json()["issues"]


def decide(client, p, candidate, req, previous=None):
    body = review_body(client, p, candidate, requirement=req, previous_review_id=previous)
    accepted = review(client, p, candidate, body)
    assert accepted.status_code == 200, accepted.text
    return accepted.json()


def preview(client, p, decisions):
    body = set_body(client, p, decisions)
    response = write(client, "POST", p + "/requirement-sets/preview", body)
    assert response.status_code == 200, response.text
    return response.json()["issues"]


def publish(client, p, decisions):
    return write(
        client,
        "POST",
        p + "/requirement-sets",
        set_body(client, p, decisions),
        etag=branch_info(client, p)[1],
    )


def test_changed_scope_and_operator_replace_obsolete_extraction_warnings(client):
    p = scoped_project(client, "path")
    srcs = [brief(client, p), brief(client, p, "brief-revised.dxf")]
    rows = candidates(client, p, srcs)
    low, high = sorted(
        [c for c in rows if c["requirement"]["values"][0]["key"] == "min_width"],
        key=lambda c: c["requirement"]["values"][0]["value"],
    )
    assert high["requirement_candidate_id"] in low["conflict_candidate_ids"]
    large = deepcopy(high["requirement"])
    large["target"] = "후문 노선 별칭"
    large["scope_entity_ids"] = ["path-1"]
    high_decision = decide(client, p, high, large)
    small = deepcopy(low["requirement"])
    small["scope_entity_ids"] = ["path-1", "path-2"]
    small["values"][0].update(key="width", operator="lte", value=1500, unit="mm")
    checks = inspect_draft(client, p, low, small)
    assert any(
        i["kind"] == "incompatible"
        and i["requirement_candidate_id"] == high["requirement_candidate_id"]
        for i in checks
    )
    low_decision = decide(client, p, low, small)
    basket = [low_decision, high_decision]
    assert [i["kind"] for i in preview(client, p, basket)] == ["incompatible"]
    before = branch_info(client, p)
    assert publish(client, p, basket).json()["code"] == "REQUIREMENT_CONFLICT"
    assert branch_info(client, p) == before
    small["scope_entity_ids"] = ["path-2"]
    assert inspect_draft(client, p, low, small) == []
    fixed = decide(client, p, low, small, low_decision["review_id"])
    assert preview(client, p, [fixed, high_decision]) == []
    saved = publish(client, p, [fixed, high_decision])
    assert saved.status_code == 201, saved.text
    assert len(saved.json()["requirements"]) == 2
    original = client.get(p + "/requirement-candidates/" + low["requirement_candidate_id"]).json()
    assert original["conflict_candidate_ids"] == low["conflict_candidate_ids"]
    assert original["requirement"] == low["requirement"]
    assert [d["review_id"] for d in original["review_history"]] == [
        fixed["review_id"],
        low_decision["review_id"],
    ]
    assert original["review_history"][1]["requirement"]["scope_entity_ids"] == ["path-1", "path-2"]


def test_active_keep_against_new_remove_uses_approved_scope(client):
    p = scoped_project(client, "tree")
    src = brief(client, p)
    tree = next(c for c in candidates(client, p, [src]) if c["topic"] == "유지")
    keep = deepcopy(tree["requirement"])
    keep["scope_entity_ids"] = ["tree-1"]
    keep_dec = decide(client, p, tree, keep)
    v1 = publish(client, p, [keep_dec]).json()
    baseline = branch_info(client, p)
    data = (
        (ROOT / "fixtures/requirements/brief-draft.dxf")
        .read_bytes()
        .replace("기존 수목 8개 유지".encode(), "이식 대상 수목 제거".encode())
    )
    removal_source = upload(client, p, "removal.dxf", "image/vnd.dxf", "dxf", data)
    result(client, p, start(client, p, removal_source["source_version_id"]))
    run = queue(client, p, request_for(client, p, [removal_source], "manual")).json()
    assert worker.run_one()
    ids = client.get(p + "/requirement-extractions/" + run["job_id"]).json()[
        "requirement_candidate_ids"
    ]
    raw = [client.get(p + "/requirement-candidates/" + cid).json() for cid in ids]
    candidate = next(c for c in raw if c["requirement"]["text"] == "이식 대상 수목 제거")
    remove = {
        **candidate["requirement"],
        "target": "이식 대상 수목",
        "topic": "제거",
        "scope_entity_ids": ["tree-1"],
    }
    finding = inspect_draft(client, p, candidate, remove)
    assert [(i["against"], i["kind"], i["requirement_id"]) for i in finding] == [
        ("active_requirement", "incompatible", keep["requirement_id"])
    ]
    dec = decide(client, p, candidate, remove)
    assert preview(client, p, [dec]) == finding
    assert publish(client, p, [dec]).status_code == 409 and branch_info(client, p) == baseline
    remove["scope_entity_ids"] = ["tree-2"]
    changed = decide(client, p, candidate, remove, dec["review_id"])
    assert preview(client, p, [changed]) == []
    v2 = publish(client, p, [changed])
    assert v2.status_code == 201 and keep_dec["requirement"] in v2.json()["requirements"]
    assert client.get(p + "/requirement-sets/" + v1["requirement_set_version_id"]).json() == v1


@pytest.mark.parametrize(
    ("low", "high", "upper", "allowed"),
    [
        (1.8, 1500, "lte", False),
        (1.5, 1800, "lte", True),
        (1.8, 1800, "lte", True),
        (1.8, 1800, "lt", False),
    ],
)
def test_reviewed_metric_interval_reaches_or_fails_publication(client, low, high, upper, allowed):
    project = new_project(client)
    a, b = brief(client, project), brief(client, project, "brief-revised.dxf")
    choices = [c for c in candidates(client, project, [a, b]) if c["topic"] == "폭"]
    assert len(choices) == 2
    approved = []
    for c, n, unit, op in zip(choices, [low, high], ["m", "mm"], ["gte", upper], strict=True):
        req = deepcopy(c["requirement"])
        req["values"][0].update(key="width", value=n, unit=unit, operator=op)
        approved.append(decide(client, project, c, req))
    before = branch_info(client, project)
    issues = preview(client, project, approved)
    assert [i["kind"] for i in issues] == ([] if allowed else ["incompatible"])
    response = publish(client, project, approved)
    if allowed:
        assert response.status_code == 201, response.text
        saved = client.get(
            project + "/requirement-sets/" + response.json()["requirement_set_version_id"]
        ).json()
        assert [r["values"][0]["operator"] for r in saved["requirements"]] == ["gte", upper]
        assert (
            branch_info(client, project)[0]["scene_revision_id"] == before[0]["scene_revision_id"]
        )
    else:
        assert response.status_code == 409 and branch_info(client, project) == before


def test_legacy_actions_and_reviewed_text_without_structured_topic():
    old = {
        "requirement_id": "a",
        "strength": "hard",
        "scope_entity_ids": ["bench-1"],
        "values": [],
        "text": "휴게시설 유지",
    }
    new = {
        **old,
        "requirement_id": "b",
        "target": "벤치 A",
        "topic": "유지",
        "text": "오래된 벤치를 철거한다",
    }
    assert conflicts.compare(old, new).kind == "incompatible"
    assert conflicts.compare(old, {**new, "text": "벤치 제거 여부 검토"}) is None
    assert conflicts.compare(old, {**new, "text": "벤치를 삭제하지 않는다"}) is None
    assert conflicts.compare(old, {**new, "scope_entity_ids": ["bench-2"]}) is None
    assert conflicts.compare(old, {**new, "topic": "삭제", "text": "휴게시설을 보존한다"}) is None
