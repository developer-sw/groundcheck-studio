"""Compare an immutable procurement row to an explicitly approved, scoped dimension."""

import re
from decimal import Decimal

from .foundation_refs import References
from .import_review import stable
from .requirement_conflicts import infer_operator

SCALES = {"mm": Decimal(".001"), "cm": Decimal(".01"), "m": Decimal(1)}
OPERATORS = {
    "eq": lambda a, b: a == b,
    "gt": lambda a, b: a > b,
    "gte": lambda a, b: a >= b,
    "lt": lambda a, b: a < b,
    "lte": lambda a, b: a <= b,
}


def text_number(value):
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def decimal_value(raw):
    if raw is None or not re.fullmatch(r"[+-]?\d{1,30}(?:\.\d{1,16})?", str(raw)):
        return None
    return Decimal(str(raw))


def metric(key):
    return re.sub(r"_(?:mm|cm|m)$", "", key.removeprefix("min_").removeprefix("max_"))


class Sources:
    def __init__(self, db, project, graph, context, economic, record_ids):
        self.refs = References(
            db,
            project,
            context_id=graph["review_context_id"],
            manifest_id=graph["source_manifest_version_id"],
        )
        self.design = References(db, project, context_id=context["review_context_id"])
        self.requirements = {
            r["requirement_id"]: r
            for r in self.refs.doc("requirement_sets", context["requirement_set_version_id"])[
                "requirements"
            ]
            if r["status"] == "accepted"
        }
        self.procurement = {
            (r["item_ref"]["version_id"], self.refs.resolve(r["item_ref"])["row"]): r
            for r in economic["procurement"]
        }
        self.material_criteria = {}
        for record_id in record_ids:
            material = self.refs.doc("landscape_records", record_id)
            target = material["target"]
            if (
                material["review_context_id"] == graph["review_context_id"]
                and target["kind"] == "scene_entity"
            ):
                rid = material["attributes"].get("criterion_requirement_id")
                if rid:
                    self.material_criteria.setdefault(target["id"], set()).add(rid)

    def pin(self, eid, *, design=False):
        refs = self.design if design else self.refs
        anchor = refs.doc("evidence", eid)
        source = refs.source(anchor["source_version_id"])
        return {
            "source_version_id": source["source_version_id"],
            "source_sha256": source["sha256"],
            "evidence_id": eid,
        }

    def row(self, target):
        pin = self.pin(target["id"])
        self.refs.resolve(target)
        n, data = self.refs.csv_row(pin)
        return pin, n, data

    def canonical_row_target(self, target):
        # A row and any of its cells refer to one economic or quantity item.
        # Preserve the reviewed edge endpoints in the path, but group the result
        # under the input version's actual item_ref (or the immutable row).
        n = self.refs.resolve(target)["row"]
        purchase = self.procurement.get((target["version_id"], n))
        if target["kind"] == "procurement_item" and purchase:
            return purchase["item_ref"]
        anchor = self.refs.doc("evidence", target["id"])
        return {**target, "id": stable(anchor["import_result_id"], "anchor", f"R{n}")}

    def cell_pin(self, row_pin, n, row, field):
        anchor = self.refs.pin(row_pin)
        eid = stable(anchor["import_result_id"], "anchor", f"R{n}C{list(row).index(field) + 1}")
        cell = self.pin(eid)
        if cell["source_version_id"] != row_pin["source_version_id"]:
            raise ValueError("Cell and row source versions differ")
        return cell

    def scoped(self, eid, ids):
        return [
            req
            for rid in sorted(set(ids) | self.material_criteria.get(eid, set()))
            if (req := self.requirements.get(rid)) and eid in req["scope_entity_ids"]
        ]

    def order(self, eid, target, field, requirement_ids):
        pin, n, row = self.row(target)
        item = self.procurement.get((target["version_id"], n))
        observation = {
            "status": "missing",
            "target_label": row.get("procurement_item_id") or target["id"],
            "evidence": [pin],
            "criterion_field": field,
            "quantity": None,
            "quantity_unit": None,
            "reason": "이 발주 행의 적용 대상과 업무 기준의 검수 이력을 확인해야 합니다.",
            "next_action": "객체 ID·발주 단계·승인 원문과 측정 단위를 확인하세요.",
        }
        if not item or item["stage"] == "unknown" or row.get("entity_id") != eid:
            return observation
        source = self.refs.provenance(item["provenance_id"])["source"]
        cited = self.refs.csv_row(source)
        if source["source_version_id"] != pin["source_version_id"] or not cited or cited[0] != n:
            return observation
        qty = decimal_value(row.get("quantity"))
        if qty is not None and qty >= 0 and row.get("unit"):
            observation.update(quantity=text_number(qty), quantity_unit=row["unit"])
        name = metric(field)
        cols = [(k, u) for k in row for u in SCALES if k == f"ordered_{name}_{u}"]
        if len(cols) != 1:
            observation["reason"] = "비교할 발주 규격 열 또는 측정 단위가 명확하지 않습니다."
            return observation
        column, order_unit = cols[0]
        raw = decimal_value(row[column])
        if raw is None or raw < 0:
            observation["reason"] = "발주 원문의 수치가 누락되었거나 해석되지 않았습니다."
            return observation
        actual = raw * SCALES[order_unit]
        observation.update(observed=text_number(actual), unit="m")
        cell = self.cell_pin(pin, n, row, column)
        observation["evidence"] = [cell, pin]
        criteria = []
        for req in self.scoped(eid, requirement_ids):
            if req["strength"] != "hard":
                continue
            for value in req["values"]:
                if metric(value["key"]) != name:
                    continue
                op = value.get("operator") or infer_operator(value["key"], req["text"])
                amount = decimal_value(value["value"])
                citations = value["evidence_ids"] or req["evidence_ids"]
                if (
                    op not in OPERATORS
                    or value["state"] != "known"
                    or value["unit"] not in SCALES
                    or amount is None
                    or not citations
                ):
                    observation["reason"] = "승인 기준의 단위·값·근거를 확인해야 합니다."
                    return observation
                criteria.append(
                    (
                        op,
                        amount * SCALES[value["unit"]],
                        [self.pin(id_, design=True) for id_ in citations],
                    )
                )
        if not criteria:
            observation["reason"] = "이 부재에 적용하도록 검수한 필수 규격·원문이 없습니다."
            return observation
        bounds = {(op, amount) for op, amount, _ in criteria}
        observation["evidence"] = [p for _, _, pins in criteria for p in pins] + [cell, pin]
        if len(bounds) != 1:
            observation["reason"] = (
                "복수의 승인 비교 기준을 단일 발주 규격에 적용할 수 있는지 검토해야 합니다."
            )
            return observation
        op, expected = bounds.pop()
        passed = OPERATORS[op](actual, expected)
        observation.update(
            status="match" if passed else "mismatch",
            criterion_operator=op,
            expected=text_number(expected),
            difference=text_number(actual - expected),
            reason="승인된 부재 규격과 발주 원문의 해당 열을 동일 단위로 대조했습니다.",
            next_action="검토 결과를 확인하세요."
            if passed
            else "승인 근거와 발주 행을 확인하고 조치 대상을 검토하세요.",
        )
        return observation
