"""Versioned source attestations, landscape facts and economic inputs."""

from decimal import Decimal, InvalidOperation, localcontext

from .foundation_refs import References, document, invalid, no_cycles, now, save_version
from .store import checked


def provenance_version(db, p, value):
    return save_version(
        db,
        p,
        "data_provenance_versions",
        "DataProvenance",
        "provenance_id",
        value,
        parent_id=value["parent_provenance_id"],
        source_id=value["source"]["source_version_id"],
        evidence_id=value["source"]["evidence_id"],
        review_status=value["review_status"],
    )


def create_provenance(db, p, actor, body):
    checked("CreateDataProvenance", body)
    refs = References(db, p)
    refs.pin(body["source"])
    start, end = body["valid_from"], body["valid_until"]
    if start and end and start > end:
        invalid("INVALID_VALIDITY", "The effective period ends before its start.")
    if body["data_class"] == "public_reference" and not body["origin_url"]:
        invalid("ORIGIN_REQUIRED", "Public references require the original publication URL.")
    source = refs.source(body["source"]["source_version_id"])
    if source["synthetic"] and body["data_class"] in ("public_reference", "authorized_project"):
        invalid(
            "SOURCE_CLASS_MISMATCH",
            "A synthetic original cannot be attested as a real project or public record.",
        )
    value = {
        **body,
        "parent_provenance_id": None,
        "review_status": "candidate",
        "reviewer": None,
        "reviewed_at": None,
    }
    return provenance_version(db, p, value)


def review_provenance(db, p, actor, provenance_id, body):
    checked("ReviewDataProvenance", body)
    previous = document(db, p, "data_provenance_versions", provenance_id)
    value = {k: v for k, v in previous.items() if k not in ("project_id", "sha256")}
    References(db, p).pin(value["source"])
    value.update(
        provenance_id=body["provenance_id"],
        parent_provenance_id=provenance_id,
        review_status=body["review_status"],
        reviewer=actor,
        reviewed_at=now(),
    )
    return provenance_version(db, p, value)


MATERIAL_KINDS = {
    "tree": {"tree", "shrub"},
    "support": {"facility", "material", "reference_proxy"},
    "facility": {"facility", "building", "reference_proxy"},
    "paving": {"path", "material", "zone"},
    "utility": {"utility", "material", "reference_proxy"},
    "planting_space": {"planting_area", "zone", "lawn", "material"},
}


def create_material(db, p, actor, body):
    checked("CreateLandscapeRecord", body)
    refs = References(db, p, context_id=body["review_context_id"])
    for provenance in body["provenance_ids"]:
        refs.provenance(provenance)
    target = body["target"]
    entity = refs.resolve(target)
    attrs = body["attributes"]
    kind = attrs["kind"]
    if target["kind"] != "document_row" and (
        target["kind"] not in ("scene_entity", "catalog_item")
        or entity["kind"] not in MATERIAL_KINDS[kind]
    ):
        invalid(
            "LANDSCAPE_TYPE_MISMATCH",
            "The target and the registered landscape attribute type must agree.",
        )
    if ref := attrs.get("quantity_source_ref"):
        refs.resolve(ref)
    if price := attrs.get("price_provenance_id"):
        refs.provenance(price)
    tree = attrs.get("linked_tree_entity_id")
    if tree and refs.local("scene_entity", tree)["kind"] != "tree":
        invalid("INVALID_TREE_REFERENCE", "Select the supported tree in this scene.")
    requirement = attrs.get("criterion_requirement_id")
    if requirement and refs.local("requirement", requirement)["status"] != "accepted":
        invalid("UNAPPROVED_CRITERION", "The support criterion must be an approved requirement.")
    return save_version(
        db,
        p,
        "landscape_records",
        "LandscapeRecord",
        "record_id",
        body,
        context_id=body["review_context_id"],
    )


