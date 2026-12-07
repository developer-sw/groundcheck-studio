"""P3 arithmetic oracles use independently reviewed source CSVs, without a DB or a model."""

import csv
import json
from copy import deepcopy
from pathlib import Path

import pytest

from services.backend.app.impact_economics import compute
from services.backend.app.impact_schedule import schedule_result

PACK = Path(__file__).resolve().parents[3] / "fixtures/p1-landscape"


def records(filename):
    with (PACK / filename).open(encoding="utf-8-sig", newline="") as csv_file:
        return list(csv.DictReader(csv_file))


def fixture():
    manifest = json.loads((PACK / "manifest.json").read_text(encoding="utf8"))
    scope = manifest["scope"]
    ref = {"kind": "procurement_item", "id": "immutable-order-row-A", "version_id": "po-edition"}
    provenance, lines = {}, []
    for i, row in enumerate(records("cost-assumptions.csv"), 2):
        key = f"cost-source-R{i}"
        lines.append(
            {
                **row,
                "unit_price": row["unit_price"] or None,
                "included_scope": row["scope"],
                "scope": scope,
                "price_unit": row["unit"],
                "state": "assumed" if row["unit_price"] else "unknown",
                "recovers_line_id": row["recovers_line_id"] or None,
                "provenance_id": key,
            }
        )
        provenance[key] = {
            "data_class": "test_assumption",
            "review_status": "verified",
            "source": {"source_version_id": "s", "evidence_id": key, "source_sha256": "a" * 64},
            "source_attestation": row,
        }
    purchases = []
    for row in records("purchase-order.csv"):
        order = dict(ref, id="immutable-order-row-" + row["procurement_item_id"].split("-")[-1])
        pin = {
            "source_version_id": order["version_id"],
            "evidence_id": order["id"],
            "source_sha256": "b" * 64,
        }
        provenance[order["id"]] = {
            "review_status": "verified",
            "source": pin,
            "source_attestation": row,
        }
        purchases.append({"item_ref": order, "stage": row["stage"], "provenance_id": order["id"]})
    schedule = {
        "state": "known",
        "missing_inputs": [],
        "tasks": [
            {
                "task_id": r["task_id"],
                "predecessor_ids": r["predecessors"].split("+") if r["predecessors"] else [],
                "duration_days": r["duration_days"],
                "provenance_id": r["task_id"] + "-row",
            }
            for r in records("schedule.csv")
        ],
    }
    econ = {
        "scope": scope,
        "assumptions": ["합성 입력"],
        "cost_lines": lines,
        "schedule": schedule,
        "procurement": purchases,
    }
    subject = {
        "procurement_ref": ref,
        "early_goal": "candidate",
        "late_goal": "candidate",
        "early_scope": scope,
        "late_scope": scope,
        "before_line_ids": ["plan-before"],
        "after_line_ids": ["plan-after"],
        "extra_line_ids": ["wrong", "refund", "rebuild", "early"],
        "task_delay_days": {},
        "rounding_places": 0,
    }
    graph = {
        "changes": [{"entity_id": "tree-subject"}],
        "findings": [{"status": "mismatch", "target": ref, "scope": scope}],
    }
    return [
        econ,
        provenance,
        subject,
        {"review_context_id": "base", "rows": []},
        {"review_context_id": "candidate", "rows": []},
        graph,
    ]


def test_p1_independent_cost_and_schedule_oracles():
    args = fixture()
    independent = json.loads((PACK / "manifest.json").read_text(encoding="utf8"))["expectations"]
    for delay, expected in zip(
        independent["schedule"]["A_plus_days"],
        independent["schedule"]["expected_finish_days"],
        strict=True,
    ):
        args[2]["task_delay_days"] = {"A": str(delay)}
        result = compute(*args)
        assert result["schedule"]["candidate"]["finish_days"] == str(expected)
        assert result["schedule"]["baseline"]["finish_days"] == "5"
        assert result["schedule"]["finish_delta_days"] == str(expected - 5)
    cost = result["economics"]
    assert cost["currency"] == "KRW" and cost["normal_change"] == "-20000"
    assert cost["normal_before"]["total"] == "120000" and cost["normal_after"]["total"] == "100000"
    assert cost["late"]["total"] == independent["cost"]["late_extra"] == "1400000"
    assert cost["potential_avoidance"] == independent["cost"]["potential_avoidance"] == "1300000"
    assert cost["early"]["total"] == "100000"
    assert [r["recovery_state"] for r in cost["lines"] if r["category"] == "recovery"] == [
        "potential"
    ]
    assert cost["potential_with_independent_review"] is None
    assert any("unknown" in s for s in cost["omissions"])
    base = result["schedule"]["baseline"]
    assert base["critical_task_ids"] == ["B", "C"]
    assert base["critical_edges"] == [{"from_task": "B", "to_task": "C"}]
    assert {r["task_id"]: r["slack_days"] for r in base["tasks"]} == {"A": "2", "B": "0", "C": "0"}


