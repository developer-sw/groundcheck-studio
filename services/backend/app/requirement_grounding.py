"""Evidence gates for provider drafts. Compare the full selected record, not just the cited span."""

import re
from collections import defaultdict

from . import requirements_provider as provider
from .store import Problem

MESSAGES = {
    "ambiguous_target": "같은 이름이나 복수 대상이 있습니다. 원문에 해당하는 객체 ID를 확인하세요.",
    "unknown_target": "원문의 객체를 장면에서 찾을 수 없습니다. 등록 ID를 확인하세요.",
    "wrong_target": "제안 대상과 원문의 객체가 다릅니다. 대상과 적용 범위를 다시 연결하세요.",
    "missing_height": "층고가 명시되지 않았습니다. 층수·총높이에서 층고를 추정하지 않습니다.",
    "ambiguous_height": "층고가 여러 개입니다. 각 값이 적용되는 층과 구역을 확인하세요.",
    "wrong_metric": "원문과 제안의 치수 항목이 다릅니다. 산정 항목을 확인하세요.",
    "unit_conflict": "같은 규격의 수치가 서로 다릅니다. 단위와 적용 값을 확인하세요.",
    "missing_unit": "수치 옆에 길이 단위가 없습니다. 단위를 명시한 자료가 필요합니다.",
    "non_length": "길이에 사용할 수 없는 단위입니다. 면적·부피와 구분하세요.",
    "wrong_unit": "원문과 제안의 수치 또는 환산 단위가 일치하지 않습니다.",
    "wrong_limit": "원문의 최소·최대 방향을 확인하세요.",
    "revision_unknown": "판본의 선후 관계가 불명확합니다. 현행본을 지정하세요.",
    "superseded": "폐기·참고 자료만 있습니다. 유효한 현행본이 필요합니다.",
    "current_conflict": "같은 규격을 현행으로 표시한 자료가 여러 개입니다. 채택할 판본을 확인하세요.",
    "wrong_revision": "제안의 근거가 현행본이 아닙니다. 현행 원문을 다시 검토하세요.",
    "order_only": "이 대상의 승인 설계 근거가 없습니다. 발주 관측값으로 설계값을 채우지 않습니다.",
    "unapproved": "아직 승인되지 않은 초안입니다. 승인 도서를 확인하세요.",
    "wrong_role": "승인 설계와 발주 관측의 출처가 다릅니다. 요청한 자료의 역할을 확인하세요.",
    "invalid_source": "선택한 판본에 없는 근거입니다. 원문을 다시 선택하세요.",
    "invalid_quote": "원문 전체와 인용을 대조할 수 없습니다. 원문 위치와 문장을 확인하세요.",
    "missing_row": "공급자가 후보를 반환하지 않았습니다. 원문을 직접 검토하세요.",
    "uncertain": "부정·추정 또는 미확정 표현입니다. 적용 여부와 값을 확인하세요.",
    "duplicate": "동일한 규격의 비교 근거입니다. 한 항목으로만 검토합니다.",
    "conflict": "같은 대상의 다른 값과 충돌합니다. 원문을 확인해 조건을 명확히 하세요.",
}
EXTERNAL_ID = re.compile(
    r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+(?![A-Za-z0-9_-])"
)
RETIRED = re.compile(r"폐기|참고(?:용|본)?|구판|사용\s*중지|superseded", re.IGNORECASE)
CURRENT = re.compile(r"현행|현재\s*유효|current\b", re.IGNORECASE)
DRAFT = re.compile(r"초안|미승인|승인\s*전|draft\b", re.IGNORECASE)
DESIGN = re.compile(r"승인|확정\s*설계|approved\b", re.IGNORECASE)


def rejection_warning(entries, rows):
    known = {entry["evidence_id"] for entry in entries}
    if not rows:
        reason = "missing_row"
    elif any(
        isinstance(row, dict)
        and isinstance(row.get("evidence_id"), str)
        and row["evidence_id"] not in known
        for row in rows
    ):
        reason = "invalid_source"
    else:
        reason = "invalid_quote"
    return f"HOLD:{reason}:{MESSAGES[reason]}"


def mentioned(name, text):
    return bool(
        name
        and re.search(
            r"(?<![A-Za-z0-9_-])" + re.escape(name) + r"(?![A-Za-z0-9_-])", text
        )
    )


def resolve(text, entities):
    """Explicit object ID disambiguates a repeated label only if they agree."""
    ids = {e["entity_id"] for e in entities if mentioned(e["entity_id"], text)}
    labels = {e["entity_id"] for e in entities if mentioned(e["label"], text)}
    if any(token not in ids for token in EXTERNAL_ID.findall(text)):
        return None, "unknown_target"
    if ids and labels and not ids.issubset(labels):
        return None, "wrong_target"
    possible = ids or labels
    if len(possible) != 1:
        return None, "ambiguous_target" if possible else "unknown_target"
    return next(iter(possible)), ""


