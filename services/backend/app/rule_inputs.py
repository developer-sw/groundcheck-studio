"""Validate the specific objects and thresholds selected by a pinned review context."""

from .requirement_conflicts import LOWER, constraints, pair, permits
from .store import Problem


def linked_objects(rule):
    ids = set(rule.get("scope_entity_ids", []))
    ids.update(
        p["value"]
        for p in rule["parameters"]
        if p["key"] in ("zone_entity_id", "absence_zone_id")
        and p["state"] != "unknown"
        and isinstance(p["value"], str)
    )
    return ids


def quantity_policy(pack):
    policy = pack.get(
        "quantity_policy",
        {
            "path_area_method": "design_width",
            "excluded_entity_ids": [],
            "exclusion_reason": None,
        },
    )
    if policy["excluded_entity_ids"] and not (policy["exclusion_reason"] or "").strip():
        raise Problem(
            422,
            "EXCLUSION_REASON_REQUIRED",
            "Record the reason for excluding objects from quantities.",
        )
    return policy


def compatible_pack(pack, entities, catalog):
    if set(quantity_policy(pack)["excluded_entity_ids"]) - entities.keys():
        raise Problem(
            422,
            "CROSS_PROJECT_REFERENCE",
            "Quantity exclusions must refer to objects in the pinned scene.",
        )
    for rule in pack["rules"]:
        if linked_objects(rule) - entities.keys():
            raise Problem(
                422,
                "CROSS_PROJECT_REFERENCE",
                "A rule refers to an object absent from the pinned scene.",
            )
        for param in rule["parameters"]:
            if (
                param["key"] == "catalog_item_id"
                and param["state"] != "unknown"
                and param["value"] not in catalog
            ):
                raise Problem(
                    422,
                    "INVALID_CATALOG_REFERENCE",
                    "The rule refers to an item absent from the pinned catalog.",
                )


def compatible_thresholds(requirement, rule, *, reviewed):
    # A stricter project rule can enforce an accepted floor or ceiling. An
    # opposite bound is an additional limit and must leave a nonempty interval.
    accepted = constraints(requirement)
    declared = constraints({"values": rule["parameters"], "text": ""})
    if reviewed:
        # A human-published requirement and an independently versioned spatial rule
        # are both evaluated. Two different lower bounds can hold simultaneously.
        if (
            requirement["strength"] == "hard"
            and rule["enforcement"] == "hard"
            and requirement["scope_entity_ids"]
        ):
            for expected in accepted:
                for actual in declared:
                    issue = pair(expected, actual)
                    if issue and issue.kind == "incompatible":
                        raise Problem(422, "REQUIREMENT_RULE_MISMATCH", issue.reason)
        return
    required = {p["key"]: p for p in requirement["values"] if p["state"] != "unknown"}
    for param in rule["parameters"]:
        old = required.get(param["key"])
        if not old:
            continue
        same_dimension = old["unit"] == param["unit"] or {
            old["unit"],
            param["unit"],
        } <= {"m", "mm"}
        if not same_dimension or (
            (
                type(old["value"]) not in (int, float)
                or type(param["value"]) not in (int, float)
            )
            and (param["value"], param["unit"]) != (old["value"], old["unit"])
        ):
            raise Problem(
                422,
                "REQUIREMENT_RULE_MISMATCH",
                "The typed rule parameter and requirement do not agree.",
            )
    for expected in accepted:
        for actual in declared:
            if (expected.metric, expected.unit) != (actual.metric, actual.unit):
                continue
            if expected.operator == "eq":
                compatible = permits(actual, expected.value)
            elif actual.operator == "eq":
                compatible = permits(expected, actual.value)
            elif (expected.operator in LOWER) == (actual.operator in LOWER):
                if actual.value == expected.value:
                    compatible = (
                        expected.operator not in ("gt", "lt")
                        or actual.operator == expected.operator
                    )
                else:
                    compatible = permits(expected, actual.value)
            else:
                compatible = pair(expected, actual) is None
            if not compatible:
                raise Problem(
                    422,
                    "REQUIREMENT_RULE_MISMATCH",
                    "The rule threshold is incompatible with the approved requirement.",
                )
