import json
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest

from services.backend.app import proposal_intent as intent
from services.backend.app.store import ROOT, checked


@pytest.fixture
def snapshot():
    b = json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf-8"))
    req = deepcopy(b["requirement_set"]["requirements"][0])
    req.update(
        requirement_id="reviewed_revision",
        revision=2,
        scope_entity_ids=[],
        target="주 출입구에서 놀이터까지 보행로",
        topic="보행로 폭",
        text="주 출입구에서 놀이터까지 보행로는 같은 구간 1.8m 이상으로 조정한다.",
    )
    req["values"][0].update(key="min_width", operator="gte", value=1.8)
    return {
        "request_text": "",
        "scope_entity_ids": ["route_main"],
        "entities": b["scene"]["entities"],
        "requirements": [*b["requirement_set"]["requirements"], req],
        "evidence": b["evidence"],
        "review_context_id": b["review_context"]["review_context_id"],
    }


def run(snap, text, scope=None):
    snap = dict(snap, request_text=text)
    if scope is not None:
        snap["scope_entity_ids"] = scope
    first, model = intent.interpret(snap, "local_rules")
    assert model is None
    for edit in first["edits"]:
        checked("ProposalEdit", edit)
        assert set(edit["requirement_ids"]) <= set(first["requirement_ids"])
        assert set(edit["evidence_ids"]) <= set(first["evidence_ids"])
    for item in first["issues"]:
        checked("ProposalIssue", item)
        assert set(item["requirement_ids"]) <= set(first["requirement_ids"])
    return first


@pytest.mark.parametrize(
    "request_text",
    [
        "선택한 보행로를 방금 승인한 1.8m 기준에 맞춰 줘",
        "선택한 보행로를 승인 기준에 맞춰 줘",
        "선택한 보행로 폭을 1800 mm로 변경해 줘",
        "잠긴 시설을 삭제하지 말고 보행로 폭을 1.8m로 변경해 줘",
        "주 출입구에서 놀이터까지 계획 보행로를 1.8 m 이상으로 검토하고 기존 수목 8개와 잠긴 시설은 유지해 주세요. 관로 깊이가 미상이면 확인 필요로 남겨 주세요.",
    ],
)
def test_approved_route_uses_anchored_reviewed_requirement(snapshot, request_text):
    result = run(snapshot, request_text)
    assert result["outcome"] == "change", result
    assert len(result["edits"]) == 1
    edit = result["edits"][0]
    assert (
        edit["entity_id"],
        edit["property_key"],
        edit["before"],
        edit["after"],
        edit["unit"],
    ) == ("route_main", "width_m", 1.5, 1.8, "m")
    assert {"reviewed_revision", "req_width"} <= set(edit["requirement_ids"])
    assert "ev_demo_brief" in edit["evidence_ids"]


def test_limit_direction_does_not_shrink_an_already_wide_route(snapshot):
    route = next(e for e in snapshot["entities"] if e["entity_id"] == "route_main")
    route["properties"][0]["value"] = 2.4
    for text in (
        "보행로 폭을 1.8m 이상으로 변경해 줘",
        "선택한 보행로를 방금 승인한 1.8m 기준에 맞춰 줘",
    ):
        assert run(snapshot, text)["outcome"] == "explanation"
    assert run(snapshot, "보행로 폭을 1.8m로 조정해 줘")["edits"][0]["after"] == 1.8


@pytest.mark.parametrize(
    ("request_text", "outcome"),
    [
        ("선택한 보행로의 현재 폭과 승인 조건을 설명해 줘", "explanation"),
        ("폭을 1.2m로 변경하지 말고 설명해 줘", "explanation"),
        ("선택한 보행로의 폭을 1.2m로 바꿔 줘", "blocked"),
        ("조금 넓혀 줘", "clarification"),
        ("선택한 보행로를 조금 넓게 해 줘", "clarification"),
        ("선택한 보행로 폭을 1800으로 바꿔 줘", "clarification"),
        ("선택한 보행로 폭을 1.8m에서 2m로 바꿔 줘", "clarification"),
        ("보행로 폭을 2~3m로 맞춰 줘", "clarification"),
        ("보행로 폭을 10cm만큼 넓혀 줘", "clarification"),
        ("보행로 폭을 2m 초과로 변경해 줘", "clarification"),
        ("보행로 폭을 방금 승인한 5m 기준에 맞춰 줘", "clarification"),
        ("보행로 폭을 2m로 변경하고 시설을 삭제해 줘", "blocked"),
        ("보행로 변경을 되돌려 줘", "blocked"),
    ],
)
def test_explanations_ambiguity_conflict_and_unsupported_actions_have_no_edits(
    snapshot, request_text, outcome
):
    result = run(snapshot, request_text)
    assert result["outcome"] == outcome, result
    assert not result["edits"]
    if outcome == "explanation":
        assert "1.5 m" in result["summary"] and "1.8 m" in result["summary"]
    if outcome == "clarification":
        assert result["questions"]


