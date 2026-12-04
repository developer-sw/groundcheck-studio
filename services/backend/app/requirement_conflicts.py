"""Compare reviewed constraints in canonical units without changing saved requirements."""

import math
import re
import unicodedata
from decimal import Decimal
from itertools import combinations
from typing import NamedTuple


class Constraint(NamedTuple):
    metric: str
    operator: str
    value: Decimal
    unit: str


class Conflict(NamedTuple):
    kind: str
    reason: str


LOWER = {"gte", "gt"}
SYMBOL = {"gte": "≥", "gt": ">", "lte": "≤", "lt": "<", "eq": "="}
ACTIONS = {
    "보존": "유지",
    "존치": "유지",
    "유지": "유지",
    "keep": "유지",
    "retain": "유지",
    "보전": "유지",
    "제거": "삭제",
    "삭제": "삭제",
    "철거": "삭제",
    "remove": "삭제",
    "delete": "삭제",
}
ACTION_WORD = re.compile(
    r"(?<![가-힣a-z])(" + "|".join(ACTIONS) + r")(?=$|[^가-힣a-z]|한다|해야|하는|할|하도록|하기)"
)
UNCERTAIN_ACTION = re.compile(
    r"하지\s*(?:않|말)|않는다|제외|금지|불가|여부|보류|검토|미정|미확인|\b(?:not|never|whether)\b",
    re.IGNORECASE,
)


def norm(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def infer_operator(key, text=""):
    """Give explicit reviewed operators priority at the caller; legacy min/max keys remain usable."""
    if key.startswith("min_"):
        return (
            "gt" if re.search(r"초과|(?<![=])>(?!=)|greater than|more than", text, re.IGNORECASE) else "gte"
        )
    if key.startswith("max_"):
        return "lt" if re.search(r"미만|(?<![=])<(?!=)|less than", text, re.IGNORECASE) else "lte"
    return "eq"


def constraints(req):
    out = []
    for item in req["values"]:
        if (
            item["state"] == "unknown"
            or type(item["value"]) not in (int, float)
            or not item["unit"]
        ):
            continue
        amount = Decimal(str(item["value"]))
        if not amount.is_finite():
            continue
        key, unit = item["key"], item["unit"]
        metric = key.removeprefix("min_").removeprefix("max_")
        for suffix in ("_m", "_mm") if unit in {"m", "mm"} else ():
            if metric.endswith(suffix):
                metric = metric.removesuffix(suffix)
                break
        if unit == "mm":
            unit, amount = "m", amount / 1000
        out.append(
            Constraint(
                metric, item.get("operator") or infer_operator(key, req["text"]), amount, unit
            )
        )
    return tuple(out)


def action(req):
    topic = norm(req.get("topic"))
    text = norm(req["text"])
    if UNCERTAIN_ACTION.search(text):
        return None
    # Read the reviewed sentence first, including immutable pre-topic seed documents.
    actions = {ACTIONS[word] for word in ACTION_WORD.findall(text)}
    if len(actions) == 1:
        return actions.pop()
    if actions:
        return None
    if topic in ACTIONS:
        return ACTIONS[topic]
    if any(
        v["key"] == "retained_tree_count"
        and v["state"] == "known"
        and type(v["value"]) in (float, int)
        and v["value"] > 0
        for v in req["values"]
    ):
        return "유지"
    return None


def same_target(a, b):
    left, right = norm(a.get("target")), norm(b.get("target"))
    scopes_a, scopes_b = set(a["scope_entity_ids"]), set(b["scope_entity_ids"])
    if scopes_a and scopes_b:
        return not scopes_a.isdisjoint(scopes_b)
    if "미확인" in (left, right):
        return False
    # A missing scope covers the named target. Legacy accepted requirements
    # may lack a target label altogether; their declared metric still applies.
    return not left or not right or left == right


def permits(condition, value):
    op = condition.operator
    if op == "gt":
        return value > condition.value
    if op == "gte":
        return value >= condition.value
    if op == "lt":
        return value < condition.value
    if op == "lte":
        return value <= condition.value
    return value == condition.value


def pair(a, b):
    if (a.metric, a.unit) != (b.metric, b.unit) or a == b:
        return None
    as_text = f"{a.metric} {SYMBOL[a.operator]} {a.value:f} {a.unit}, {SYMBOL[b.operator]} {b.value:f} {b.unit}"
    if a.operator == "eq" or b.operator == "eq":
        fixed, bound = (a, b) if a.operator == "eq" else (b, a)
        incompatible = not permits(bound, fixed.value)
    elif (a.operator in LOWER) == (b.operator in LOWER):
        return Conflict(
            "version_choice", f"{as_text} · 같은 방향의 기준이 달라 채택할 값을 선택해야 합니다."
        )
    else:
        low, high = (a, b) if a.operator in LOWER else (b, a)
        incompatible = low.value > high.value or (
            low.value == high.value and (low.operator == "gt" or high.operator == "lt")
        )
        if not incompatible and low.unit == "count":
            first = math.ceil(low.value) if low.operator == "gte" else math.floor(low.value) + 1
            incompatible = not permits(high, first)
    if incompatible:
        return Conflict("incompatible", f"{as_text} · 두 조건을 모두 만족하는 값이 없습니다.")
    return None


def internal(req):
    """A single edited requirement may itself contain both ends of a range."""
    for a, b in combinations(constraints(req), 2):
        if issue := pair(a, b):
            return issue
    return None


def compare(left, right):
    if left["requirement_id"] == right["requirement_id"]:
        return Conflict("duplicate", "이미 포함된 요구입니다.")
    if not same_target(left, right):
        return None
    x, y = action(left), action(right)
    if x and y and x != y:
        return Conflict(
            "incompatible", "같은 대상과 적용 범위에 유지와 삭제를 동시에 적용할 수 없습니다."
        )
    a, b = constraints(left), constraints(right)
    choice = None
    for v in a:
        for w in b:
            issue = pair(v, w)
            if issue and issue.kind == "incompatible":
                return issue
            if issue:
                choice = issue
    if choice:
        return choice
    fully_measured = a and len(a) == len(left["values"]) and len(b) == len(right["values"])
    if (
        (fully_measured or x and norm(left["text"]) == norm(right["text"]))
        and set(a) == set(b)
        and x == y
        and left["strength"] == right["strength"]
        and (set(left["scope_entity_ids"]) == set(right["scope_entity_ids"]))
    ):
        return Conflict("duplicate", "같은 대상과 적용 범위에 같은 조건이 있습니다.")
    return None