def test_changed_rates_signed_results_and_rounding():
    args = fixture()
    lines = {r["line_id"]: r for r in args[0]["cost_lines"]}
    for key, price in (
        ("wrong", "300.49"),
        ("refund", "50.49"),
        ("rebuild", "0.51"),
        ("early", "1000"),
    ):
        lines[key]["unit_price"] = price
    cost = compute(*args)["economics"]
    assert cost["late"]["total"] == "251" and cost["potential_avoidance"] == "-749"
    args[2]["rounding_places"] = 2
    assert compute(*args)["economics"]["potential_avoidance"] == "-749.49"
    lines["wrong"].update(
        quantity="999999999999999999.999999", unit_price="999999999999999999.999999"
    )
    assert (
        next(r["amount"] for r in compute(*args)["economics"]["lines"] if r["line_id"] == "wrong")
        == "999999999999999999999998000000000000.000000000001"
    )


@pytest.mark.parametrize(
    "problem",
    [
        "goal",
        "scope",
        "other_order",
        "other_version",
        "unverified",
        "unpriced",
        "unit",
        "currency",
        "double_refund",
        "over_recovery",
        "duplicate_charge",
        "bundle",
        "date",
    ],
)
def test_incomplete_or_incomparable_costs(problem):
    args = fixture()
    econ, prov, scenario, _, _, graph = args
    lines = {r["line_id"]: r for r in econ["cost_lines"]}
    if problem == "goal":
        scenario["late_goal"] = "different-design"
    if problem == "scope":
        scenario["early_scope"] = "different-budget"
    if problem == "other_order":
        scenario["procurement_ref"] = dict(scenario["procurement_ref"], id="other-line")
    if problem == "other_version":
        scenario["procurement_ref"] = dict(scenario["procurement_ref"], version_id="old-order")
    if problem == "unverified":
        graph["findings"][0]["status"] = "needs_review"
    if problem == "unpriced":
        lines["rebuild"].update(unit_price=None, state="unknown")
    if problem == "unit":
        lines["rebuild"]["price_unit"] = "m2"
    if problem == "currency":
        lines["rebuild"]["currency"] = "USD"
    if problem == "over_recovery":
        lines["refund"]["unit_price"] = "3000000"
    if problem == "date":
        lines["early"]["as_of"] = "2024-01-01"
    if problem == "double_refund":
        econ["cost_lines"].append(
            dict(lines["refund"], line_id="return2", inclusion_key="second-offset")
        )
        scenario["extra_line_ids"].append("return2")
    if problem == "duplicate_charge":
        scenario["cost_components"] = {
            "wrong": ["purchase-A"],
            "rebuild": ["purchase-A", "installation"],
        }
    if problem == "bundle":
        prov["separate-work"] = deepcopy(prov[lines["rebuild"]["provenance_id"]])
        prov["separate-work"]["source"]["evidence_id"] = "separate-labor-row"
        econ["cost_lines"].append(
            dict(
                lines["rebuild"],
                line_id="labor",
                category="labor",
                inclusion_key="labor-add",
                included_scope="별개 작업 구역의 추가 작업",
                provenance_id="separate-work",
            )
        )
        scenario["extra_line_ids"].append("labor")
    result = compute(*args)["economics"]
    assert result["potential_avoidance"] is None
    assert result["comparison_reasons"] or result["late"]["missing"] or result["early"]["missing"]
    if problem == "unpriced":
        assert result["late"]["known_subtotal"] == "800000"
    if problem == "bundle":
        scenario["cost_components"] = {
            "rebuild": ["work-package-1-material"],
            "labor": ["work-package-2-labor"],
        }
        assert compute(*args)["economics"]["late"]["total"] == "2000000"