def check_cost_source(refs, line, scope):
    provenance = refs.provenance(line["provenance_id"])
    if (
        not line["included_scope"].strip()
        or line["scope"] != scope
        or provenance["scope"] not in (scope, line["included_scope"])
    ):
        invalid(
            "COST_SCOPE_MISMATCH",
            "Economic scope, rate applicability and included costs must agree.",
        )
    date = line["as_of"]
    if date and (
        (provenance["valid_from"] and date < provenance["valid_from"])
        or (provenance["valid_until"] and date > provenance["valid_until"])
    ):
        invalid("RATE_DATE_MISMATCH", "The rate is outside the source's effective period.")
    if line["state"] == "known" and provenance["data_class"] == "test_assumption":
        invalid(
            "COST_STATE_MISMATCH",
            "Amounts from test assumptions must be marked assumed or unknown.",
        )
    cited = refs.csv_row(provenance["source"])
    if cited:
        _, row = cited
        if line["unit_price"] is not None:
            denominator = row.get("price_unit", row.get("unit"))
            if (
                not row.get("unit_price")
                or line["price_unit"] != denominator
                or line["currency"] != row.get("currency")
            ):
                invalid(
                    "COST_EVIDENCE_MISMATCH",
                    "The selected CSV row lacks a matching rate, currency or unit.",
                )
            try:
                quoted_price = Decimal(row["unit_price"])
            except InvalidOperation:
                invalid("INVALID_SOURCE_DECIMAL", "The cited unit price is not a decimal.")
            if quoted_price != Decimal(line["unit_price"]) or (
                row.get("as_of") and row["as_of"] != date
            ):
                invalid(
                    "COST_EVIDENCE_MISMATCH", "The unit price or date differs from the cited rate."
                )
        # A project cost ledger has line and inclusion identifiers. Match the
        # complete cited record; a different row in the same file is not sufficient.
        if {"line_id", "category", "inclusion_key"} <= row.keys():
            for field in (
                "line_id",
                "category",
                "inclusion_key",
                "unit",
                "currency",
                "as_of",
                "recovers_line_id",
            ):
                if field in row and (row[field] or None) != line[field]:
                    invalid(
                        "COST_EVIDENCE_MISMATCH", f"The cited cost row has a different {field}."
                    )
            included = row.get("included_scope", row.get("scope"))
            if included is not None and included != line["included_scope"]:
                invalid(
                    "COST_EVIDENCE_MISMATCH", "The included cost scope differs from its source."
                )
            for field in ("quantity", "unit_price"):
                if field in row:
                    try:
                        original = Decimal(row[field]) if row[field] else None
                    except InvalidOperation:
                        invalid(
                            "INVALID_SOURCE_DECIMAL",
                            "The cited row has an unreadable numeric value.",
                        )
                    supplied = Decimal(line[field]) if line[field] is not None else None
                    if original != supplied:
                        invalid(
                            "COST_EVIDENCE_MISMATCH", f"The cited cost row has a different {field}."
                        )
    return provenance["source"]


