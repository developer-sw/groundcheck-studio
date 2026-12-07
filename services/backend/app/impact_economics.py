"""Deterministic, scoped USD/KRW/etc. accounting using the pinned P1 ledger and E07 quantities."""

import re
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from .impact_schedule import decimal_text, schedule_result


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def subtotal(values, missing, quantum):
    # Round the aggregate once. Line amounts keep their exact signed product.
    amount = sum(values, Decimal(0)).quantize(quantum, rounding=ROUND_HALF_UP) if values else None
    return {
        "known_subtotal": decimal_text(amount),
        "total": None if missing else decimal_text(amount),
        "missing": list(dict.fromkeys(missing)),
    }


def difference(after, before, field):
    a, b = after[field], before[field]
    return decimal_text(Decimal(a) - Decimal(b)) if None not in (a, b) else None


def affected_rows(baseline, candidate, graph):
    """Compare authoritative E07 rows. A removed group's amount on the candidate is zero."""

    def index(doc):
        indexes = {}
        for row in doc.get("rows", []):
            category = row["category"]
            member = ""
            if category in ("path_length", "path_paving"):
                ids = set(row["entity_ids"]) | set(row["removed_entity_ids"])
                member = tuple(sorted(ids))
            indexes[(category, row["unit"], row["catalog_item_id"], member)] = row
        return indexes

    if not baseline or not candidate:
        return [], []
    direct = {c["entity_id"] for c in graph.get("changes", [])}
    left, right = index(baseline), index(candidate)
    output, pricing = [], []
    for key in sorted(left.keys() | right.keys(), key=str):
        old, new = left.get(key), right.get(key)
        entities = sorted(
            direct.intersection(
                i for r in (old, new) if r for i in r["entity_ids"] + r["removed_entity_ids"]
            )
        )
        if not entities:
            continue
        row = new or old

        # Only EA rows have an authoritative per-ID quantity (one). Never prorate a
        # mixed area/length by object count or price an unrelated neighbor.
        def scoped_quantity(item):
            if not item or not direct.intersection(item["entity_ids"]):
                return Decimal(0)
            if direct.issuperset(item["entity_ids"]):
                return number(item["quantity"])
            if (
                item["unit"] == "EA"
                and item["category"] in ("tree", "facility")
                and number(item["quantity"]) == len(set(item["entity_ids"]))
            ):
                return Decimal(len(direct.intersection(item["entity_ids"])))
            return None

        old_quantity, new_quantity = scoped_quantity(old), scoped_quantity(new)
        delta = new_quantity - old_quantity if None not in (new_quantity, old_quantity) else None
        output.append(
            {
                "category": key[0],
                "unit": key[1],
                "catalog_item_id": key[2],
                "before": decimal_text(old_quantity),
                "after": decimal_text(new_quantity),
                "delta": decimal_text(delta),
                "entity_ids": entities,
                "evidence_ids": sorted({i for r in (old, new) if r for i in r["evidence_ids"]}),
                "formula": row["formula"],
                "unit_price": decimal_text(number(row["unit_price"])),
                "currency": row["currency"],
                "as_of": row["price_date"],
                "price_source": row["price_source"],
                "price_scope": row["price_scope"],
            }
        )
        pricing.append((old, new, old_quantity, new_quantity))
    return output, pricing


def normal_quantity_costs(pricing, quantum, currency):
    missing, pre, post = [], [], []
    for old, new, old_qty, new_qty in pricing:
        row = new or old
        if old_qty == new_qty and row["category"] == "path_length":
            # Measured centreline remains informative while the paving area changes.
            continue
        reason = f"{row['category']} ({', '.join(row['entity_ids']) or row['catalog_item_id'] or row['unit']})"
        if None in (old_qty, new_qty):
            missing.append(reason + " · 전후 확정 물량 필요")
            continue
        # A zero count for a genuinely absent item is known without a rate.
        required = [r for r, qty in ((old, old_qty), (new, new_qty)) if qty != 0]
        if not required:
            continue
        if any(
            not r
            or r["price_state"] != "known"
            or not r["price_scope"]
            or not r["price_source"]
            or not r["price_date"]
            or number(r["unit_price"]) is None
            for r in required
        ):
            missing.append(reason + " · 적용 규격의 단가·기준일·출처·포함 범위 필요")
            continue
        if (
            {r["currency"] for r in required} != {currency}
            or len({r["price_scope"] for r in required}) != 1
            or len({r["price_date"] for r in required}) != 1
        ):
            missing.append(reason + " · 동일 통화·기준일·포함 범위 필요")
            continue
        pre.append(old_qty * number(old["unit_price"]) if old_qty else Decimal(0))
        post.append(new_qty * number(new["unit_price"]) if new_qty else Decimal(0))
    if not pre and not missing:
        missing.append("비교 가능한 변경 범위의 E07 수량 및 단가가 없음")
    return subtotal(pre, missing, quantum), subtotal(post, missing, quantum)