def test_verified_independent_review_effort_and_amount_attestation():
    args = fixture()
    econ, prov, scenario = args[:3]
    line = dict(
        econ["cost_lines"][0],
        line_id="measured",
        category="review_hours",
        inclusion_key="design-measurement",
        quantity="2",
        unit="h",
        price_unit="h",
        unit_price="40000",
        included_scope="현장 별도 검토업무의 실측 인시",
        provenance_id="working-time",
    )
    econ["cost_lines"].append(line)
    prov["working-time"] = deepcopy(next(iter(prov.values())))
    scenario["extra_line_ids"].append("measured")
    scenario["amount_bases"] = {"measured": "measured_review"}
    result = compute(*args)["economics"]
    assert (
        result["potential_avoidance"] == "1300000"
        and result["potential_with_independent_review"] is None
    )
    line["state"] = "known"
    prov["working-time"].update(
        data_class="authorized_project",
        source_attestation={
            "amount_basis": "measured_review",
            "independent_task_id": "field-survey-check",
        },
    )
    result = compute(*args)["economics"]
    assert result["review_hours"] == "2" and result["review_cost"]["total"] == "80000"
    assert result["potential_with_independent_review"] == "1380000"
    scenario["cost_components"] = {"early": ["review-A"], "measured": ["review-A"]}
    assert compute(*args)["economics"]["potential_with_independent_review"] is None


@pytest.mark.parametrize(
    "problem",
    [
        "cycle",
        "missing_parent",
        "duplicate",
        "duration",
        "unit",
        "unknown",
        "bad_delta",
        "other_task",
        "different_goal",
    ],
)
def test_dag_incomplete_input_never_guesses_finish(problem):
    args = fixture()
    plan = args[0]["schedule"]
    if problem == "cycle":
        plan["tasks"][0]["predecessor_ids"] = ["C"]
    if problem == "missing_parent":
        plan["tasks"][0]["predecessor_ids"] = ["absent"]
    if problem == "duplicate":
        plan["tasks"].append(deepcopy(plan["tasks"][0]))
    if problem == "duration":
        plan["tasks"][0]["duration_days"] = None
    if problem == "unit":
        plan["tasks"][0]["unit"] = "h"
    if problem == "unknown":
        plan.update(state="unknown", missing_inputs=["달력 및 검수 공정표"])
    if problem == "bad_delta":
        args[2]["task_delay_days"] = {"A": "-1"}
    if problem == "other_task":
        args[2]["task_delay_days"] = {"nonexistent": "2"}
    if problem == "different_goal":
        args[2]["late_goal"] = "previous"
    result = compute(*args)["schedule"]
    assert result["candidate"]["finish_days"] is None and result["missing_inputs"]


def test_e07_normal_quantity_delta_and_price_do_not_feed_failure_savings():
    args = fixture()
    args[0].update(cost_lines=[], procurement=[])
    args[2] = None
    args[5]["changes"] = [{"entity_id": "route"}]
    row = {
        "category": "path_paving",
        "unit": "m2",
        "entity_ids": ["route"],
        "catalog_item_id": "paving-grade",
        "quantity": 195,
        "removed_entity_ids": [],
        "evidence_ids": ["source"],
        "formula": "중심선 130m × 설계 폭",
        "unit_price": 20000,
        "currency": "KRW",
        "price_state": "known",
        "price_date": "2026-12-01",
        "price_source": "검수 가격표",
        "price_scope": "포장 설치",
    }
    args[3]["rows"] = [row]
    args[4]["rows"] = [dict(row, quantity=234, baseline_quantity=195)]
    result = compute(*args)["economics"]
    assert result["quantity_changes"][0]["delta"] == "39"
    assert result["normal_change"] == "780000" and result["potential_avoidance"] is None
    args[4]["rows"][0].update(unit_price=None, price_state="unknown")
    assert compute(*args)["economics"]["normal_change"] is None
    # No duplicate summation when multiple relation paths reach this same mismatch.
    args = fixture()
    args[-1]["findings"] *= 3
    assert compute(*args)["economics"]["potential_avoidance"] == "1300000"


