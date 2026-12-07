"""Synthetic Anthropic HTTP responses. The service, DB, API, validation and job fences are real."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Event
from uuid import uuid4

import httpx
import pytest

from services.backend.app import ai_accounting as ledger
from services.backend.app import claude_messages, worker
from services.backend.app.store import ROOT, connect
from services.backend.tests.test_extraction_jobs import brief, queue, request_for
from services.backend.tests.test_import_flow import new_project, result, start, upload
from services.backend.tests.test_projects import write
from services.backend.tests.test_proposal_jobs import (
    allow_live,
    enqueue,
    preview_request,
    scene_now,
    width,
)
from services.backend.tests.test_scene_flow import BRANCH, P, post

MODEL = "synthetic-http-model"


@pytest.fixture
def configured(monkeypatch):
    today = datetime.now(timezone.utc).date()
    settings = dict(
        AI_PROVIDER="anthropic",
        ANTHROPIC_MODEL=MODEL,
        ANTHROPIC_API_KEY=str(uuid4()),
        ANTHROPIC_SPEND_APPROVED="true",
        ANTHROPIC_PRICE_DATE=str(today),
        ANTHROPIC_APPROVAL_UNTIL=str(today + timedelta(days=1)),
        ANTHROPIC_VERIFIED_CREDIT_USD="4",
        ANTHROPIC_TEAM_LIMIT_USD="2",
        ANTHROPIC_KEEP_USD="1",
        ANTHROPIC_INPUT_USD_PER_MTOK="3",
        ANTHROPIC_OUTPUT_USD_PER_MTOK="5",
    )
    for k, v in settings.items():
        monkeypatch.setenv(k, v)
    return settings


def reply(result, **patch):
    return httpx.Response(
        200,
        json=dict(
            {
                "model": MODEL,
                "content": [
                    {"type": "text", "text": json.dumps(result, ensure_ascii=False)}
                ],
                "usage": {
                    "input_tokens": 150,
                    "output_tokens": 40,
                    "cache_read_input_tokens": 0,
                },
                "stop_reason": "end_turn",
            },
            **patch,
        ),
        headers={"request-id": "synthetic-request"},
    )


@pytest.mark.parametrize(
    ("until", "expected"),
    [
        ("2026-12-08T00:00:01+09:00", None),
        ("2026-12-08T00:00:00+09:00", "AI_APPROVAL_EXPIRED"),
        ("2026-12-07T14:59:59Z", "AI_APPROVAL_EXPIRED"),
        ("2026-12-08T00:00:01", "AI_BUDGET_NOT_CONFIGURED"),
        ("2026-12-07", None),
        ("2026-12-06", "AI_APPROVAL_EXPIRED"),
    ],
)
def test_provider_approval_across_korean_midnight(
    configured, monkeypatch, until, expected
):
    class FixedTime(datetime):
        @classmethod
        def now(cls, tz):
            return datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(ledger, "datetime", FixedTime)
    monkeypatch.setenv("ANTHROPIC_PRICE_DATE", "2026-12-07")
    monkeypatch.setenv("ANTHROPIC_APPROVAL_UNTIL", until)
    if expected:
        with pytest.raises(ledger.ProviderError, match=expected):
            ledger.policy(MODEL)
    else:
        assert ledger.policy(MODEL)[0] == Decimal("1")


def transport(monkeypatch, action, *, allowed=True, model=MODEL, max_input=100000):
    calls = []
    client = httpx.Client

    def handle(request):
        assert request.url.host == "api.anthropic.com"
        assert "x-api-key" in request.headers and "authorization" not in request.headers
        if request.method == "GET":
            assert request.url.path == "/v1/models/" + model
            return httpx.Response(
                200,
                json={
                    "id": model,
                    "max_input_tokens": max_input,
                    "max_tokens": 32768,
                    "capabilities": {"structured_outputs": {"supported": allowed}},
                },
            )
        assert request.url.path == "/v1/messages"
        doc = json.loads(request.content)
        assert (
            "tools" not in doc
            and doc["output_config"]["format"]["type"] == "json_schema"
        )
        calls.append(doc)
        return action(doc)

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: client(transport=httpx.MockTransport(handle), **kw),
    )
    return calls


def usage(client, project, jid):
    r = client.get(project + "/jobs/" + jid + "/ai-usage")
    assert r.status_code == 200, r.text
    return r.json()


def intent():
    return {
        "action": "set_dimension",
        "entity_ids": ["route_main"],
        "property_key": "width_m",
        "value_quote": "2m",
    }


@pytest.mark.parametrize(
    "reasoning_blocks",
    [
        [],
        [
            {"type": "thinking", "thinking": "", "signature": "mock-signature"},
            {"type": "redacted_thinking", "data": "mock-opaque-data"},
        ],
    ],
)
def test_http_proposal_preview_then_apply(
    client, configured, monkeypatch, reasoning_blocks
):
    allow_live()
    content = [*reasoning_blocks, {"type": "text", "text": json.dumps(intent())}]
    calls = transport(monkeypatch, lambda _: reply(intent(), content=content))
    before = scene_now(client)
    jid = enqueue(client, "선택한 보행로의 폭을 2m로 변경해 줘", mode="live")
    assert worker.run_one() and scene_now(client) == before
    response = client.get(P + "/proposals/" + jid)
    assert response.status_code == 200, usage(client, P, jid)["error_code"]
    proposal = response.json()
    assert proposal["fingerprint"]["engine"] == "anthropic_messages"
    assert proposal["edits"][0]["after"] == 2 and len(calls) == 1
    path, body, _ = preview_request(client, proposal["candidate_change_set_ids"][0])
    assert scene_now(client) == before
    assert (
        post(
            client, path, body, **{"If-Match": client.get(BRANCH).headers["etag"]}
        ).status_code
        == 200
    )
    assert width(scene_now(client)) == 2
    audit = usage(client, P, jid)
    assert (
        audit["pricing"]["as_of"] == configured["ANTHROPIC_PRICE_DATE"]
        and audit["actual_model"] == MODEL
    )
    assert (
        Decimal(audit["cost_usd"]) == Decimal(".00065")
        and audit["usage"]["output_tokens"] == 40
    )
    ledger.settle(("project_demo", jid), "unresolved", code="late")
    assert usage(client, P, jid) == audit


@pytest.mark.parametrize(
    "invalid_number", [False, True], ids=["structured", "non_json_number"]
)
def test_korean_new_source_http_extraction(
    client, configured, monkeypatch, invalid_number
):
    model = "claude-sonnet-5-5"
    for k, v in {
        "MODEL": model,
        "VERIFIED_CREDIT_USD": "35",
        "TEAM_LIMIT_USD": "35",
        "KEEP_USD": "10",
        "INPUT_USD_PER_MTOK": "2",
        "OUTPUT_USD_PER_MTOK": "10",
    }.items():
        monkeypatch.setenv("ANTHROPIC_" + k, v)
    observed_usage = {
        "input_tokens": 4591,
        "output_tokens": 1987,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "cache_creation": {
            "ephemeral_1h_input_tokens": 0,
            "ephemeral_5m_input_tokens": 0,
        },
        "output_tokens_details": {"thinking_tokens": 949},
    }
    project = new_project(client)
    write(client, "PATCH", project, {"data_policy": "external_ai_allowed"})
    raw = (ROOT / "fixtures/p2-claude/day2-brief.csv").read_bytes()
    source = upload(client, project, "day2-brief.csv", "text/csv", "csv", raw)
    result(client, project, start(client, project, source["source_version_id"]))
    before = client.get(project + "/branches/branch_main").json()

    def rows(doc):
        evidence = json.loads(doc["messages"][0]["content"])["evidence"]
        assert "T-A 느티나무" not in doc["system"]
        rows = []
        for loc, target, topic, key, value, unit in [
            ("R2C2", "T-A", "근원직경", "root_collar_diameter_m", 8, "cm"),
            ("R3C2", "S-A", "높이", "height_m", 1.2, "m"),
            ("R4C2", "S-A", "발주 높이", "ordered_height_m", 1.8, "m"),
            ("R6C2", None, "흉고직경", "dbh_m", None, None),
        ]:
            entry = next(e for e in evidence if e["locator"] == loc)
            rows.append(
                dict(
                    evidence_id=entry["evidence_id"],
                    quote=entry["quote"],
                    target=target,
                    topic=topic,
                    key=key,
                    value=value,
                    unit=unit,
                    strength="advisory",
                    questions=[]
                    if value is not None
                    else ["수목과 지주 사이의 관계를 확인할 수 있나요?"],
                )
            )
        rows.append(dict(rows[0], quote="존재하지 않는 문장"))
        rows.append(dict(rows[0], key="dbh_m"))
        rows.append(dict(rows[0], key="height_m"))
        rows.append(dict(rows[2], key="height_m", strength="hard"))
        rows.append(dict(rows[1], key="ordered_height_m"))
        if invalid_number:
            rows[0]["value"] = float("nan")
        # The transport envelope contains a string; validate its inner JSON separately.
        return reply(
            {"rows": rows},
            model=model,
            usage=observed_usage,
            content=[
                {
                    "type": "thinking",
                    "thinking": "mock-private-summary",
                    "signature": "mock-private-signature",
                },
                {"type": "text", "text": json.dumps({"rows": rows})},
            ],
        )

    calls = transport(monkeypatch, rows, model=model, max_input=1_000_000)
    body = request_for(client, project, [source], "live")
    key = str(uuid4())
    first = queue(client, project, body, key=key).json()
    assert queue(client, project, body, key=key).json() == first
    assert worker.run_one() and len(calls) == 1
    audit = usage(client, project, first["job_id"])
    assert audit["state"] == "estimated"
    assert Decimal(audit["reserved_usd"]) == Decimal("2.12")
    assert Decimal(audit["cost_usd"]) == Decimal("0.029052")
    assert (
        audit["actual_model"] == model
        and audit["usage"]["output_tokens_details.thinking_tokens"] == 949
    )
    if invalid_number:
        assert (audit["status"], audit["error_code"]) == ("failed", "AI_INVALID_OUTPUT")
        assert (
            client.get(
                project + "/requirement-extractions/" + first["job_id"]
            ).status_code
            == 409
        )
        return
    assert audit["error_code"] is None
    record = client.get(project + "/requirement-extractions/" + first["job_id"]).json()
    candidates = [
        client.get(project + "/requirement-candidates/" + i).json()
        for i in record["requirement_candidate_ids"]
    ]
    v = [c["requirement"]["values"][0]["value"] for c in candidates]
    assert v == [0.08, 1.2, 1.8, None, None, None, None, None]
    assert candidates[-2]["requirement"]["strength"] == "advisory"
    assert candidates[0][
        "clarification_questions"
    ]  # This new empty project has no T-A.
    assert any(x.startswith("UNVERIFIED_CITATION") for x in record["warnings"])
    assert client.get(project + "/branches/branch_main").json() == before
    assert "mock-private" not in json.dumps([record, candidates, audit])


@pytest.mark.parametrize(
    "thinking, allowed",
    [
        (0, True),
        (949, True),
        (1987, True),
        (1988, False),
        (-1, False),
        (0.5, False),
        (False, False),
        ("949", False),
        (None, False),
    ],
)
def test_thinking_is_a_subset_of_billed_output(thinking, allowed):
    assert (
        claude_messages.standard_usage(
            {
                "input_tokens": 4591,
                "output_tokens": 1987,
                "output_tokens_details": {"thinking_tokens": thinking},
            }
        )
        is allowed
    )


@pytest.mark.parametrize(
    "unpriced",
    [
        {"output_tokens_details": {"thinking_tokens": 949, "other_tokens": 1}},
        {"output_tokens_details": []},
        {"cache_read_input_tokens": 1},
        {"cache_creation": {"ephemeral_1h_input_tokens": 1}},
        {"server_tool_use": {"web_search_requests": 1}},
        {"service_tier": "priority"},
        {"speed": "fast"},
        {"inference_geo": "us"},
        {"future_charge": 1},
        {"output_tokens": -1},
        {"input_tokens": 1.5},
    ],
)
def test_thinking_does_not_authorize_other_usage(unpriced):
    assert not claude_messages.standard_usage(
        {
            "input_tokens": 4591,
            "output_tokens": 1987,
            "output_tokens_details": {"thinking_tokens": 949},
            **unpriced,
        }
    )


def test_tree_diameter_http_proposal_keeps_other_tree_and_support(
    client, configured, monkeypatch
):
    from services.backend.tests.test_scene_editing import command, commit, draft

    allow_live()
    key = "root_collar_diameter_m"
    prop = {"key": key, "unit": "m", "value": 0.2, "state": "known", "evidence_ids": []}
    setup = commit(
        client, draft(client, [command("set_property", "tree_001", property=prop)])
    )
    assert worker.run_one()
    verification = client.get(P + "/jobs/" + setup["job_ids"][0]).json()
    assert verification["status"] == "succeeded"
    before = scene_now(client)
    reading = {
        "action": "set_dimension",
        "entity_ids": ["tree_001"],
        "property_key": key,
        "value_quote": "8cm",
    }
    transport(monkeypatch, lambda _: reply(reading))
    jid = enqueue(
        client,
        "선택한 수목의 근원직경을 8cm로 변경해 줘",
        ids=["tree_001"],
        mode="live",
    )
    assert worker.run_one()
    proposal = client.get(P + "/proposals/" + jid).json()
    (edit,) = proposal["edits"]
    assert (edit["entity_id"], edit["property_key"], edit["before"], edit["after"]) == (
        "tree_001",
        key,
        0.2,
        0.08,
    )
    path, body, _ = preview_request(client, proposal["candidate_change_set_ids"][0])
    assert scene_now(client) == before
    assert (
        post(
            client, path, body, **{"If-Match": client.get(BRANCH).headers["etag"]}
        ).status_code
        == 200
    )
    after = scene_now(client)
    for original, saved in zip(before, after, strict=True):
        if original["entity_id"] != "tree_001":
            assert saved == original
            continue
        assert next(p for p in saved["properties"] if p["key"] == key)["value"] == 0.08
        assert (
            saved["geometry"] == original["geometry"]
            and saved["vertical"] == original["vertical"]
        )
        assert [p for p in saved["properties"] if p["key"] != key] == [
            p for p in original["properties"] if p["key"] != key
        ]


@pytest.mark.parametrize(
    ("variant", "code", "state"),
    [
        ("missing", "AI_NOT_CONFIGURED", "no_record"),
        ("model", "AI_MODEL_NOT_ALLOWED", "no_record"),
        ("budget", "AI_BUDGET_EXHAUSTED", "no_record"),
        ("denied", "AI_SPEND_NOT_APPROVED", "no_record"),
        ("auth", "AI_AUTH_FAILED", "released"),
        ("429", "AI_RATE_LIMITED", "released"),
        ("timeout", "AI_TIMEOUT", "unresolved"),
        ("network", "AI_CONNECTION_FAILED", "unresolved"),
        ("json", "AI_INVALID_OUTPUT", "unresolved"),
        ("schema", "AI_INVALID_OUTPUT", "estimated"),
        ("text_json", "AI_INVALID_OUTPUT", "estimated"),
        ("reasoning_only", "AI_INVALID_OUTPUT", "estimated"),
        ("multiple_answers", "AI_INVALID_OUTPUT", "estimated"),
        ("unexpected_block", "AI_INVALID_OUTPUT", "estimated"),
        ("bad_reasoning_block", "AI_INVALID_OUTPUT", "estimated"),
        ("refusal", "AI_REFUSED", "estimated"),
        ("truncated", "AI_INCOMPLETE", "estimated"),
        ("usage", "AI_ACCOUNTING_PENDING", "unresolved"),
        ("malformed_counter", "AI_ACCOUNTING_PENDING", "unresolved"),
        ("unpriced_detail", "AI_ACCOUNTING_PENDING", "unresolved"),
        ("unpriced_tier", "AI_ACCOUNTING_PENDING", "unresolved"),
    ],
)
def test_claude_failure_is_explicit(
    client, configured, monkeypatch, variant, code, state
):
    allow_live()

    def simulate(_):
        if variant == "auth":
            return httpx.Response(401)
        if variant == "429":
            return httpx.Response(429)
        if variant == "timeout":
            raise httpx.ReadTimeout("synthetic HTTP wait")
        if variant == "network":
            raise httpx.ConnectError("synthetic unavailable")
        if variant == "json":
            return httpx.Response(200, text="incomplete")
        if variant == "schema":
            return reply({"rows": []})
        answer = {"type": "text", "text": json.dumps(intent())}
        reasoning = {
            "type": "thinking",
            "thinking": json.dumps(intent()),
            "signature": "mock",
        }
        content = {
            "text_json": [reasoning, {"type": "text", "text": "invalid json"}],
            "reasoning_only": [reasoning],
            "multiple_answers": [reasoning, answer, answer],
            "unexpected_block": [answer, {"type": "tool_use"}],
            "bad_reasoning_block": [{"type": "redacted_thinking", "data": 1}, answer],
        }
        if variant in content:
            return reply(intent(), content=content[variant])
        if variant == "usage":
            return reply(intent(), usage={})
        extras = {
            "malformed_counter": {"cache_read_input_tokens": "invalid"},
            "unpriced_detail": {
                "output_tokens_details": {"thinking_tokens": 20, "new_charge": 1}
            },
            "unpriced_tier": {"speed": "fast"},
        }
        if variant in extras:
            return reply(
                intent(),
                usage={"input_tokens": 150, "output_tokens": 40, **extras[variant]},
            )
        return reply(
            intent(), stop_reason="refusal" if variant == "refusal" else "max_tokens"
        )

    calls = transport(monkeypatch, simulate, allowed=variant != "model")
    if variant == "missing":
        monkeypatch.delenv("ANTHROPIC_API_KEY")
    if variant == "budget":
        monkeypatch.setenv("ANTHROPIC_VERIFIED_CREDIT_USD", "0.5")
    if variant == "denied":
        monkeypatch.setenv("ANTHROPIC_SPEND_APPROVED", "false")
    jid = enqueue(client, "선택한 보행로 폭을 2m로 변경해 줘", mode="live")
    assert worker.run_one()
    measured = usage(client, P, jid)
    assert (measured["error_code"], measured["state"], measured["status"]) == (
        code,
        state,
        "failed",
    )
    assert len(calls) == int(state != "no_record")
    assert client.get(P + "/proposals/" + jid).status_code != 200
    if state == "unresolved":
        duplicate = enqueue(client, "선택한 보행로 폭을 2m로 변경해 줘", mode="live")
        assert (
            worker.run_one()
            and usage(client, P, duplicate)["error_code"] == "AI_ACCOUNTING_PENDING"
        )
        assert len(calls) == 1
        for _ in range(2):
            ledger.reconcile(
                "project_demo", jid, Decimal(".001"), "mock billing evidence"
            )
        assert usage(client, P, jid)["cost_usd"] == "0.001"


@pytest.mark.parametrize("interrupt", ["budget", "cancel", "role", "lease", "policy"])
def test_pending_call_global_budget_and_fencing(
    client, configured, monkeypatch, interrupt
):
    allow_live()
    monkeypatch.setenv(
        "ANTHROPIC_TEAM_LIMIT_USD", "1.5"
    )  # available .5, per-call reserve .308
    if interrupt == "budget":
        other_project = new_project(client)
        write(client, "PATCH", other_project, {"data_policy": "external_ai_allowed"})
        inputs = request_for(
            client, other_project, [brief(client, other_project)], "live"
        )
    entered, release = Event(), Event()

    def slow(_):
        entered.set()
        assert release.wait(15)
        return reply(intent())

    calls = transport(monkeypatch, slow)
    first = enqueue(client, "선택한 보행로 폭을 2m로 변경해 줘", mode="live")
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(worker.run_one)
        try:
            assert entered.wait(7)
            if interrupt == "budget":
                other = queue(client, other_project, inputs).json()["job_id"]
                assert (
                    worker.run_one()
                    and usage(client, other_project, other)["error_code"]
                    == "AI_BUDGET_EXHAUSTED"
                )
            else:
                with connect() as db:
                    if interrupt == "cancel":
                        cancelled = write(
                            client,
                            "POST",
                            P + "/jobs/" + first + "/cancel",
                            {"reason": "합성 중단"},
                        )
                        assert (
                            cancelled.status_code == 200
                            and cancelled.json()["status"] == "cancelled"
                        )
                    if interrupt == "lease":
                        db.execute(
                            "UPDATE jobs SET lease_until=clock_timestamp() WHERE job_id=%s",
                            (first,),
                        )
                    if interrupt == "role":
                        db.execute(
                            "UPDATE memberships SET role='viewer' WHERE user_id='local-editor'"
                        )
                    if interrupt == "policy":
                        db.execute(
                            """UPDATE projects SET document=jsonb_set(document,'{data_policy}','"external_ai_disabled"')"""
                        )
        finally:
            release.set()
        assert pending.result()
    assert len(calls) == 1
    audit = usage(client, P, first)
    assert audit["state"] == "estimated" and audit["actual_model"] == MODEL
    with connect() as db:
        saved = db.execute(
            "SELECT count(*) n FROM scene_proposals WHERE id=%s", (first,)
        ).fetchone()["n"]
        assert saved == int(interrupt == "budget")


def test_p1_pack_scope_and_original_order_row(client, configured, monkeypatch):
    from services.backend.app import proposal_intent, requirements_provider
    from services.backend.app.requirements_extractions import snapshot_entries
    from services.backend.app.store import read_one

    data = write(
        client,
        "POST",
        "/api/v1/data-packs/landscape-support-v1/imports",
        {"name": "P2 독립 합성 검수"},
    ).json()
    p = data["project_id"]
    project = "/api/v1/projects/" + p
    before = client.get(project + "/branches/branch_main").json()
    selected = next(f for f in data["files"] if f["name"] == "purchase-order.csv")
    with connect() as db:
        original = read_one(
            db, "source_versions", "id", p, selected["source_version_id"]
        )["document"]
        item = next(
            e for e in snapshot_entries(db, p, [original]) if e["locator"] == "R2"
        )
    pair = {
        "target": "S-A",
        "topic": "ordered_height_m",
        "key": "ordered_height_m",
        "quote": item["quote"],
        "evidence_id": item["evidence_id"],
        "strength": "hard",
        "value": 1.8,
        "unit": "m",
        "questions": [],
    }
    candidates, warnings = requirements_provider.make_candidates(
        "read-order", [item], [pair]
    )
    assert not warnings
    req = candidates[0]["requirement"]
    assert req["values"][0]["value"] == 1.8 and req["strength"] == "advisory"
    # The installed pack forbids sending its files. The local input paths remain usable.
    body = {
        "scope_entity_ids": ["T-A"],
        "review_context_id": before["active_review_context_id"],
        "request_text": "선택한 수목의 근원직경을 개정 요구서의 8cm로 변경해 줘.",
        "evidence_ids": [],
    }
    denied = write(client, "POST", project + "/proposals", dict(body, mode="live"))
    assert denied.status_code == 403
    jid = write(client, "POST", project + "/proposals", body).json()["job_id"]
    assert worker.run_one()
    local = client.get(project + "/proposals/" + jid).json()
    assert local["outcome"] == "explanation" and not local["edits"]  # Already 8 cm.
    with connect() as db:
        snapshot = read_one(db, "proposal_runs", "id", p, jid)["snapshot"]
    entity = snapshot["entities"][0]
    collar = next(
        v for v in entity["properties"] if v["key"] == "root_collar_diameter_m"
    )
    collar["value"] = 0.20
    reading = {
        "action": "set_dimension",
        "entity_ids": ["T-A"],
        "property_key": collar["key"],
        "value_quote": "8cm",
    }
    draft = proposal_intent.interpret_grounded(snapshot, reading)
    assert [
        (e["entity_id"], e["property_key"], e["before"], e["after"])
        for e in draft["edits"]
    ] == [("T-A", collar["key"], 0.2, 0.08)]
    assert next(v for v in entity["properties"] if v["key"] == "dbh_m")["value"] is None
    assert (
        proposal_intent.interpret_grounded(snapshot, dict(reading, entity_ids=["T-B"]))[
            "outcome"
        ]
        == "clarification"
    )
    assert client.get(project + "/branches/branch_main").json() == before
    assert (
        client.get(
            project + "/impact-bases/" + data["impact_basis_version_id"]
        ).status_code
        == 200
    )


def test_settlement_storage_failure_keeps_dispatch_fence(
    client, configured, monkeypatch
):
    allow_live()
    calls = transport(monkeypatch, lambda _: reply(intent()))
    jid = enqueue(client, "선택한 보행로 폭을 2m로 변경해 줘", mode="live")
    with monkeypatch.context() as failed:

        def unavailable(*args, **kwargs):
            raise RuntimeError("test database unavailable")

        failed.setattr(ledger, "settle", unavailable)
        assert worker.run_one()
    audit = usage(client, P, jid)
    assert (
        audit["state"] == "reserved"
        and audit["cost_usd"] is None
        and audit["status"] == "failed"
    )
    dup = enqueue(client, "선택한 보행로 폭을 2m로 변경해 줘", mode="live")
    assert (
        worker.run_one()
        and usage(client, P, dup)["error_code"] == "AI_ACCOUNTING_PENDING"
    )
    assert len(calls) == 1
    ledger.reconcile("project_demo", jid, Decimal(".00065"), "confirmed mock statement")


def test_changed_provider_configuration_blocks_dispatch(
    client, configured, monkeypatch
):
    from services.backend.tests.test_proposal_jobs import request

    allow_live()
    calls = transport(monkeypatch, lambda _: reply(intent()))
    jid = enqueue(client, "선택한 보행로 폭을 2m로 변경해 줘", mode="live")
    monkeypatch.setenv("ANTHROPIC_MODEL", "different-after-enqueue")
    assert worker.run_one()
    assert usage(client, P, jid)["error_code"] == "AI_PROVIDER_CHANGED"
    monkeypatch.setenv("AI_PROVIDER", "unsupported")
    assert client.get(P + "/ai-provider").status_code == 503
    response = post(
        client, P + "/proposals", request(client, "폭 2m로 변경", mode="live")
    )
    assert response.status_code == 503
    assert not calls