def cost_basis(line, provenance, declaration, missing):
    if not provenance or provenance.get("review_status") != "verified":
        missing.append("검수된 단가 출처 필요")
        return "unknown"
    source_class = provenance["data_class"]
    if declaration:
        attestation = provenance.get("source_attestation") or {}
        if (
            source_class != "authorized_project"
            or line["state"] != "known"
            or attestation.get("amount_basis") != declaration
            or (declaration == "measured_review" and not attestation.get("independent_task_id"))
        ):
            missing.append("실지출·승인 견적·독립 실측 구분을 뒷받침하는 검수 원문 필요")
            return "unknown"
        return declaration
    if source_class in ("synthetic", "test_assumption"):
        return "synthetic"
    if line["state"] == "assumed":
        return "user_assumption"
    return {"public_reference": "public_rate", "authorized_project": "project_input"}.get(
        source_class, "unknown"
    )


def result_line(line, role, scenario, provenance):
    key = line["line_id"]
    missing = []
    source = provenance.get(line["provenance_id"]) or {}
    basis = cost_basis(line, source, scenario.get("amount_bases", {}).get(key), missing)
    if role == "review" and basis != "measured_review":
        missing.append("독립된 검토 업무의 순절감 인시 실측 원문 필요")
    quantity, rate = number(line["quantity"]), number(line["unit_price"])
    if quantity is None or rate is None or not line.get("as_of") or line["state"] == "unknown":
        missing.append("수량·단가·기준일 미확인")
    if line["unit"] != line["price_unit"] or (role == "review" and line["unit"] != "h"):
        missing.append("수량과 단가의 단위 불일치")
    if not line["included_scope"].strip():
        missing.append("단가에 포함된 작업 범위 미확인")
    components = scenario.get("cost_components", {}).get(key, [line["inclusion_key"]])
    components = [c.strip().casefold() for c in components]
    if not components or not all(components) or len(set(components)) != len(components):
        missing.append("작업별 포함 비용 키 누락 또는 중복")
    # An attested itemization takes precedence over a reviewer's proposed allocation.
    source_components = (source.get("source_attestation") or {}).get("included_components")
    if source_components:
        verified = {c.strip().casefold() for c in source_components.split("|") if c.strip()}
        if not verified or (
            key in scenario.get("cost_components", {}) and set(components) != verified
        ):
            missing.append("검토자가 입력한 세부 비용 키와 원문의 포함 항목 불일치")
        components = sorted(verified)
    amount = None if missing else quantity * rate
    if amount is not None and line["category"] == "recovery":
        amount = -amount
    recovery = None
    if line["category"] == "recovery":
        attestation = source.get("source_attestation") or {}
        recovery = (
            "received"
            if basis == "incurred" and attestation.get("recovery_status") == "received"
            else "potential"
        )
    return {
        "recovery_state": recovery,
        **{
            k: line[k]
            for k in (
                "line_id",
                "category",
                "unit",
                "currency",
                "as_of",
                "included_scope",
                "provenance_id",
                "recovers_line_id",
            )
        },
        "role": role,
        "quantity": decimal_text(quantity),
        "unit_price": decimal_text(rate),
        "amount": decimal_text(amount),
        "amount_basis": basis,
        "source": source.get("source"),
        "missing": missing,
        "components": components,
    }


def refuse(row, reason):
    row["amount"] = None
    if reason not in row["missing"]:
        row["missing"].append(reason)


