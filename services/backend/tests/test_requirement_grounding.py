"""Synthetic evidence and review gates, independent of provider output quality."""

import pytest

from services.backend.app import requirements_provider as provider
from services.backend.app.adapters.tabular import parse
from services.backend.tests.test_requirements_provider import width


@pytest.mark.parametrize(
    "text",
    [
        "동측 외벽 높이 30m",
        "208동 외벽 높이 30m",
    ],
)
def test_building_number_is_not_a_second_dimension(text):
    row = width(text, 30, "m", topic="높이", key="height_m")
    assert provider.grounded_measurement(row, text) == (30, "m")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("보행로 폭 최소 1.7m", (1.7, "m")),
        ("요구 12 보행로 폭 최소 1.7m", (1.7, "m")),
        ("요구 81 출입로 폭 170cm 이상 (1.7m)", (1.7, "m")),
        ("보행로 폭 최소 1.7m가 아님", None),
        ("보행로 폭 1.7m 이상으로 하지 않는다", None),
        ("보행로 폭 1.7m 이상 2m 이하", None),
        ("보행로 폭 1.7m 이상 또는 170mm", None),
        ("보행로 폭 1.7m 이상 또는 2", None),
        ("보행로 폭 1.7 이상", None),
    ],
)
def test_identifiers_do_not_mask_competing_numbers(text, expected):
    assert provider.grounded_measurement(width(text, 1.7, "m"), text) == expected


def test_single_column_record_retains_unmodified_row():
    text = "보행로 폭 최소 160cm"
    row, cell = parse(("note\n" + text + "\n").encode())["items"]
    assert row["locator"] == "R2" and row["quote"] == cell["quote"] == text
    with pytest.raises(ValueError):
        parse(b"name\nvalue,extra\n")


def audited(rows, entries, entities, focus=""):
    from services.backend.app.requirement_grounding import classify

    candidates, warnings = provider.make_candidates("independent", entries, rows)
    provider.ground_targets(candidates, entities)
    classify(candidates, entries, entities, focus, warnings)
    return candidates


def test_reordered_targets_exact_identity_and_conflicting_id():
    from services.backend.app.requirement_grounding import resolve

    objects = [
        {"label": "725동", "entity_id": "HOUSE-Z"},
        {"label": "725동", "entity_id": "HOUSE-S"},
        {"label": "310동", "entity_id": "NORTH"},
    ]
    for order in (objects, objects[::-1]):
        assert resolve("725동 HOUSE-S 높이 47m", order) == ("HOUSE-S", "")
        assert resolve("725동 높이 47m", order)[1] == "ambiguous_target"
        assert resolve("310동 HOUSE-S 높이 47m", order)[1] == "wrong_target"
        assert resolve("725동 HOUSE-Q 높이 47m", order)[1] == "unknown_target"


@pytest.mark.parametrize(
    "text,key",
    [
        ("도서관 기준층 층고 추정 3.4m", "floor_height_m"),
        ("도서관 기준층 층고 미확인", "floor_height_m"),
        ("도서관 기준층 층고 3.4m", "height_m"),
        ("도서관 10층 총높이 34m", "floor_height_m"),
    ],
)
def test_floor_and_total_height_are_never_interchangeable(text, key):
    assert (
        provider.grounded_measurement(
            width(text, 3.4, "m", topic="층고", key=key), text
        )
        is None
    )


def test_partial_quote_hides_competing_measurement():
    from services.backend.tests.test_requirements_provider import evidence

    quote = "통학로 폭 최소 1.6m"
    original = quote + " 또는 1.9m"
    (c,) = audited(
        [width(quote, 1.6, "m", target="통학로")],
        [evidence(original)],
        [{"entity_id": "path", "label": "통학로"}],
    )
    assert c["grounding"]["state"] == "held"


@pytest.mark.parametrize("unit", ["㎡", "m²", "m2", "㎥"])
def test_non_length_unit_is_diagnosed_not_missing(unit):
    from services.backend.tests.test_requirements_provider import evidence

    text = f"산책로 폭 최소 3{unit}"
    (candidate,) = audited(
        [width(text, 3, "m", target="산책로")],
        [evidence(text)],
        [{"entity_id": "walk", "label": "산책로"}],
    )
    assert candidate["grounding"]["reason"] == "non_length"