def metric_problem(req, source, focus):
    v = req["values"][0]
    key, text = v["key"], source["quote"]
    hits = provider.measurements(text)
    if key == "floor_height_m" or "층고" in focus:
        if "층고" not in text or provider.UNCERTAIN.search(text):
            return "missing_height"
        if len(hits) > 1 and v["state"] == "unknown":
            return "ambiguous_height"
        if key != "floor_height_m":
            return "wrong_metric"
    if provider.NEGATIVE.search(text) or provider.UNCERTAIN.search(text):
        return "uncertain"
    if key == "ordered_height_m":
        if not provider.is_order_height(source) or v["state"] != "known":
            return "wrong_role"
        return "" if text == req["text"] else "invalid_quote"
    if key not in {"min_width", "max_width", "width_m"} and re.search(r"폭|너비", text):
        return "wrong_metric"
    if "수고" in text and key != "height_m":
        return "wrong_metric"
    if key == "height_m" and re.search(r"최소|이상|최대|이하|초과|미만", text):
        return "wrong_limit"
    if "층고" in text and key != "floor_height_m":
        return "wrong_metric"
    if key in {
        "height_m",
        "floor_height_m",
        "min_width",
        "max_width",
        "width_m",
        "root_collar_diameter_m",
        "dbh_m",
        "pipe_depth",
    }:
        if not hits:
            return "missing_unit"
        if any(
            provider.unit_value(h[1].replace(",", ""), h[2].lower())[0] != "m"
            for h in hits
        ):
            return "non_length"
        if key in {"min_width", "max_width", "width_m"}:
            lower = bool(
                re.search(r"최소|이상|초과|≥|>|minimum|at least", text, re.IGNORECASE)
            )
            upper = bool(
                re.search(r"최대|이하|미만|≤|<|maximum|at most", text, re.IGNORECASE)
            )
            if lower != (key == "min_width") or upper != (key == "max_width"):
                return "wrong_limit"
    if v["state"] != "known":
        return "wrong_unit"
    if v["unit"] == "m" and v["value"] <= 0:
        return "wrong_unit"
    if req["text"] != text and (
        source["locator_type"] == "csv_row"
        or len(hits) != len(provider.measurements(req["text"]))
        or re.search(r"최소|최대|이상|이하|초과|미만", text.replace(req["text"], "", 1))
    ):
        return "invalid_quote"
    return ""


def role_problem(source, records, focus):
    text = source["quote"]
    order = provider.is_order_height(source)
    if re.search(
        r"발주\s*(?:수고|높이|규격).{0,10}(?:확인|조회|알려)", focus
    ) and not re.search(r"설계\s*수고", focus):
        return "" if order else "wrong_role"
    if re.search(r"승인|설계", focus) and re.search(r"수고|높이", focus):
        design = [e["quote"] for e in records if not provider.is_order_height(e)]
        if not any(DESIGN.search(t) and not DRAFT.search(t) for t in design):
            return (
                "unapproved" if any(DRAFT.search(t) for t in design) else "order_only"
            )
        if order or not DESIGN.search(text):
            return "wrong_role"
    if order:
        return "wrong_role"
    if DRAFT.search(text):
        return "unapproved"
    return ""


def revision_problem(source, records, focus):
    versions = {r["source_version_id"] for r in records}
    active = {
        r["source_version_id"]
        for r in records
        if CURRENT.search(r["quote"]) and not RETIRED.search(r["quote"])
    }
    if len(active) > 1:
        return "current_conflict"
    if active:
        if source["source_version_id"] not in active or RETIRED.search(source["quote"]):
            return "wrong_revision"
    elif RETIRED.search(source["quote"]):
        return "superseded"
    elif len(versions) > 1 and (
        "현행" in focus or any(re.search(r"\S판\s", r["quote"]) for r in records)
    ):
        return "revision_unknown"
    return ""