def validate_costs(refs, body):
    lines = {line["line_id"]: line for line in body["cost_lines"]}
    keys = {line["inclusion_key"].strip() for line in body["cost_lines"]}
    if len(lines) != len(body["cost_lines"]) or len(keys) != len(lines):
        invalid("DUPLICATE_COST", "Cost IDs and inclusion keys must be unique in this snapshot.")
    currencies = {line["currency"] for line in lines.values()}
    if len(currencies) > 1:
        invalid("CURRENCY_MISMATCH", "Register a separate snapshot for a different currency.")
    recoveries = set()
    charges = set()
    for line in lines.values():
        pin = check_cost_source(refs, line, body["scope"])
        charge = (
            pin["source_version_id"],
            pin["evidence_id"],
            line["category"],
            line["included_scope"].strip(),
            line["unit"],
            line["as_of"],
            *(
                Decimal(line[k]) if line[k] is not None else None
                for k in ("quantity", "unit_price")
            ),
        )
        if charge in charges:
            invalid("DUPLICATE_COST", "This source charge is already included in the snapshot.")
        charges.add(charge)
        if line["unit"] != line["price_unit"] or (
            line["category"] == "review_hours" and line["unit"] != "h"
        ):
            invalid(
                "COST_UNIT_MISMATCH",
                "Quantity and rate denominator must agree; review effort uses hours.",
            )
        missing = line["quantity"] is None or line["unit_price"] is None or line["as_of"] is None
        if (line["state"] == "unknown") != missing:
            invalid("COST_STATE_MISMATCH", "Missing quantity, rate or date must remain unknown.")
        target = line["recovers_line_id"]
        if line["category"] != "recovery":
            if target is not None:
                invalid("INVALID_RECOVERY", "Only recovery lines may offset an original order.")
            continue
        original = lines.get(target)
        if (
            not original
            or original["category"] != "wrong_order"
            or target in recoveries
            or original["scope"] != line["scope"]
            or original["unit"] != line["unit"]
        ):
            invalid(
                "INVALID_RECOVERY", "A recovery must reference one same-scope original order, once."
            )
        recoveries.add(target)
        if line["state"] != "unknown" and original["state"] != "unknown":
            with localcontext() as precision:
                precision.prec = 60
                if Decimal(line["quantity"]) * Decimal(line["unit_price"]) > (
                    Decimal(original["quantity"]) * Decimal(original["unit_price"])
                ):
                    invalid("EXCESS_RECOVERY", "Recovery exceeds the pinned original order amount.")


def validate_schedule(refs, schedule):
    tasks = schedule["tasks"]
    if schedule["state"] == "unknown":
        if not schedule["missing_inputs"]:
            invalid("MISSING_SCHEDULE_REASON", "Identify the missing schedule inputs.")
    elif not tasks or schedule["missing_inputs"]:
        invalid("INCOMPLETE_SCHEDULE", "A known schedule needs tasks and complete source inputs.")
    dependencies = {task["task_id"]: task["predecessor_ids"] for task in tasks}
    if len(tasks) != len(dependencies):
        invalid("DUPLICATE_SCHEDULE_TASK", "Each schedule task must have a unique ID.")
    for task in tasks:
        refs.provenance(task["provenance_id"])
        if set(task["predecessor_ids"]) - dependencies.keys():
            invalid("MISSING_PREDECESSOR", "A predecessor is absent from this schedule snapshot.")
    no_cycles(dependencies, "SCHEDULE_CYCLE")


def create_economic(db, p, actor, body):
    checked("CreateEconomicInput", body)
    refs = References(db, p, manifest_id=body["source_manifest_version_id"])
    validate_costs(refs, body)
    items = set()
    for item in body["procurement"]:
        ref = item["item_ref"]
        if ref["kind"] != "procurement_item":
            invalid(
                "INVALID_PROCUREMENT_ITEM", "Select a procurement row in the pinned order document."
            )
        original = refs.resolve(ref)
        item_key = (ref["version_id"], original["procurement_item_id"])
        if item_key in items:
            invalid("INVALID_PROCUREMENT_ITEM", "Each procurement item must be registered once.")
        items.add(item_key)
        provenance = refs.provenance(item["provenance_id"])
        pin = provenance["source"]
        cited = refs.csv_row(pin)
        if (
            pin["source_version_id"] != ref["version_id"]
            or not cited
            or cited[0] != original["row"]
            or provenance["scope"] != body["scope"]
        ):
            invalid(
                "PROCUREMENT_EVIDENCE_MISMATCH",
                "The status must cite this order row, version and scope.",
            )
        if "stage" in cited[1] and (cited[1]["stage"] or "unknown") != item["stage"]:
            invalid(
                "PROCUREMENT_EVIDENCE_MISMATCH",
                "The registered stage differs from the cited order row.",
            )
    validate_schedule(refs, body["schedule"])
    return save_version(
        db,
        p,
        "economic_input_versions",
        "EconomicInputVersion",
        "input_version_id",
        body,
        manifest_id=body["source_manifest_version_id"],
    )