def test_ledger_itemization_and_exact_charge_cannot_be_overridden_by_new_labels():
    args = fixture()
    econ, provenance, scenario = args[:3]
    rebuild = next(r for r in econ["cost_lines"] if r["category"] == "rework")
    original = provenance[rebuild["provenance_id"]]
    original["source_attestation"] = {"included_components": "crew | equipment"}
    assert compute(*args)["economics"]["late"]["total"] == "1400000"
    scenario["cost_components"] = {rebuild["line_id"]: ["crew"]}
    assert compute(*args)["economics"]["late"]["total"] is None
    scenario["cost_components"] = {}
    econ["cost_lines"].append(
        dict(
            rebuild,
            line_id="alias",
            inclusion_key="other-id",
            included_scope="같은 원문 청구의 새 이름",
        )
    )
    scenario["extra_line_ids"].append("alias")
    report = compute(*args)["economics"]
    assert report["late"]["total"] is None and report["late"]["known_subtotal"] == "800000"


def test_scoped_normal_plan_cost_requires_no_procurement_error():
    args = fixture()
    args[-1]["findings"] = []
    result = compute(*args)["economics"]
    assert result["normal_change"] == "-20000" and result["potential_avoidance"] is None


def test_unrelated_or_unattributed_material_cannot_be_billed_to_verified_order():
    args = fixture()
    wrong = next(r for r in args[0]["cost_lines"] if r["category"] == "wrong_order")
    wrong["included_scope"] = "S-B 구매 자재비"
    pin = args[1][wrong["provenance_id"]]["source_attestation"]
    pin["scope"] = wrong["included_scope"]
    result = compute(*args)["economics"]
    assert result["potential_avoidance"] is None and result["late"]["total"] is None
    wrong["included_scope"] = pin["scope"] = "대상 미지정 구매비"
    assert compute(*args)["economics"]["late"]["total"] is None
    # Exact structured identifiers also take precedence over an optimistic allocation.
    wrong["included_scope"] = pin["scope"] = "S-A 자재비"
    pin["procurement_item_id"] = "PO-B"
    assert compute(*args)["economics"]["late"]["total"] is None


def test_e07_subset_excludes_unrelated_objects_and_unsupported_allocations():
    args = fixture()
    args[2] = None
    args[5]["changes"] = [{"entity_id": "selected", "field": "existence"}]
    common = {
        "unit_price": 100,
        "price_state": "known",
        "currency": "KRW",
        "price_scope": "설치",
        "price_date": "2026-12-01",
        "price_source": "가격표",
        "entity_ids": ["neighbor"],
        "removed_entity_ids": [],
        "evidence_ids": [],
        "formula": "E07 고유 객체를 집계",
        "catalog_item_id": "catalog",
        "category": "tree",
        "unit": "EA",
        "quantity": 1,
    }
    unrelated = dict(common, entity_ids=["other-only"], unit="m", category="utility")
    args[3]["rows"] = [common, unrelated]
    args[4]["rows"] = [
        dict(common, entity_ids=["neighbor", "selected"], quantity=2),
        dict(unrelated, quantity=7),
    ]
    report = compute(*args)["economics"]
    assert len(report["quantity_changes"]) == 1
    assert report["quantity_changes"][0]["entity_ids"] == ["selected"]
    assert report["normal_before"]["total"] == "0" and report["normal_after"]["total"] == "100"
    # A mixed surface area with no per-entity measurements cannot be allocated by count.
    for row in (args[3]["rows"][0], args[4]["rows"][0]):
        row.update(category="lawn", unit="m2")
    assert compute(*args)["economics"]["normal_after"]["total"] is None


def test_long_dag_and_fractional_days():
    tasks = [
        {
            "task_id": str(i),
            "predecessor_ids": [str(i - 1)] if i else [],
            "duration_days": "0.1",
            "provenance_id": "source",
        }
        for i in range(500)
    ]
    result = schedule_result(
        {"tasks": tasks, "state": "known", "missing_inputs": []}, {"17": "0.2"}, []
    )
    assert (
        result["baseline"]["finish_days"] == "50" and result["candidate"]["finish_days"] == "50.2"
    )