def test_scope_and_duplicate_unscoped_requirement_are_checked_against_global_scene(snapshot):
    original = next(e for e in snapshot["entities"] if e["entity_id"] == "route_main")
    twin = deepcopy(original)
    twin["entity_id"] = "route_twin"
    snapshot["entity_index"] = [
        {k: e[k] for k in ("entity_id", "kind", "label")} for e in (original, twin)
    ]
    snapshot["entities"] = [original]
    result = run(snapshot, "선택한 보행로 폭을 2m로 맞춰 줘")
    assert result["outcome"] == "clarification"
    assert "reviewed_revision" in result["requirement_ids"]
    snapshot["requirements"][-1]["scope_entity_ids"] = ["route_main"]
    assert run(snapshot, "선택한 보행로 폭을 2m로 맞춰 줘")["outcome"] == "change"
    assert run(snapshot, "시설 폭을 2m로 맞춰 줘")["outcome"] == "clarification"
    snapshot["entities"] = [original, twin]
    assert (
        run(snapshot, f"{original['label']} 폭을 2.2m로 맞춰 줘", [])["outcome"] == "clarification"
    )
    assert [
        e["entity_id"]
        for e in run(snapshot, f"{original['label']} 폭을 2.2m로 맞춰 줘", ["route_twin"])["edits"]
    ] == ["route_twin"]


def test_two_selected_trees_and_human_subset_revision_do_not_touch_rest_of_scene(snapshot):
    snap = dict(snapshot, scope_entity_ids=["tree_001", "tree_002"])
    for e in snap["entities"]:
        if e["entity_id"] in snap["scope_entity_ids"]:
            e["locked"] = False
    result = run(snap, "선택한 두 수목의 수관 반경을 각각 2.7m로 바꿔 줘")
    assert result["outcome"] == "change", result
    assert {(e["entity_id"], e["property_key"], e["after"]) for e in result["edits"]} == {
        ("tree_001", "canopy_radius_m", 2.7),
        ("tree_002", "canopy_radius_m", 2.7),
    }
    item = {"entity_id": "tree_002", "property_key": "canopy_radius_m", "value": 3.2}
    subset = intent.validate_revision(snap, [item])
    assert [(e["entity_id"], e["after"]) for e in subset["edits"]] == [("tree_002", 3.2)]
    assert intent.validate_revision(snap, [item, item])["outcome"] == "blocked"
    assert (
        intent.validate_revision(snap, [dict(item, entity_id="tree_003")])["outcome"] == "blocked"
    )
    assert intent.validate_revision(snap, [dict(item, value=float("inf"))])["outcome"] == "blocked"
    assert intent.validate_revision(snap, [dict(item, value=10**350)])["outcome"] == "blocked"


def test_answers_to_duplicate_target_question_reconfirm_a_single_value(snapshot):
    a = next(e for e in snapshot["entities"] if e["entity_id"] == "route_main")
    b = deepcopy(a)
    a["label"] = b["label"] = "동문 시범 보행로"
    b["entity_id"] = "another-east-path"
    snapshot["entities"] = [a, b]
    question = "동문 시범 보행로의 폭을 2.2m로 변경해 줘"
    assert run(snapshot, question, [])["outcome"] == "clarification"
    for answer in ("선택한 보행로의 폭을 2.2m로 바꿔 줘", "선택한 보행로의 폭을 220cm로 변경해 줘"):
        plan = run(snapshot, question + "\n" + answer, [b["entity_id"]])
        assert [(e["entity_id"], e["after"]) for e in plan["edits"]] == [(b["entity_id"], 2.2)], (
            plan
        )
    for answer in (
        "선택한 보행로의 폭을 2.4m로 변경해 줘",
        "선택한 시설의 폭을 2.2m로 변경해 줘",
        "선택한 보행로의 길이를 2.2m로 변경해 줘",
    ):
        assert (
            run(snapshot, question + "\n" + answer, [b["entity_id"]])["outcome"] == "clarification"
        )


def test_generic_target_on_approved_requirement_never_silently_disappears(snapshot):
    snapshot["requirements"][-1]["target"] = "보행로"
    assert run(snapshot, "보행로 폭을 1.7m로 바꿔 줘")["outcome"] == "blocked"
    original = next(e for e in snapshot["entities"] if e["entity_id"] == "route_main")
    snapshot["entity_index"] = [original, dict(original, entity_id="other", label="북문 경로")]
    assert run(snapshot, "보행로 폭을 1.7m로 바꿔 줘")["outcome"] == "clarification"


def test_unsupported_deletion_identifies_locked_object_and_retention_evidence(snapshot):
    for text in ["잠긴 시설을 삭제해 줘", "선택한 시설 잠금을 해제해 줘"]:
        result = run(snapshot, text, ["facility_001"])
        assert result["outcome"] == "blocked" and not result["edits"]
        assert any(
            i["entity_id"] == "facility_001" and "잠겨" in i["reason"] for i in result["issues"]
        )
        assert result["evidence_ids"]
    tree_rule = next(r for r in snapshot["requirements"] if r["requirement_id"] == "req_trees")
    for scope in ([], ["tree_001"]):
        tree_rule["scope_entity_ids"] = scope
        result = run(snapshot, "선택한 수목을 삭제해 줘", ["tree_001"])
        assert result["outcome"] == "blocked" and not result["edits"]
        assert any(
            i["entity_id"] == "tree_001"
            and "유지" in i["reason"]
            and "req_trees" in i["requirement_ids"]
            for i in result["issues"]
        )
        assert "ev_demo_brief" in result["evidence_ids"]