def qualify_costs(rows, bound, scope, currency, components):
    """Use one charge per component per scenario; baseline/candidate plans are alternatives."""
    by_id = {r["line_id"]: r for r in rows}
    recovery_seen = set()
    allocations = defaultdict(list)
    bundles = [r for r in rows if r["category"] == "rework"]
    for row in rows:
        line = bound[row["line_id"]]
        if line["scope"] != scope or row["currency"] != currency:
            refuse(row, "동일 범위·통화로 비교할 수 없음")
        if row["category"] == "recovery":
            target = row["recovers_line_id"]
            original = by_id.get(target)
            if (
                not original
                or original["category"] != "wrong_order"
                or original["unit"] != row["unit"]
            ):
                refuse(row, "선택한 원 발주 비용·수량 단위와 회수 행의 연결 필요")
            elif target in recovery_seen:
                for other in rows:
                    if other["category"] == "recovery" and other["recovers_line_id"] == target:
                        refuse(other, "같은 발주 비용의 회수액 중복")
            elif None in (original["amount"], row["amount"]):
                refuse(row, "원 발주액과 회수 상한 검증 필요")
            elif abs(Decimal(row["amount"])) > Decimal(original["amount"]):
                refuse(row, "회수액이 원 발주액을 초과함")
            recovery_seen.add(target)
        # Rework may already include the same labor, equipment or disposal. Distinguish
        # its components before adding any separately billed costs in that work package.
        if (
            bundles
            and row["category"] in ("labor", "equipment", "demolition_disposal")
            and (
                row["line_id"] not in components
                or any(b["line_id"] not in components for b in bundles)
            )
        ):
            refuse(row, "재시공 단가와 별도 항목의 세부 포함 범위 검수 필요")
        for key in set(row["components"] + [line["inclusion_key"].strip().casefold()]):
            allocations[("component", key)].append(row)
        included = " ".join(line["included_scope"].casefold().split())
        if included:
            allocations[("scope", included)].append(row)
        if row["source"] and row["quantity"] is not None and row["unit_price"] is not None:
            # The same original row and amount cannot acquire a second charge by relabeling it.
            source = row["source"]
            allocations[
                (
                    "source",
                    source["evidence_id"],
                    source["source_version_id"],
                    row["quantity"],
                    row["unit_price"],
                    row["currency"],
                    row["unit"],
                )
            ].append(row)
    alternatives = {
        "normal_before": "normal_after",
        "normal_after": "normal_before",
        "early": "late",
        "late": "early",
    }
    for key, group in allocations.items():
        counts = Counter(row["role"] for row in group)
        for row in group:
            role = row["role"]
            if counts[role] > 1 or counts.keys() - {role, alternatives.get(role)}:
                refuse(row, f"비용 포함 범위 또는 원문 청구 중복 · {key[1]}")


def collect_lines(economic, scenario, provenance):
    bound = {line["line_id"]: line for line in economic["cost_lines"]}
    groups = {
        "normal_before": scenario.get("before_line_ids", []),
        "normal_after": scenario.get("after_line_ids", []),
        "extra": scenario.get("extra_line_ids", []),
    }
    missing = defaultdict(list)
    seen = set()
    rows = []
    for role, ids in groups.items():
        for key in ids:
            line = bound.get(key)
            group = role
            if role == "extra" and line:
                group = {"early_review": "early", "review_hours": "review"}.get(
                    line["category"], "late"
                )
            if (
                key in seen
                or not line
                or (line["category"] == "normal_change") != (role != "extra")
            ):
                message = key + " · 중복·누락 또는 비용 분류 불일치"
                for section in ("early", "late") if group == "extra" else (group,):
                    missing[section].append(message)
                for row in rows:
                    if row["line_id"] == key:
                        refuse(row, message)
                continue
            seen.add(key)
            rows.append(result_line(line, group, scenario, provenance))
    currencies = {r["currency"] for r in rows}
    currency = next(iter(currencies)) if len(currencies) == 1 else None
    itemized = set(scenario.get("cost_components", {}))
    for row in rows:
        attestation = (provenance.get(row["provenance_id"]) or {}).get("source_attestation") or {}
        if attestation.get("included_components"):
            itemized.add(row["line_id"])
    qualify_costs(rows, bound, economic["scope"], currency, itemized)
    excluded = []
    for key in sorted(bound.keys() - seen):
        line = bound[key]
        note = " · 수량·단가 또는 기준일 미확인" if line["state"] == "unknown" else ""
        excluded.append(key + note)
    return rows, missing, currency, excluded


