"""Quantity takeoff from immutable PostGIS geometry in the local metre frame."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from math import isfinite


def dimensions(db, project, revision, excluded):
    return {
        row["entity_id"]: row
        for row in db.execute(
            """SELECT e.entity_id, ST_Length(e.shape) AS length, ST_Area(e.shape) AS area,
                      COUNT(*) OVER (PARTITION BY e.attributes->>'kind', e.attributes->>'catalog_item_id',
                                                   ST_AsEWKB(ST_Normalize(e.shape))) AS coincident
                 FROM scene_entities s JOIN entity_versions e USING(project_id, entity_id, version_id)
                WHERE s.project_id=%s AND s.scene_revision_id=%s AND NOT (e.entity_id = ANY(%s))""",
            (project, revision, list(excluded)),
        )
    }


def translations(db, project, revision, baseline):
    # Align centroids before testing shape equality. A larger footprint with the
    # same ID is a geometry edit, while translation preserves the complete shape.
    return {
        row["entity_id"]
        for row in db.execute(
            """WITH pairs AS (
                SELECT s.entity_id, e.shape AS new_shape, old.shape AS old_shape,
                       ST_Centroid(e.shape) AS a, ST_Centroid(old.shape) AS b
                  FROM scene_entities s JOIN entity_versions e USING(project_id,entity_id,version_id)
                  JOIN scene_entities b ON b.project_id=s.project_id AND b.entity_id=s.entity_id
                  JOIN entity_versions old ON (old.project_id,old.entity_id,old.version_id)
                       =(b.project_id,b.entity_id,b.version_id)
                 WHERE s.project_id=%s AND s.scene_revision_id=%s AND b.scene_revision_id=%s
                   AND s.version_id<>b.version_id)
               SELECT entity_id FROM pairs
                WHERE NOT ST_DWithin(a,b,0.001)
                  AND ST_HausdorffDistance(new_shape,ST_Translate(old_shape,
                          ST_X(a)-ST_X(b),ST_Y(a)-ST_Y(b))) <= 0.001""",
            (project, revision, baseline),
        )
    }


@dataclass
class Measure:
    values: dict = field(default_factory=dict)
    geometry_evidence: set = field(default_factory=set)
    width_evidence: set = field(default_factory=set)
    warnings: set = field(default_factory=set)
    formula: str = ""

    @property
    def total(self):
        if any(v is None for v in self.values.values()):
            return None
        return round(sum(self.values.values()), 6)


def length_property(entity, key):
    for prop in entity["properties"]:
        if prop["key"] == key and prop["state"] in {"known", "assumed"} and prop["unit"] == "m":
            value = prop["value"]
            if type(value) in (int, float) and isfinite(value) and value > 0:
                return prop
    return None


def groups(db, project, scene, policy):
    excluded = set(policy.get("excluded_entity_ids", []))
    shapes = dimensions(db, project, scene["scene_revision_id"], excluded)
    result = defaultdict(Measure)

    def record(entity, category, unit, amount, formula, per_object=False, *, width_property=None):
        eid = entity["entity_id"]
        row = result[(category, unit, entity["catalog_item_id"], eid if per_object else "")]
        row.values[eid] = amount
        row.geometry_evidence.update(entity["evidence_ids"])
        if width_property is not None:
            row.width_evidence.update(width_property["evidence_ids"])
            if width_property["state"] == "assumed":
                row.warnings.add("가정한 설계 폭으로 계산한 포장면적")
        if shapes[eid]["coincident"] > 1:
            row.warnings.add(
                f"{eid} · 같은 품목과 도형을 가진 별도 객체가 있어 중복 배치 확인 필요"
            )
        row.formula = formula

    for entity in scene["entities"]:
        if entity["entity_id"] in excluded:
            continue
        kind = entity["kind"]
        shape = shapes[entity["entity_id"]]
        if kind == "path":
            if entity["geometry"]["type"] == "polyline":
                length = shape["length"]
                width = length_property(entity, "width_m")
                record(entity, "path_length", "m", length, "PostGIS 중심선 길이", True)
                if policy.get("path_area_method") == "polygon_only":
                    record(
                        entity,
                        "path_paving",
                        "m2",
                        None,
                        "포장 경계 실면적 산식 · 경계 폴리곤 필요",
                        True,
                    )
                elif width is None:
                    record(
                        entity,
                        "path_paving",
                        "m2",
                        None,
                        f"중심선 {length:g} m × 설계 폭 미확인",
                        True,
                    )
                else:
                    record(
                        entity,
                        "path_paving",
                        "m2",
                        length * width["value"],
                        f"중심선 {length:g} m × 일정 설계 폭 {width['value']:g} m",
                        True,
                        width_property=width,
                    )
            else:
                record(
                    entity,
                    "path_paving",
                    "m2",
                    shape["area"],
                    "포장 경계의 평면 면적 (내부 구멍 제외)",
                    True,
                )
        elif kind in {"tree", "facility"}:
            record(entity, kind, "EA", 1, "장면의 고유 객체 ID 수")
        elif kind in {"planting_area", "lawn"}:
            record(
                entity,
                kind,
                "m2",
                shape["area"],
                "객체별 평면 면적 합 (내부 구멍 제외, 객체 간 중첩 별도)",
            )
        elif kind == "utility":
            record(entity, kind, "m", shape["length"], "관로 중심선의 평면 길이 합")
    return result


def price(item, unit, amount):
    basis = (item or {}).get("price_basis")
    output = {
        "unit_price": None,
        "currency": None,
        "price_state": "unknown",
        "subtotal": None,
        "price_date": None,
        "price_source": None,
        "price_scope": None,
        "excluded_reason": None,
    }
    if not basis:
        output["excluded_reason"] = "통화·기준일·출처·포함 범위를 갖춘 단가 미제공"
    elif unit != basis["unit"]:
        output["excluded_reason"] = "산출 단위와 단가 단위 불일치"
    else:
        output.update(
            unit_price=basis["unit_price"],
            currency=basis["currency"],
            price_state="known",
            price_date=basis["as_of"],
            price_source=basis["source"],
            price_scope=basis["included_scope"],
        )
        if amount is None:
            output["excluded_reason"] = "선택한 산식에 필요한 형상 또는 치수 미확인"
        else:
            output["subtotal"] = float(Decimal(str(amount)) * Decimal(str(basis["unit_price"])))
    return output


def compute(
    db, project, context, scene, catalog, baseline_scene=None, *, policy=None, baseline_policy=None
):
    policy = policy or {}
    current = groups(db, project, scene, policy)
    previous = groups(db, project, baseline_scene, baseline_policy or {}) if baseline_scene else {}
    current_ids = {e["entity_id"] for e in scene["entities"]}
    baseline_ids = {e["entity_id"] for e in baseline_scene["entities"]} if baseline_scene else set()
    moved = (
        translations(db, project, scene["scene_revision_id"], baseline_scene["scene_revision_id"])
        if baseline_scene
        else set()
    )
    items = {item["catalog_item_id"]: item for item in catalog["items"]}
    rows = []
    for key in sorted(current.keys() | previous.keys(), key=lambda k: tuple(x or "" for x in k)):
        category, unit, item_id, _ = key
        now, before = current.get(key, Measure()), previous.get(key, Measure())
        amount = now.total
        base = before.total if baseline_scene else None
        this_group, prior_group = set(now.values), set(before.values)
        item = items.get(item_id)
        catalog_evidence = set((item or {}).get("evidence_ids", []))
        rows.append(
            {
                "category": category,
                "unit": unit,
                "catalog_item_id": item_id,
                "quantity": amount,
                "formula": now.formula or before.formula,
                "warnings": sorted(now.warnings),
                "entity_ids": sorted(this_group),
                "baseline_quantity": base,
                "delta": round(amount - base, 6)
                if amount is not None and base is not None
                else None,
                "moved_entity_ids": sorted(moved & this_group & prior_group),
                "added_entity_ids": sorted(this_group - baseline_ids) if baseline_scene else [],
                "removed_entity_ids": sorted(prior_group - current_ids) if baseline_scene else [],
                "evidence_ids": sorted(
                    now.geometry_evidence | now.width_evidence | catalog_evidence
                ),
                "evidence_basis": {
                    "geometry_evidence_ids": sorted(now.geometry_evidence),
                    "width_evidence_ids": sorted(now.width_evidence),
                    "catalog_evidence_ids": sorted(catalog_evidence),
                },
                **price(item, unit, amount),
            }
        )
    metrics = []
    for category, unit, definition in (
        ("path_paving", "m2", "설계 포장 개략 면적 합. 접합부·중첩·장애물·시공 할증 미조정."),
        ("tree", "EA", "산출 범위에 포함된 고유 수목 객체 수."),
    ):
        group = [r for r in rows if r["category"] == category]
        missing = any(r["quantity"] is None for r in group)
        metrics.append(
            {
                "key": category,
                "unit": unit,
                "definition": definition,
                "value": None if missing else round(sum(r["quantity"] for r in group), 6),
                "state": "unknown" if missing else "computed",
                "missing_inputs": [
                    "포장 경계 폴리곤"
                    if policy.get("path_area_method") == "polygon_only"
                    else "설계 폭"
                ]
                if missing
                else [],
            }
        )
    return rows, metrics