def test_unmatched_place_name_does_not_redirect_to_an_available_route(snapshot):
    assert run(snapshot, "남문 보행로의 폭을 2m로 바꿔 줘", [])["outcome"] == "clarification"
    assert run(snapshot, "남문 보행로의 폭을 2m로 바꿔 줘")["outcome"] == "clarification"


@pytest.mark.parametrize(
    "uncertain",
    [
        {"state": "assumed", "value": 1.8},
        {"state": "unknown", "value": None},
        {"state": "known", "value": 1800, "unit": None},
    ],
)
def test_uncertain_mandatory_value_requires_review_even_for_a_manual_revision(snapshot, uncertain):
    snapshot["requirements"][-1]["values"][0].update(uncertain)
    typed = {"entity_id": "route_main", "property_key": "width_m", "value": 2.4}
    assert intent.validate_revision(snapshot, [typed])["outcome"] == "clarification"
    assert run(snapshot, "선택한 보행로 폭을 2.4m로 바꿔 줘")["outcome"] == "clarification"


def test_locks_existing_unknowns_strict_limits_and_property_kind(snapshot):
    assert (
        run(snapshot, "선택한 시설 길이를 3미터로 바꿔 줘", ["facility_001"])["outcome"]
        == "blocked"
    )
    result = run(snapshot, "선택한 관로 깊이를 2m로 바꿔 줘", ["utility_001"])
    assert result["outcome"] == "blocked" and "검측" in result["issues"][0]["reason"]
    assert (
        intent.validate_revision(
            snapshot, [{"entity_id": "route_main", "property_key": "depth_m", "value": 2}]
        )["outcome"]
        == "blocked"
    )
    revised = snapshot["requirements"][-1]
    revised["values"][0].update(operator="gt", value=2)
    assert run(snapshot, "선택한 보행로 폭을 2m로 바꿔 줘")["outcome"] == "blocked"
    assert run(snapshot, "선택한 보행로를 승인 기준에 맞춰 줘")["outcome"] == "clarification"
    assert run(snapshot, "선택한 보행로 폭을 2.01m로 바꿔 줘")["outcome"] == "change"
    checked_edit = {"entity_id": "route_main", "property_key": "width_m", "value": 1.95}
    assert intent.validate_revision(snapshot, [checked_edit])["outcome"] == "blocked"


@pytest.mark.parametrize(
    ("override", "outcome"),
    [
        ({}, "change"),
        ({"value_quote": "20m"}, "clarification"),
        ({"property_key": "height_m"}, "clarification"),
        ({"entity_ids": ["building_001"]}, "clarification"),
        ({"action": "ask"}, "clarification"),
    ],
)
def test_http_model_is_advisory_and_cannot_supply_scope_values_or_commands(
    snapshot, monkeypatch, override, outcome
):
    snap = dict(
        snapshot, request_text="선택한 보행로 폭을 2m로 바꿔 줘", entity_index=["local-only"]
    )
    snap["entities"] = [e for e in snap["entities"] if e["entity_id"] == "route_main"]
    snap["entity_index"] = [
        {"entity_id": "internal-only", "label": "비공개 후보", "kind": "facility"},
        *snap["entities"],
    ]
    snap["evidence"][0]["quote"] = "전송할 필요 없는 원문"
    reading = {
        "action": "set_dimension",
        "entity_ids": ["route_main"],
        "property_key": "width_m",
        "value_quote": "2m",
    } | override
    called = []
    original = httpx.Client

    def server(req):
        body = json.loads(req.content)
        called.append(str(req.url))
        assert body["text"]["format"]["strict"] and body["store"] is False
        assert "tools" not in body
        assert "비공개 후보" not in body["input"] and "전송할 필요 없는 원문" not in body["input"]
        assert not {"evidence", "entity_index", "geometry"} & set(json.loads(body["input"]))
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "reported-snapshot",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": json.dumps(reading)}],
                    }
                ],
            },
        )

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(server), **kw)
    )
    monkeypatch.setenv("OPENAI_API_KEY", str(uuid4()))
    plan, actual = intent.interpret(snap, "live", "configured-model")
    assert called == ["https://api.openai.com/v1/responses"] and actual == "reported-snapshot"
    assert plan["outcome"] == outcome
    if outcome != "change":
        assert plan["edits"] == []


def test_live_requires_real_configuration_and_never_falls_back(snapshot, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(intent.ProviderError, match="AI_NOT_CONFIGURED"):
        intent.interpret(snapshot, "live", "m")
    assert run(snapshot, "선택한 보행로 폭을 2m로 조정해 줘")["outcome"] == "change"