def run_comparison(scenario, economic, candidate, graph):
    if not scenario:
        return ["비교할 최종 목표·범위·비용 행을 선택해 주세요."], []
    comparable = []
    if scenario["early_goal"] != scenario["late_goal"] or scenario["early_goal"] != candidate.get(
        "review_context_id"
    ):
        comparable.append("조기·늦은 발견의 최종 설계 목표가 동일한 후보 판본이어야 함")
    if {scenario["early_scope"], scenario["late_scope"]} != {economic["scope"]}:
        comparable.append("조기·늦은 발견 범위와 업무 기준의 비교 범위 불일치")
    anchor = scenario["procurement_ref"]
    matched = any(
        f["status"] == "mismatch" and f["target"] == anchor and f["scope"] == economic["scope"]
        for f in graph.get("findings", [])
    )
    procurement = next((p for p in economic["procurement"] if p["item_ref"] == anchor), None)
    link_errors = []
    if not matched or not procurement:
        link_errors.append("선택한 발주 원문과 판본에 연결된 확인된 불일치 필요")
    elif procurement["stage"] == "unknown":
        link_errors.append("선택된 발주 행의 검수된 발주·시공 단계 필요")
    return comparable, link_errors


def bind_order_lines(rows, scenario, economic, provenance, graph):
    """Check identified order/entity labels against the *pinned* procurement originals."""
    orders = {}
    for item in economic["procurement"]:
        doc = provenance.get(item.get("provenance_id")) or {}
        pin = doc.get("source") or {}
        ref = item["item_ref"]
        if (
            doc.get("review_status") != "verified"
            or pin.get("source_version_id") != ref["version_id"]
            or pin.get("evidence_id") != ref["id"]
        ):
            continue
        fields = doc.get("source_attestation") or {}
        orders[(ref["version_id"], ref["id"])] = fields
    anchor = scenario.get("procurement_ref") or {}
    selected = (anchor.get("version_id"), anchor.get("id"))
    reached_entities = {c["entity_id"] for c in graph.get("changes", [])}
    for finding in graph.get("findings", []):
        if finding["status"] in ("review", "match", "mismatch"):
            reached_entities.update(finding.get("entity_ids", []))
    for row in rows:
        source = (provenance.get(row["provenance_id"]) or {}).get("source_attestation") or {}
        linked = {
            key: source[key] for key in ("procurement_item_id", "entity_id") if source.get(key)
        }
        named = set()
        for ref, fields in orders.items():
            for field in ("procurement_item_id", "entity_id"):
                name = fields.get(field)
                if name and re.search(
                    r"(?<![A-Za-z0-9_-])" + re.escape(name) + r"(?![A-Za-z0-9_-])",
                    row["included_scope"],
                ):
                    named.add(ref)
        cited = named
        if linked or source.get("procurement_version_id"):
            cited = {
                ref
                for ref, fields in orders.items()
                if all(fields.get(k) == v for k, v in linked.items())
                and (
                    not source.get("procurement_version_id")
                    or ref[0] == source["procurement_version_id"]
                )
            }
            if not cited or (named and named != cited):
                refuse(row, "원문에 지정한 대상·발주 행·판본이 서로 일치하지 않음")
                continue
        if row["role"].startswith("normal_"):
            if cited and any(orders[ref].get("entity_id") not in reached_entities for ref in cited):
                refuse(row, "정상 계획비 행이 실제 변경·연관 검토 대상과 일치하지 않음")
        elif (cited and cited != {selected}) or (row["category"] == "wrong_order" and not cited):
            refuse(row, "원문 비용을 선택한 발주 행 및 대상에 단독으로 귀속할 근거 필요")
    originals = {r["line_id"]: r for r in rows}
    for row in rows:
        if (
            row["category"] == "recovery"
            and row["amount"] is not None
            and originals[row["recovers_line_id"]]["amount"] is None
        ):
            refuse(row, "원 발주 비용 귀속 확인 후 회수액 차감 가능")


def summarize(role, rows, missing, quantum):
    bucket = [r for r in rows if r["role"] == role]
    issues = list(missing)
    for row in bucket:
        issues.extend(row["line_id"] + " · " + reason for reason in row["missing"])
    known = [Decimal(r["amount"]) for r in bucket if r["amount"] is not None]
    if not bucket:
        issues.append("선택한 비용 행 또는 명시적인 0원 근거 필요")
    return subtotal(known, issues, quantum)


