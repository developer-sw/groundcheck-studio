"""Project a reviewed CAD source into existing scene types, keeping sheet evidence separate."""

import json
import math
import re
from collections import defaultdict

from psycopg.types.json import Jsonb

from . import editing
from .store import Problem

BUILDING_TEXT = {"building_number", "building_floor"}
CLOSE_GAP = "building_close_gap"
HOLD_GAP = "building_hold_gap"
CLOSURE_RULES = {CLOSE_GAP, HOLD_GAP}
NON_SPATIAL = {"annotation", "legend", "schedule"} | BUILDING_TEXT
CAD_CLASSES = {"shrub", "herbaceous", "background", "unclassified"} | NON_SPATIAL | CLOSURE_RULES


def validate_profile(body):
    selectors = set()
    closures = set()
    outlines = {e["source_path"] for e in body["entries"] if e["target_field"] == "building"}
    for entry in body["entries"]:
        selector = entry.get("cad_selector", {})
        if entry["target_field"] in CLOSURE_RULES:
            handle = selector.get("handle")
            if (
                not body.get("source_version_id")
                or entry["source_path"] not in outlines
                or set(selector) != {"handle"}
                or not handle or not handle.strip()
                or handle in closures
                or entry.get("catalog_item_id")
                or entry.get("cad_evidence_keys")
                or entry.get("source_unit") is not None
                or entry.get("target_unit") is not None
            ):
                raise Problem(
                    422, "INVALID_MAPPING",
                    "Bind each endpoint repair to one source version, building layer and handle.",
                )
            closures.add(handle)
            continue
        if entry["target_field"] in BUILDING_TEXT and (
            selector or entry.get("catalog_item_id") or entry.get("cad_evidence_keys")
        ):
            raise Problem(
                422, "INVALID_MAPPING", "Choose a whole text layer for building labels."
            )
        identity = (entry["source_path"], tuple(sorted(selector.items())))
        if (
            identity in selectors
            or entry["target_field"] not in editing.SHAPES.keys() | CAD_CLASSES
        ):
            raise Problem(
                422, "INVALID_MAPPING", "Each CAD selector needs one reviewed target."
            )
        if entry.get("cad_evidence_keys") and not selector.get("handle"):
            raise Problem(
                422,
                "INVALID_MAPPING",
                "Bind annotation evidence to a specific source object.",
            )
        selectors.add(identity)
    keys = set()
    for row in body.get("cad_schedule_rows", []):
        cells = [row["symbol_key"], row["actual_key"], row["recognized_key"]]
        if row.get("specification_key") in cells:
            raise Problem(
                422,
                "INVALID_SCHEDULE_ROW",
                "Select a separate original specification cell.",
            )
        if len(set(cells)) != len(cells) or keys.intersection(cells):
            raise Problem(
                422,
                "INVALID_SCHEDULE_ROW",
                "Each schedule row needs distinct source cells.",
            )
        keys.update(cells)


def index_rules(profile):
    rules = defaultdict(list)
    for entry in profile.get("entries", []):
        # A repair request supplements the original classification. It cannot
        # turn an unrelated line or reference into a building by itself.
        if entry["target_field"] in CLOSURE_RULES:
            continue
        rules[entry["source_path"]].append(entry)
    return rules


def classify(item, rules):
    attrs = item["attributes"]
    if attrs.get("space") != "model" or attrs.get("cad_role") in {"xref", "annotation"}:
        return None, None, {}, None
    observed = {
        "block_name": attrs.get("block_name"),
        "entity_type": attrs["entity_type"],
        "handle": item["key"],
    }
    matches = []
    for entry in rules.get(item["layer"], []):
        selector = entry.get("cad_selector", {})
        if all(observed[k] == v for k, v in selector.items()):
            matches.append((("handle" in selector, len(selector)), entry))
    best = max((rank for rank, _ in matches), default=None)
    choices = [entry for rank, entry in matches if rank == best]
    if len(choices) > 1:
        return None, None, {}, "CAD_AMBIGUOUS_MAPPING"
    selected = choices[0] if choices else {}
    target = selected.get("target_field", "unclassified")
    kind = target
    if target in NON_SPATIAL:
        kind = None
    elif target in {"shrub", "herbaceous"}:
        kind = (
            "planting_area"
            if (item.get("geometry") or {}).get("type") == "polygon"
            else "reference_proxy"
        )
    elif target in {"background", "unclassified"}:
        kind = "reference_proxy"
    return kind, target, selected, None