def classify(candidates, entries, entities, focus, warnings):
    focus = focus or ""
    index = {e["entity_id"]: e for e in entities}
    anchors = {e["evidence_id"]: e for e in entries}
    by_target = defaultdict(list)
    targets = {}
    for e in entries:
        if e["locator_type"] == "csv_cell":
            continue
        oid, reason = resolve(e["quote"], entities)
        targets[e["evidence_id"]] = (oid, reason)
        if oid:
            by_target[oid].append(e)
    requested, focus_issue = resolve(focus, entities)
    for c in candidates:
        req = c["requirement"]
        source = anchors[req["evidence_ids"][0]]
        oid, reason = targets.get(source["evidence_id"], (None, "invalid_quote"))
        record = source["quote"]
        design = bool(
            re.search("승인|설계|발주", focus) and re.search("수고|높이", focus)
        )
        if focus_issue and (EXTERNAL_ID.search(focus) or focus_issue == "wrong_target"):
            reason = focus_issue
        elif design and requested and requested != oid:
            reason = role_problem(source, by_target[requested], focus) or "wrong_target"
        elif oid and requested and requested != oid:
            reason = "wrong_target"
        if not reason:
            reason = role_problem(source, by_target[oid], focus)
        if not reason:
            related = [
                e
                for e in by_target[oid]
                if provider.is_order_height(e) == provider.is_order_height(source)
                and (e is source or req["topic"] in e["quote"])
            ]
            reason = revision_problem(source, related, focus)
        correction = {}
        if not reason:
            reason = metric_problem(req, source, focus)
            if not reason and any(
                q != provider.CONFLICT_QUESTION for q in c["clarification_questions"]
            ):
                reason = "uncertain"
            if req["target"] == "미확인":
                reason = "wrong_target"
            elif not reason and req["scope_entity_ids"] != [oid]:
                reason = "wrong_target"
                if (
                    not c["conflict_candidate_ids"]
                    and req["text"] == record
                    and mentioned(index[oid]["label"], record)
                ):
                    correction = {
                        "rebind_entity_id": oid,
                        "rebind_label": index[oid]["label"],
                    }
        if reason:
            req["scope_entity_ids"] = []
        c["grounding"] = dict(
            state="held" if reason else "ready",
            reason=reason,
            message=MESSAGES[reason] if reason else "원문과 장면 객체를 대조했습니다.",
            **correction,
        )

    # Exclude retained references from the current decision, but keep their original links.
    groups = defaultdict(list)
    for c in candidates:
        req = c["requirement"]
        if c["grounding"]["state"] == "ready":
            groups[(tuple(req["scope_entity_ids"]), req["values"][0]["key"])].append(c)
    for group in groups.values():
        if len(group) < 2:
            continue
        values = {
            (
                c["requirement"]["values"][0]["value"],
                c["requirement"]["values"][0]["unit"],
            )
            for c in group
        }
        equivalent = "병기" in focus or "동일 규격" in focus
        if len(values) == 1 and not equivalent:
            continue
        reason = (
            "duplicate"
            if len(values) == 1
            else "unit_conflict"
            if equivalent
            else "conflict"
        )
        for c in group[1:] if reason == "duplicate" else group:
            c["grounding"].update(
                state="reference" if reason == "duplicate" else "held",
                reason=reason,
                message=MESSAGES[reason],
            )
    ready = {
        c["requirement_candidate_id"]
        for c in candidates
        if c["grounding"]["state"] == "ready"
    }
    conflicting = {
        cid
        for c in candidates
        if c["requirement_candidate_id"] in ready
        for cid in c["conflict_candidate_ids"]
        if cid in ready
    }
    for c in candidates:
        if c["requirement_candidate_id"] in conflicting:
            c["grounding"].update(
                state="held", reason="conflict", message=MESSAGES["conflict"]
            )
    ready -= conflicting
    for c in candidates:
        gate = c["grounding"]
        if gate["state"] == "ready":
            if not ready.intersection(c["conflict_candidate_ids"]):
                c["clarification_questions"] = [
                    q
                    for q in c["clarification_questions"]
                    if q != provider.CONFLICT_QUESTION
                ]
                c["conflict_candidate_ids"] = []
        elif not ready:
            message = f"HOLD:{gate['reason']}:{gate['message']}"
            if message not in warnings:
                warnings.append(message)


def check_approval(candidate, requirement):
    gate = candidate.get("grounding")
    if not gate:
        return
    original = candidate["requirement"]
    if gate["state"] != "ready":
        if not gate.get("rebind_entity_id"):
            raise Problem(422, "REVIEW_HELD", gate["message"])
        original = {
            **original,
            "scope_entity_ids": [gate["rebind_entity_id"]],
            "target": gate["rebind_label"],
        }
    for field in (
        "text",
        "target",
        "topic",
        "scope_entity_ids",
        "values",
        "strength",
        "evidence_ids",
    ):
        if requirement.get(field) != original.get(field):
            raise Problem(
                422,
                "GROUNDING_MISMATCH",
                "검증한 대상·치수·원문과 다릅니다. 확인된 대상에 연결하거나 원문을 다시 검토하세요.",
            )
