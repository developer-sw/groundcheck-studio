"""Finish-to-start precedence on elapsed days; the results are schedule scenarios."""

from decimal import Decimal
from graphlib import CycleError, TopologicalSorter


def days(value):
    if not isinstance(value, str) or not value or len(value) > 25:
        return None
    whole, separator, fraction = value.partition(".")
    if (
        not whole.isascii()
        or not whole.isdigit()
        or len(whole) > 18
        or (len(whole) > 1 and whole.startswith("0"))
        or (separator and (not fraction.isascii() or not fraction.isdigit() or len(fraction) > 6))
    ):
        return None
    return Decimal(value)


def decimal_text(value):
    if value is None:
        return None
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def empty_timeline():
    return {"finish_days": None, "tasks": [], "critical_task_ids": [], "critical_edges": []}


def timeline(tasks, order, delays):
    duration = {k: days(task["duration_days"]) + delays.get(k, 0) for k, task in tasks.items()}
    starts, finishes = {}, {}
    successors = {k: [] for k in order}
    for k in order:
        predecessors = tasks[k]["predecessor_ids"]
        for parent in predecessors:
            successors[parent].append(k)
        starts[k] = max((finishes[parent] for parent in predecessors), default=Decimal(0))
        finishes[k] = starts[k] + duration[k]
    end = max(finishes.values())
    latest = {}
    for k in reversed(order):
        latest[k] = min((latest[child] for child in successors[k]), default=end) - duration[k]
    critical = {k for k in order if latest[k] == starts[k]}
    rows = [
        {
            "task_id": k,
            "predecessor_ids": tasks[k]["predecessor_ids"],
            "duration_days": decimal_text(duration[k]),
            "start_day": decimal_text(starts[k]),
            "finish_day": decimal_text(finishes[k]),
            "slack_days": decimal_text(latest[k] - starts[k]),
            "critical": k in critical,
            "provenance_id": tasks[k]["provenance_id"],
        }
        for k in order
    ]
    return {
        "finish_days": decimal_text(end),
        "tasks": rows,
        "critical_task_ids": [k for k in order if k in critical],
        "critical_edges": [
            {"from_task": k, "to_task": child}
            for k in order
            for child in successors[k]
            if k in critical and child in critical and finishes[k] == starts[child]
        ],
    }


def schedule_result(schedule, delays, comparison_reasons):
    missing = list(schedule.get("missing_inputs", []))
    assumptions = [
        "작업 기간은 일 단위이며 모든 선행 작업이 끝나면 즉시 시작한다. 작업 시작 기준은 0일이다.",
        "캘린더·납기·교대·인력 및 장비 가용성은 모델링되지 않았다. 종료 시점은 이 가정에서의 경과일이다.",
    ]
    result = {
        "baseline": empty_timeline(),
        "candidate": empty_timeline(),
        "finish_delta_days": None,
        "added_task_days": None,
        "missing_inputs": missing,
        "assumptions": assumptions,
    }
    source = schedule.get("tasks", [])
    if schedule.get("state") != "known" or not source or missing:
        if not missing:
            missing.append("검수된 작업·기간·선후행 공정표 필요")
        return result
    tasks = {t["task_id"]: t for t in source}
    if len(tasks) != len(source):
        missing.append("공정 입력에 중복 작업 ID가 있음")
        return result
    dependencies = {}
    for k, t in tasks.items():
        if days(t.get("duration_days")) is None or t.get("unit", "day") != "day":
            missing.append(f"{k} 작업의 검수된 일 단위 소요기간 필요")
        parents = t["predecessor_ids"]
        if len(parents) != len(set(parents)) or set(parents) - tasks.keys():
            missing.append(f"{k} 작업의 선행 ID 누락 또는 중복")
        dependencies[k] = parents
    if missing:
        return result
    try:
        order = list(TopologicalSorter(dependencies).static_order())
    except CycleError:
        missing.append("선후행 관계가 순환하여 일정 종료 시점을 계산할 수 없음")
        return result
    result["baseline"] = timeline(tasks, order, {})
    if delays is None or comparison_reasons:
        missing.extend(comparison_reasons or ["비교할 공정 시나리오 필요"])
        return result
    changes = {k: days(value) for k, value in delays.items()}
    if changes.keys() - tasks.keys() or None in changes.values():
        missing.append("기존 작업 ID와 0 이상인 일 단위 변경량 필요")
        return result
    result["candidate"] = timeline(tasks, order, changes)
    before = Decimal(result["baseline"]["finish_days"])
    after = Decimal(result["candidate"]["finish_days"])
    result.update(
        finish_delta_days=decimal_text(after - before),
        added_task_days=decimal_text(sum(changes.values(), Decimal(0))),
    )
    return result