@pytest.mark.parametrize("reverse", [False, True])
def test_source_precedence_ignores_row_order_and_unit_equivalence(reverse):
    from services.backend.tests.test_requirements_provider import evidence

    entities = [{"entity_id": "walk", "label": "북측 통로"}]
    labels = ["구판 북측 통로 폭 최소 170cm", "현행 북측 통로 폭 최소 1.7m"]
    entries = [
        evidence(q, f"line{i}", source_version_id=f"source{i}")
        for i, q in enumerate(labels)
    ]
    rows = [
        width(q, 1.7, "m", target="북측 통로", evidence_id=e["evidence_id"])
        for q, e in zip(labels, entries, strict=True)
    ]
    if reverse:
        rows.reverse()
        entries.reverse()
    cs = audited(rows, entries, entities, "현행 폭 확인")
    assert [c["evidence_ids"] for c in cs if c["grounding"]["state"] == "ready"] == [
        ["line1"]
    ]
    assert all(c["requirement"]["values"][0]["value"] == 1.7 for c in cs)
    retired = next(r for r in rows if "구판" in r["quote"])
    assert (
        audited([retired], entries, entities, "현행 폭 확인")[0]["grounding"]["reason"]
        == "wrong_revision"
    )


def test_same_height_different_source_roles():
    from services.backend.tests.test_requirements_provider import evidence

    entities = [{"entity_id": "TREE-K", "label": "산벚나무"}]
    approved = evidence("승인 도서 TREE-K 수고 210cm", "design")
    purchase = evidence(
        "TREE-K,2.1",
        "order",
        locator_type="csv_row",
        headers=["entity_id", "ordered_height_m"],
        source_version_id="purchase",
    )
    row = width(
        purchase["quote"],
        2.1,
        "m",
        key="ordered_height_m",
        topic="ordered_height_m",
        target="TREE-K",
        evidence_id="order",
    )

    def check(focus):
        return audited([row], [purchase, approved], entities, focus)[0]

    assert check("승인된 설계 수고")["grounding"]["reason"] == "wrong_role"
    candidate = check("발주 수고 조회")
    assert candidate["grounding"]["state"] == "ready"
    assert candidate["requirement"]["strength"] == "advisory"


def test_wrong_target_note_is_not_a_correction_and_relink_does_not_rewrite_history(
    client, monkeypatch
):
    from services.backend.app import worker
    from services.backend.app.store import connect
    from services.backend.tests.test_extraction_jobs import queue, request_for
    from services.backend.tests.test_import_flow import result, start, upload
    from services.backend.tests.test_projects import write
    from services.backend.tests.test_requirement_review import review, review_body
    from services.backend.tests.test_scene_flow import P

    with connect() as db:
        db.execute("UPDATE memberships SET role='owner' WHERE user_id='local-editor'")
    assert (
        write(client, "PATCH", P, {"data_policy": "external_ai_allowed"}).status_code
        == 200
    )
    text = "요구 37 route_main 폭 최소 2.4m"
    data = upload(
        client, P, "note.csv", "text/csv", "csv", ("note\n" + text + "\n").encode()
    )
    result(client, P, start(client, P, data["source_version_id"]))

    def response(model, prompt, request, *args, **kwargs):
        entry = next(e for e in request["evidence"] if e["locator"] == "R2")
        return {
            "rows": [
                width(
                    text, 2.4, "m", target="요구 37", evidence_id=entry["evidence_id"]
                )
            ]
        }, "offline-test"

    monkeypatch.setattr(provider, "request_structured", response)
    jid = queue(client, P, request_for(client, P, [data], "live")).json()["job_id"]
    assert worker.run_one()
    cid = client.get(P + "/requirement-extractions/" + jid).json()[
        "requirement_candidate_ids"
    ][0]
    before = client.get(P + "/requirement-candidates/" + cid).json()
    assert before["grounding"]["state"] == "held"
    req = review_body(client, P, before)
    assert review(client, P, before, req).status_code == 422
    req["action"] = "defer"
    assert review(client, P, before, req).status_code == 200
    assert (
        client.get(P + "/requirement-candidates/" + cid).json()["requirement"]
        == before["requirement"]
    )


def test_replaced_requirement_invalidates_prior_proposal_without_receipt(client):
    from services.backend.app.store import connect
    from services.backend.tests.test_proposal_jobs import (
        enqueue,
        preview_request,
        publish_revised_width,
        result,
    )
    from services.backend.tests.test_scene_flow import BRANCH, post

    branch = client.get(BRANCH)
    proposal = result(client, enqueue(client, "선택한 보행로 폭을 1.65m로 변경해 줘"))
    path, body, _ = preview_request(client, proposal["candidate_change_set_ids"][0])
    publish_revised_width(client)
    assert post(
        client, path, body, **{"If-Match": branch.headers["etag"]}
    ).status_code in (409, 412)
    assert (
        client.get(BRANCH).json()["head_revision_id"]
        == branch.json()["head_revision_id"]
    )
    with connect() as db:
        assert not db.execute(
            "SELECT 1 FROM command_receipts WHERE response ? 'receipt_id'"
        ).fetchone()