def instance(item, sid, matrix, semantic):
    attrs = item["attributes"]
    if attrs.get("cad_role") != "instance" or not attrs.get("definition_id"):
        return {}
    # The native block matrix uses row vectors. Compose its XY coefficients with
    # the reviewed planar transform. Place relative to the editable entity anchor.
    t = attrs["transform"]
    x, y = item["geometry"]["coordinates"]
    a, b, _, d, e, *_ = matrix
    offset = [
        a * t[0] + b * t[1],
        a * t[4] + b * t[5],
        a * (t[12] - x) + b * (t[13] - y),
        d * t[0] + e * t[1],
        d * t[4] + e * t[5],
        d * (t[12] - x) + e * (t[13] - y),
    ]
    return {
        "cad_instance": {
            "source_version_id": sid,
            **(
                {"reader_version": attrs["reader_version"]}
                if "reader_version" in attrs
                else {}
            ),
            "definition_id": attrs["definition_id"],
            "insert_handle": attrs["handle"],
            "transform": t,
            "metres_per_unit": math.hypot(a, d),
            "display_transform": offset,
            "semantic_class": semantic,
            "block_name": attrs["block_name"],
        }
    }


def topology_issues(db, items):
    # Bound a database roundtrip to a chunk; invalid source geometry remains
    # addressable as evidence even when the editable candidate is withheld.
    issues = {}
    shapes = [
        i for i in items if i.get("geometry") and i["geometry"]["type"] != "point"
    ]
    for start in range(0, len(shapes), 100):
        batch = [
            {"key": i["key"], "geo": json.loads(editing.geometry_json(i["geometry"]))}
            for i in shapes[start : start + 100]
        ]
        for r in db.execute(
            """
            WITH shapes AS (SELECT key, ST_GeomFromGeoJSON(geo) AS g
              FROM jsonb_to_recordset(%s) AS t(key text, geo jsonb))
            SELECT key, CASE WHEN NOT ST_IsValid(g) THEN ST_IsValidReason(g)
                        ELSE 'non-simple or zero-length line' END AS reason
              FROM shapes WHERE NOT ST_IsValid(g) OR ST_IsEmpty(g)
                OR (GeometryType(g)='LINESTRING' AND (NOT ST_IsSimple(g) OR ST_Length(g)=0))
        """,
            (Jsonb(batch),),
        ):
            issues[r["key"]] = r["reason"]
    return issues


def schedule(rows, items, evidence_id):
    by_key = {i["key"]: i for i in items}

    def count(cell):
        value = (cell["quote"] or "").strip()
        if not re.fullmatch(r"(?:[0-9]{1,9}|[0-9]{1,3}(?:,[0-9]{3}){1,2})", value):
            raise ValueError
        return int(value.replace(",", ""))

    result = []
    for row in rows:
        try:
            symbol, actual, recognized = [
                by_key[row[k]] for k in ("symbol_key", "actual_key", "recognized_key")
            ]
            attrs = symbol["attributes"]
            linked = [actual, recognized]
            if "specification_key" in row:
                linked.append(by_key[row["specification_key"]])
            if (
                attrs.get("cad_role") != "instance"
                or not attrs.get("block_name")
                or any(
                    c["attributes"].get("layout") != attrs.get("layout")
                    or not c["quote"]
                    for c in linked
                )
            ):
                raise ValueError
            record = {
                "block_name": attrs["block_name"],
                "symbol_evidence_id": evidence_id(symbol),
                "actual_evidence_id": evidence_id(actual),
                "recognized_evidence_id": evidence_id(recognized),
                "actual_count": count(actual),
                "recognized_count": count(recognized),
            }
            if "specification_key" in row:
                record["specification_evidence_id"] = evidence_id(linked[-1])
        except (KeyError, ValueError):
            raise Problem(
                422,
                "INVALID_SCHEDULE_ROW",
                "Check the symbol, layout and original numeric text cells.",
            ) from None
        result.append(record)
    return result