def compute(
    economic_input, provenance_by_id, scenario, base_quantity, candidate_quantity, graph_report
):
    """All source documents belong to the version-pinned run; the caller verifies project and version IDs."""
    with localcontext() as precision:
        precision.prec = 64
        return _compute(
            economic_input or {},
            provenance_by_id,
            scenario or {},
            base_quantity or {},
            candidate_quantity or {},
            graph_report,
        )


def _compute(economic, provenance, scenario, baseline, candidate, graph):
    economic = {
        "cost_lines": [],
        "scope": "",
        "assumptions": [],
        "procurement": [],
        "schedule": {},
        **economic,
    }
    decimals = scenario.get("rounding_places", 6)
    quantum = Decimal(1).scaleb(-decimals)
    comparable, linkage = run_comparison(scenario, economic, candidate, graph)
    rows, missing, currency, excluded = collect_lines(economic, scenario, provenance)
    quantities, pricing = affected_rows(baseline, candidate, graph)
    if currency is None and not rows:
        units = {r["currency"] for r in quantities if r["currency"]}
        currency = next(iter(units)) if len(units) == 1 else None
    bind_order_lines(rows, scenario, economic, provenance, graph)
    # Planned before/after costs can be compared without a procurement error.
    for row in rows:
        checks = list(comparable)
        if not row["role"].startswith("normal_"):
            checks.extend(linkage)
        elif not graph.get("changes"):
            checks.append("계획비를 적용할 변경 객체 및 후보 판본 필요")
        for error in checks:
            refuse(row, error)
    groups = {
        role: summarize(role, rows, missing[role], quantum)
        for role in ("normal_before", "normal_after", "early", "late", "review")
    }
    if not scenario.get("before_line_ids") and not scenario.get("after_line_ids"):
        groups["normal_before"], groups["normal_after"] = normal_quantity_costs(
            pricing, quantum, currency
        )
    before, after, early, late = (
        groups[k] for k in ("normal_before", "normal_after", "early", "late")
    )
    reasons = comparable + linkage
    extra_dates = {r["as_of"] for r in rows if r["role"] in ("early", "late") and r["as_of"]}
    if len(extra_dates) > 1:
        reasons.append("조기·늦은 발견의 공통 가격 기준일 또는 검수된 환산 근거 필요")
    normal_dates = {r["as_of"] for r in rows if r["role"].startswith("normal_") and r["as_of"]}
    normal_delta = difference(after, before, "total") if len(normal_dates) <= 1 else None
    normal_reasons = ["기존·후보 계획의 공통 단가 기준일 필요"] if len(normal_dates) > 1 else []
    avoidance = difference(late, early, "total") if not reasons else None
    staff = groups["review"]["total"]
    staff_hours = [
        Decimal(r["quantity"]) for r in rows if r["role"] == "review" and r["amount"] is not None
    ]
    report = {
        "procurement_ref": scenario.get("procurement_ref"),
        "procurement_stage": next(
            (
                p["stage"]
                for p in economic["procurement"]
                if p["item_ref"] == scenario.get("procurement_ref")
            ),
            None,
        ),
        "scope": economic["scope"],
        "currency": currency,
        "rounding_rule": f"행은 십진수로 정확히 곱하고 각 시나리오 합계에서 소수 {decimals}자리로 사사오입(ROUND_HALF_UP)",
        "comparison_reasons": reasons,
        "normal_before": before,
        "normal_after": after,
        "normal_change": normal_delta,
        "normal_known_delta": difference(after, before, "known_subtotal")
        if len(normal_dates) <= 1
        else None,
        "early": early,
        "late": late,
        "potential_avoidance": avoidance,
        "review_cost": groups["review"],
        "review_hours": decimal_text(sum(staff_hours)) if staff_hours else None,
        "potential_with_independent_review": decimal_text(Decimal(staff) + Decimal(avoidance))
        if None not in (staff, avoidance)
        else None,
        "lines": rows,
        "quantity_changes": quantities,
        "assumptions": economic["assumptions"],
        "omissions": normal_reasons
        + ["비교 범위에서 선택하지 않은 비용 행 · " + k for k in excluded],
    }
    schedule = schedule_result(economic["schedule"], scenario.get("task_delay_days"), comparable)
    return {"economics": report, "schedule": schedule}
