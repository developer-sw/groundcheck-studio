"""Project-scoped checks in the pinned scene's local metre frame."""

import json
import re
from decimal import Decimal
from functools import cached_property
from math import isclose
from operator import eq, ge, gt, le, lt
from uuid import NAMESPACE_URL, uuid5

from psycopg.types.json import Jsonb

from .cad_registration import REGISTRATION_INPUT, CadRegistration, display_only
from .editing import SHAPES
from .proposal_intent import KINDS, named_entities
from .requirement_conflicts import infer_operator
from .store import Problem, finite, read_one

ENGINE_VERSION = "spatial-checks/1.1"
EVALUATOR_VERSION = "1.0"
# Required parameters can be explicitly unknown. That produces an unknown finding.
# The registration schema also fixes parameter meaning, units and accepted input names.
REGISTRY = {
    "path_width": ({"min_width_m"}, set(), {"path_width"}),
    "entity_count": ({"required_count"}, set(), {"scene_entities"}),
    "required_facility": ({"required_count"}, {"catalog_item_id"}, {"facility_inventory"}),
    "site_boundary": (set(), set(), {"site_boundary"}),
    "forbidden_overlap": ({"zone_entity_id"}, set(), {"prohibited_zone"}),
    "planar_utility_clearance": (
        {"buffer_m"},
        {"vertical_clearance_m", "absence_zone_id", "absence_confirmed"},
        {"utility_centerline"},
    ),
    "facility_clearance": ({"min_distance_m"}, set(), {"facility_footprint"}),
    "object_spacing": ({"min_distance_m"}, set(), {"object_geometry"}),
    "path_connectivity": ({"max_gap_m"}, set(), {"path_centerline"}),
    "soil_depth": (set(), {"required_depth_m"}, {"soil_depth", "rootball_depth"}),
}
NUMERIC = {
    "min_width_m",
    "buffer_m",
    "vertical_clearance_m",
    "min_distance_m",
    "max_gap_m",
    "required_depth_m",
}
ID_FIELDS = {"zone_entity_id", "absence_zone_id", "catalog_item_id"}
SYMBOL = {"gte": "≥", "lte": "≤", "gt": ">", "lt": "<", "eq": "="}
COMPARE = {"gte": ge, "lte": le, "gt": gt, "lt": lt, "eq": eq}


def invalid(text):
    raise Problem(422, "INVALID_RULE", text)


def validate_rule_pack(pack):
    rule_ids = set()
    for rule in pack["rules"]:
        key = rule["evaluator_key"]
        if key not in REGISTRY or rule["evaluator_version"] != EVALUATOR_VERSION:
            invalid("Unsupported evaluator key or version.")
        if rule["rule_id"] in rule_ids:
            invalid("Rule identifiers must be unique in this version.")
        rule_ids.add(rule["rule_id"])
        required, optional, inputs = REGISTRY[key]
        kinds = rule["scope_kinds"]
        if not kinds or len(kinds) != len(set(kinds)) or set(kinds) - SHAPES.keys():
            invalid("Select registered subject kinds.")
        allowed_kinds = {
            "path_width": {"path"},
            "path_connectivity": {"path"},
            "required_facility": {"facility"},
            "soil_depth": {"tree", "planting_area", "zone"},
        }.get(key)
        if allowed_kinds and set(kinds) - allowed_kinds:
            invalid("The evaluator cannot inspect this object kind.")
        if set(rule["required_inputs"]) - inputs - {"calibrated_geometry"}:
            invalid("The evaluator does not support one of the declared inputs.")
        params = {p["key"]: p for p in rule["parameters"]}
        if (
            len(params) != len(rule["parameters"])
            or required - params.keys()
            or params.keys() - required - optional
        ):
            invalid("Missing, duplicate, or unsupported rule parameters.")
        for name, p in params.items():
            unit, value = p["unit"], p["value"]
            allowed_units = (
                {"m", "mm"}
                if name in NUMERIC
                else ({"count"} if name == "required_count" else {None})
            )
            if unit not in allowed_units and not (p["state"] == "unknown" and unit is None):
                invalid("Parameter unit does not match the registered evaluator.")
            if "operator" in p:
                ops = (
                    set(COMPARE)
                    if name == "required_count"
                    else (
                        {"lte"}
                        if name == "max_gap_m"
                        else ({"gte", "gt"} if name in NUMERIC else set())
                    )
                )
                if p["operator"] not in ops:
                    invalid("The operator does not match the registered parameter.")
            if p["state"] == "unknown":
                if value is not None:
                    invalid("Unknown rule parameters must have a null value.")
                continue
            if name in NUMERIC:
                valid = (
                    unit in {"m", "mm"}
                    and type(value) in (float, int)
                    and finite(value)
                    and value >= 0
                )
            elif name == "required_count":
                valid = (
                    unit == "count"
                    and type(value) in (int, float)
                    and finite(value)
                    and value >= 0
                    and int(value) == value
                )
            elif name in ID_FIELDS:
                valid = unit is None and isinstance(value, str) and bool(value.strip())
            else:
                valid = unit is None and type(value) is bool
            if not valid:
                invalid("Parameter value, type or unit does not match the registered evaluator.")
        if ("absence_zone_id" in params) != ("absence_confirmed" in params):
            invalid("A verified absence needs both a bounded zone and a confirmation.")
        if params.get("absence_confirmed", {}).get("value") is True and not (
            params["absence_confirmed"]["evidence_ids"] or rule["evidence_ids"]
        ):
            invalid("Verified utility absence requires a source reference.")


def metric(p, unit):
    if (
        not p
        or p["state"] != "known"
        or type(p["value"]) not in (float, int)
        or not finite(p["value"])
    ):
        return None
    if p["unit"] == unit:
        return p["value"]
    if unit == "m" and p["unit"] == "mm":
        return float(Decimal(str(p["value"])) / 1000)
    return None


def setting(r, key):
    return next((v for v in r["parameters"] if v["key"] == key), {})


def prop(e, key):
    return next((v for v in e["properties"] if v["key"] == key), {})


def evidence(r):
    result = set(r.get("evidence_ids", []))
    for p in r.get("parameters", []) + r.get("properties", []) + r.get("values", []):
        result.update(p["evidence_ids"])
    return result


def subjects(rule, objects, exclude=()):
    ids = set(rule.get("scope_entity_ids", []))
    return [
        o
        for o in objects
        if o["kind"] in rule["scope_kinds"]
        and o["kind"] not in exclude
        and (not ids or o["entity_id"] in ids)
    ]


def geometry_record(e):
    g = e["geometry"]
    return {
        "id": e["entity_id"],
        "shape": {
            "type": {"point": "Point", "polyline": "LineString", "polygon": "Polygon"}[g["type"]],
            "coordinates": g.get("rings", g.get("coordinates")),
        },
    }


GEOMETRIES = """
    WITH shapes AS MATERIALIZED (
        SELECT id, ST_SetSRID(ST_GeomFromGeoJSON(shape),0) AS g
        FROM jsonb_to_recordset(%s) AS rec(id text, shape jsonb)
    )
"""
PAIR_SQL = (
    GEOMETRIES
    + """
    SELECT a.id AS left_id,b.id AS right_id,ST_Distance(a.g,b.g) AS distance,
           ST_Covers(b.g,a.g) AS covered, ST_Relate(a.g,b.g,'T********') AS interior_overlap,
           ST_AsGeoJSON(ST_ClosestPoint(a.g,b.g),17,0)::jsonb->'coordinates' AS position
    FROM shapes a JOIN shapes b ON a.id<>b.id
    WHERE a.id=ANY(%s) AND b.id=ANY(%s)
    ORDER BY a.id,b.id
"""
)


class Evaluation:
    def __init__(self, db, project, context, scene, catalog):
        self.db = db
        self.context = context
        self.project = project
        self.frame_id = scene["frame_version_id"]
        self.objects = sorted((e for e in scene["entities"] if not display_only(e)), key=lambda e: e["entity_id"])
        self.registration = CadRegistration(db, project, context, scene)
        self.by_id = {e["entity_id"]: e for e in self.objects}
        self.catalog = {c["catalog_item_id"]: c for c in catalog["items"]}
        self.findings = []

    @cached_property
    def frame(self):
        return read_one(self.db, "frames", "id", self.project, self.frame_id)["document"]

    @cached_property
    def geometry(self):
        return Jsonb([geometry_record(e) for e in self.objects])

    def pairs(self, left, right):
        if not left or not right:
            return []
        return self.db.execute(
            PAIR_SQL,
            (self.geometry, [e["entity_id"] for e in left], [e["entity_id"] for e in right]),
        ).fetchall()

    def emit(
        self,
        rule,
        status,
        message,
        objects=(),
        *,
        measured=None,
        threshold=None,
        unit=None,
        missing=(),
        point=None,
        evaluator=None,
        requirements=(),
        extra=(),
        include_property_evidence=True,
        identity=None,
    ):
        key = evaluator or rule["evaluator_key"]
        ids = sorted({e["entity_id"] for e in objects})
        if key not in {"entity_count", "required_facility"} and (
            self.registration.scale_pending.intersection(ids)
            or key != "path_width" and self.registration.needs_controls(ids)
        ):
            status, measured, point = "unknown", None, None
            missing = [*missing, REGISTRATION_INPUT]
            message = "도면 단위와 독립 검산점, 공통 기준점 정합을 확인해야 합니다."
        sources = evidence(rule) | set(extra)
        for e in objects:
            sources.update(evidence(e) if include_property_evidence else e["evidence_ids"])
        content = [
            self.context["review_context_id"],
            rule["rule_id"],
            key,
            ids,
            sorted(requirements),
            identity,
        ]
        finding_id = str(
            uuid5(NAMESPACE_URL, json.dumps(content, ensure_ascii=False, separators=(",", ":")))
        )
        shape = (
            {"type": "point", "coordinates": point}
            if point is not None
            else (objects[0]["geometry"] if objects else None)
        )
        self.findings.append(
            {
                "finding_id": finding_id,
                "rule_id": rule["rule_id"],
                "evaluator_key": key,
                "outcome": status,
                "severity": rule["severity"],
                "enforcement": rule["enforcement"],
                "entity_ids": ids,
                "message": message,
                "missing_inputs": sorted(set(missing)),
                "evidence_ids": sorted(sources),
                "geometry": shape,
                "measured_value": measured,
                "threshold_value": threshold,
                "delta": None
                if measured is None or threshold is None
                else float(Decimal(str(measured)) - Decimal(str(threshold))),
                "unit": unit,
                "requirement_ids": sorted(set(requirements)),
            }
        )

    def compare(
        self, rule, name, objects, actual, limit, unit, operator="gte", *, missing=(), **metadata
    ):
        unavailable = list(missing)
        if actual is None and not unavailable:
            unavailable.append(name)
        if limit is None and not any("기준" in m for m in unavailable):
            unavailable.append("확인된 기준값 및 단위")
        comparison = actual
        if (
            actual is not None
            and limit is not None
            and unit == "m"
            and isclose(actual, limit, rel_tol=1e-15, abs_tol=1e-12)
        ):
            comparison = limit
        status = (
            "unknown"
            if unavailable
            else ("pass" if COMPARE[operator](comparison, limit) else "fail")
        )
        message = (
            f"{name} 판정에 필요한 입력을 확인해 주세요."
            if unavailable
            else f"{name} 측정값 {actual:g} {unit}, 적용 기준 {SYMBOL[operator]} {limit:g} {unit}."
        )
        self.emit(
            rule,
            status,
            message,
            objects,
            measured=actual,
            threshold=limit,
            unit=unit,
            missing=unavailable,
            **metadata,
        )

    def check_width(self, r, items, limit, operator="gte", **meta):
        for e in items:
            p = prop(e, "width_m")
            value = metric(p, "m")
            self.compare(
                r,
                "보행로 등록 설계 폭",
                [e],
                value,
                limit,
                "m",
                operator,
                missing=[] if value is not None else ["확인된 보행로 설계 폭과 단위"],
                **meta,
            )

    def run(self, r):
        key = r["evaluator_key"]
        items = subjects(r, self.objects)
        if key in {"entity_count", "required_facility"}:
            if key == "required_facility":
                items = [e for e in items if e["kind"] == "facility"]
                catalog = setting(r, "catalog_item_id")
                if catalog:
                    if (
                        catalog["state"] != "known"
                        or self.catalog.get(catalog["value"], {}).get("kind") != "facility"
                    ):
                        self.emit(
                            r,
                            "unknown",
                            "필수 시설의 카탈로그 판정 기준을 확인해 주세요.",
                            missing=["해당 버전의 시설 카탈로그 ID"],
                        )
                        return
                    items = [e for e in items if e["catalog_item_id"] == catalog["value"]]
            p = setting(r, "required_count")
            self.compare(
                r,
                "등록 시설 수량" if key == "required_facility" else "장면 객체 수량",
                items,
                len(items),
                metric(p, "count"),
                "count",
                p.get("operator", "gte" if key == "required_facility" else "eq"),
            )
            return
        if key == "path_width":
            paths = [e for e in items if e["kind"] == "path"]
            if paths:
                p = setting(r, "min_width_m")
                self.check_width(r, paths, metric(p, "m"), p.get("operator", "gte"))
            else:
                self.emit(r, "not_applicable", "이 범위에 검사할 보행로가 없습니다.")
            return
        if key == "site_boundary":
            return self.boundary(r)
        if key == "forbidden_overlap":
            return self.forbidden(r)
        if key in {"planar_utility_clearance", "facility_clearance", "object_spacing"}:
            return self.spacing(r)
        if key == "path_connectivity":
            return self.connectivity(r)
        if key == "soil_depth":
            return self.soil(r)

    def boundary(self, r):
        items = subjects(r, self.objects, {"site_boundary"})
        borders = [e for e in self.objects if e["kind"] == "site_boundary"]
        if not borders:
            self.emit(
                r,
                "unknown",
                "부지 경계 도형이 제공되지 않았습니다.",
                items,
                missing=["확인된 부지 경계 다각형"],
            )
            return
        if not items:
            self.emit(r, "not_applicable", "부지 포함 관계를 검사할 객체가 없습니다.", borders)
            return
        sql = (
            GEOMETRIES
            + """
            , boundary AS (SELECT ST_UnaryUnion(ST_Collect(g)) AS geom FROM shapes WHERE id=ANY(%s)),
            result AS (SELECT id,g,ST_Difference(g,geom) AS outside FROM shapes,boundary WHERE id=ANY(%s))
            SELECT id,ST_Dimension(g) AS dimension,
                CASE ST_Dimension(g) WHEN 2 THEN ST_Area(outside) WHEN 1 THEN ST_Length(outside)
                     ELSE CASE WHEN ST_IsEmpty(outside) THEN 0 ELSE 1 END END AS outside_amount,
                ST_AsGeoJSON(ST_PointOnSurface(CASE WHEN ST_IsEmpty(outside) THEN g ELSE outside END),17,0)::jsonb->'coordinates' AS position
            FROM result ORDER BY id
        """
        )
        for row in self.db.execute(
            sql, (self.geometry, [e["entity_id"] for e in borders], [e["entity_id"] for e in items])
        ):
            self.compare(
                r,
                "부지 경계 밖에 놓인 부분",
                [self.by_id[row["id"]], *borders],
                row["outside_amount"],
                0,
                {0: "count", 1: "m", 2: "m2"}[row["dimension"]],
                "lte",
                point=row["position"],
            )

    def forbidden(self, r):
        ref = setting(r, "zone_entity_id")
        zone = self.by_id.get(ref.get("value")) if ref.get("state") == "known" else None
        items = [e for e in subjects(r, self.objects) if e is not zone]
        if not zone or zone["kind"] != "zone" or zone["geometry"]["type"] != "polygon":
            self.emit(
                r,
                "unknown",
                "지정한 금지구역의 다각형을 확인해 주세요.",
                items,
                missing=["고정 장면의 금지구역 다각형"],
            )
            return
        if not items:
            self.emit(r, "not_applicable", "금지구역과 비교할 대상이 없습니다.", [zone])
        for row in self.pairs(items, [zone]):
            self.compare(
                r,
                "금지구역 내부 중첩 건수",
                [self.by_id[row["left_id"]], zone],
                int(row["interior_overlap"]),
                0,
                "count",
                "lte",
                point=row["position"],
            )

    def utility_absence(self, r, items):
        confirmed = setting(r, "absence_confirmed")
        zone_id = setting(r, "absence_zone_id")
        zone = self.by_id.get(zone_id.get("value")) if zone_id.get("state") == "known" else None
        if (
            zone
            and zone["kind"] == "zone"
            and zone["geometry"]["type"] == "polygon"
            and confirmed.get("state") == "known"
            and confirmed["value"] is True
        ):
            # Absence is a bounded positive assertion. A missing utility layer alone
            # gives no information about underground assets.
            refs = confirmed["evidence_ids"] or r["evidence_ids"]
            trusted = self.db.execute(
                """
                SELECT 1 FROM evidence e JOIN source_manifests m ON m.project_id=e.project_id
                WHERE e.project_id=%s AND m.id=%s AND e.id=ANY(%s)
                AND m.document->'source_version_ids' ? e.source_version_id
                AND e.document->>'verification'='confirmed' LIMIT 1
            """,
                (self.context["project_id"], self.context["source_manifest_version_id"], refs),
            ).fetchone()
            if trusted:
                covered = {p["left_id"] for p in self.pairs(items, [zone]) if p["covered"]} | {
                    zone["entity_id"]
                }
                for e in items:
                    if e["entity_id"] in covered:
                        self.emit(
                            r,
                            "not_applicable",
                            "근거로 확인된 무관로 구역 안에 있는 객체입니다.",
                            [e, zone] if e is not zone else [zone],
                        )
                    else:
                        self.emit(
                            r,
                            "unknown",
                            "무관로로 확인한 구역 밖의 관로 자료가 필요합니다.",
                            [e, zone],
                            missing=["해당 위치의 관로 자료"],
                        )
                if not items:
                    self.emit(
                        r,
                        "not_applicable",
                        "근거로 확인된 무관로 구역에 검사할 대상이 없습니다.",
                        [zone],
                    )
                return
        if items:
            for e in items:
                self.emit(
                    r,
                    "unknown",
                    "등록된 관로가 없습니다. 해당 위치의 관로 현황을 확인해 주세요.",
                    [e],
                    missing=["관로 중심선 또는 해당 범위의 확인된 무관로 근거"],
                )
        else:
            self.emit(
                r,
                "unknown",
                "관로 현황 자료가 없습니다.",
                missing=["관로 중심선 또는 확인된 무관로 구역"],
            )

    def spacing(self, r):
        key = r["evaluator_key"]
        if key == "object_spacing":
            items = targets = subjects(r, self.objects)
        else:
            reference_kind = "utility" if key == "planar_utility_clearance" else "facility"
            targets = [e for e in self.objects if e["kind"] == reference_kind]
            items = subjects(r, self.objects, {reference_kind})
            if key == "facility_clearance" and set(r["scope_kinds"]) == {"facility"}:
                items = subjects(r, self.objects)
            if key == "planar_utility_clearance" and not targets:
                return self.utility_absence(r, items)
            if not targets:
                self.emit(
                    r,
                    "unknown",
                    "비교할 시설 도형이 제공되지 않았습니다.",
                    items,
                    missing=["시설 위치 또는 평면 윤곽"],
                )
                return
        pairs = self.pairs(items, targets)
        if not pairs:
            self.emit(
                r, "not_applicable", "이 범위에 거리 비교를 수행할 객체 쌍이 없습니다.", items
            )
        p = setting(r, "buffer_m" if key == "planar_utility_clearance" else "min_distance_m")
        limit = metric(p, "m")
        name = {
            "object_spacing": "등록 객체 간 평면 거리",
            "facility_clearance": "시설과의 평면 거리",
            "planar_utility_clearance": "관로 중심선까지의 평면 거리",
        }[key]
        seen = set()
        for row in pairs:
            ids = frozenset((row["left_id"], row["right_id"]))
            if ids in seen:
                continue
            seen.add(ids)
            a, b = self.by_id[row["left_id"]], self.by_id[row["right_id"]]
            if key == "facility_clearance" and any(
                e["kind"] == "facility" and e["geometry"]["type"] != "polygon" for e in (a, b)
            ):
                self.emit(
                    r,
                    "unknown",
                    "시설 기준점만 등록되어 평면 외곽까지의 이격을 계산할 수 없습니다.",
                    [a, b],
                    threshold=limit,
                    unit="m",
                    point=row["position"],
                    missing=["확인된 시설 평면 윤곽"],
                )
                continue
            self.compare(
                r,
                name,
                [a, b],
                row["distance"],
                limit,
                "m",
                p.get("operator", "gte"),
                point=row["position"],
            )
            if key == "planar_utility_clearance" and (limit is None or row["distance"] <= limit):
                self.vertical(r, a, b, row["position"])

    def vertical(self, r, obj, pipe, point):
        requirements = []
        if not self.frame.get("vertical_datum"):
            requirements.append("높이 기준면")
        diameter = metric(prop(pipe, "diameter_m"), "m")
        depth = metric(prop(pipe, "depth_m"), "m")
        if diameter is None or diameter <= 0:
            requirements.append("확인된 관경")
        if depth is None:
            requirements.append("확인된 관로 깊이")
        a, b = obj["vertical"], pipe["vertical"]
        for record, label in ((a, "대상 객체의 확인된 높이 범위"), (b, "관로의 확인된 높이 범위")):
            if (
                record["status"] != "known"
                or record["z_min_m"] is None
                or record["z_max_m"] is None
            ):
                requirements.append(label)
        p = setting(r, "vertical_clearance_m")
        limit = metric(p, "m")
        distance = None
        if not requirements:
            low, high = b["z_min_m"], b["z_max_m"]
            if high == low:
                low, high = low - diameter / 2, high + diameter / 2
            distance = max(a["z_min_m"] - high, low - a["z_max_m"])
        self.compare(
            r,
            "높이 범위 사이 수직 이격",
            [obj, pipe],
            distance,
            limit,
            "m",
            p.get("operator", "gte"),
            point=point,
            missing=requirements,
            evaluator="utility_vertical_clearance",
        )

    def connectivity(self, r):
        paths = [e for e in subjects(r, self.objects) if e["kind"] == "path"]
        if not paths:
            self.emit(r, "not_applicable", "연결성을 검사할 보행로가 없습니다.")
            return
        limit = metric(setting(r, "max_gap_m"), "m")
        if limit is None or any(e["geometry"]["type"] != "polyline" for e in paths):
            missing = ([] if limit is not None else ["연결 허용 간격 기준"]) + (
                ["보행로별 연결 중심선과 끝점"]
                if any(e["geometry"]["type"] != "polyline" for e in paths)
                else []
            )
            self.emit(
                r,
                "unknown",
                "연결성 검사에 사용할 중심선과 허용 연결 간격을 확인해 주세요.",
                paths,
                missing=missing,
            )
            return
        ids = [e["entity_id"] for e in paths]
        sql = (
            GEOMETRIES
            + """
            SELECT a.id AS a,b.id AS b FROM shapes a JOIN shapes b ON a.id<b.id
                AND ST_DWithin(a.g,b.g,%s)
            WHERE a.id=ANY(%s) AND b.id=ANY(%s) AND LEAST(
                ST_Distance(ST_StartPoint(a.g),b.g),ST_Distance(ST_EndPoint(a.g),b.g),
                ST_Distance(ST_StartPoint(b.g),a.g),ST_Distance(ST_EndPoint(b.g),a.g))<=%s
        """
        )
        adjacent = {i: set() for i in ids}
        for edge in self.db.execute(sql, (self.geometry, limit, ids, ids, limit)):
            adjacent[edge["a"]].add(edge["b"])
            adjacent[edge["b"]].add(edge["a"])
        unseen, groups = set(ids), 0
        while unseen:
            groups += 1
            stack = [unseen.pop()]
            while stack:
                neighbours = adjacent[stack.pop()] & unseen
                unseen.difference_update(neighbours)
                stack.extend(neighbours)
        self.compare(
            r,
            f"허용 간격 {limit:g} m 이내 끝점으로 연결되는 평면 보행로 그룹 수",
            paths,
            groups,
            1,
            "count",
            "eq",
        )

    def soil(self, r, *, survey_kinds=("zone",)):
        trees = subjects(r, self.objects, {"zone"})
        zones = [
            e
            for e in self.objects
            if e["kind"] in survey_kinds
            and e["geometry"]["type"] == "polygon"
            and prop(e, "soil_depth_m")
        ]
        if not trees:
            self.emit(r, "not_applicable", "토심을 비교할 식재 객체가 없습니다.")
            return
        selected_zones = {e["entity_id"]: [] for e in trees}
        for p in self.pairs(trees, zones):
            if p["covered"]:
                selected_zones[p["left_id"]].append(self.by_id[p["right_id"]])
        setting_depth = setting(r, "required_depth_m")
        for tree in trees:
            matches = selected_zones[tree["entity_id"]]
            unplaced = [
                z for z in zones if self.registration.needs_controls((tree["entity_id"], z["entity_id"]))
            ]
            catalog = self.catalog.get(tree.get("catalog_item_id"), {})
            root = prop(tree, "rootball_depth_m")
            sources = set()
            if not root and catalog:
                root = prop(catalog, "rootball_depth_m")
                sources.update(catalog["evidence_ids"])
            sources.update(root.get("evidence_ids", []))
            needed = metric(root, "m")
            confirmed = [(z, metric(prop(z, "soil_depth_m"), "m")) for z in matches]
            confirmed = [(z, depth) for z, depth in confirmed if depth is not None]
            depths = {depth for _, depth in confirmed}
            contributors = [z for z, _ in confirmed] if confirmed else matches
            contributors.extend(z for z in unplaced if z not in contributors)
            for zone in contributors:
                sources.update(prop(zone, "soil_depth_m")["evidence_ids"])
            available = next(iter(depths)) if len(depths) == 1 else None
            missing = []
            if not matches:
                missing.append("해당 위치를 포함하는 토심 조사구역과 확인된 유효 토심")
            elif not confirmed:
                missing.append("토심 조사구역의 유효 토심 수치와 단위 확인")
            elif len(depths) > 1:
                observations = ", ".join(f"{z['label']} {depth:g} m" for z, depth in confirmed)
                missing.append(
                    f"같은 위치의 확인된 토심 자료가 상충합니다({observations}). 적용할 조사자료 검수"
                )
            if needed is None:
                missing.append("확인된 수종별 근분 깊이")
            if setting_depth:
                required = metric(setting_depth, "m")
                if required is None:
                    missing.append("확인된 토심 기준값")
                elif needed is not None:
                    needed = max(needed, required)
            op = (
                setting_depth.get("operator", "gte")
                if setting_depth and metric(setting_depth, "m") == needed
                else "gte"
            )
            self.compare(
                r,
                "유효 토심과 식재 필요 깊이",
                [tree, *contributors],
                available,
                needed,
                "m",
                op,
                missing=missing,
                extra=sources,
                include_property_evidence=False,
            )

    def approved_requirements(self, requirements, changed_paths=None):
        def changed(items):
            return (
                items
                if changed_paths is None
                else [e for e in items if e["entity_id"] in changed_paths]
            )

        for req in requirements:
            if req["status"] != "accepted":
                continue
            for ordinal, value in enumerate(req["values"]):
                metric_key = (
                    value["key"]
                    .removeprefix("min_")
                    .removeprefix("max_")
                    .removesuffix("_mm")
                    .removesuffix("_m")
                )
                if metric_key == "width":
                    kind, key, unit = "path", "path_width", "m"
                elif changed_paths is None and metric_key in {
                    "tree_count",
                    "retained_tree_count",
                    "facility_count",
                }:
                    kind, key, unit = (
                        ("facility" if metric_key == "facility_count" else "tree"),
                        "entity_count",
                        "count",
                    )
                else:
                    continue
                rule = {
                    "rule_id": "req."
                    + str(
                        uuid5(
                            NAMESPACE_URL,
                            json.dumps([req["requirement_id"], value["key"], ordinal]),
                        )
                    ),
                    "evaluator_key": key,
                    "enforcement": "hard" if req["strength"] == "hard" else "advisory",
                    "severity": "blocking" if req["strength"] == "hard" else "warning",
                    "evidence_ids": sorted(evidence(req)),
                    "parameters": [],
                }
                meta = {"requirements": [req["requirement_id"]]}
                limit = metric(value, unit)
                operator = value.get("operator") or infer_operator(value["key"], req["text"])
                ids = set(req["scope_entity_ids"])
                items = [
                    e
                    for e in self.objects
                    if e["kind"] == kind and (not ids or e["entity_id"] in ids)
                ]
                if not ids and req.get("target"):
                    target = req["target"].strip()
                    items, explicit = named_entities(target, items)
                    if changed_paths is not None and not changed(items):
                        continue
                    generic = re.fullmatch(
                        r"(?:모든\s*|전체\s*|계획\s*)?(?:" + KINDS[kind] + r")", target
                    )
                    if key == "path_width" and not explicit and not generic:
                        self.emit(
                            rule,
                            "unknown",
                            "확정 요구의 구간 이름과 일치하는 보행로를 확인해 주세요.",
                            changed(items),
                            threshold=limit,
                            unit=unit,
                            missing=["검수한 구간의 적용 객체 ID"],
                            **meta,
                        )
                        continue
                    if (
                        key == "path_width"
                        and len(items) > 1
                        and "모든" not in req["target"]
                        and "전체" not in req["target"]
                    ):
                        self.emit(
                            rule,
                            "unknown",
                            "확정 폭 요구의 구간 이름이 여러 보행로에 해당합니다.",
                            changed(items),
                            threshold=limit,
                            unit=unit,
                            missing=["요구사항의 적용 객체 ID"],
                            **meta,
                        )
                        continue
                    if key == "entity_count" and explicit and not items:
                        self.emit(
                            rule,
                            "unknown",
                            "수량 요구의 대상 범위가 장면과 연결되지 않았습니다.",
                            threshold=limit,
                            unit=unit,
                            missing=["검수한 수량 대상의 객체 ID"],
                            **meta,
                        )
                        continue
                elif not ids and key == "path_width" and len(items) > 1:
                    self.emit(
                        rule,
                        "unknown",
                        "폭 요구의 적용 범위가 지정되지 않았습니다.",
                        changed(items),
                        threshold=limit,
                        unit=unit,
                        missing=["요구사항의 적용 객체 ID"],
                        **meta,
                    )
                    continue
                items = changed(items)
                if changed_paths is not None and not items:
                    continue
                if key == "entity_count":
                    label = "확정 문서 요구와 장면 수량"
                    if metric_key == "retained_tree_count" and not ids:
                        label = "확정 문서와 장면의 수목 수량(개체별 존치는 별도 확인)"
                    self.compare(
                        rule,
                        label,
                        items,
                        len(items),
                        limit,
                        unit,
                        operator,
                        **meta,
                    )
                elif not items or (ids - self.by_id.keys()):
                    self.emit(
                        rule,
                        "unknown",
                        "확정 폭 요구와 연결된 보행로를 확인해 주세요.",
                        items,
                        threshold=limit,
                        unit=unit,
                        missing=["고정 장면의 대상 보행로"],
                        **meta,
                    )
                else:
                    self.check_width(rule, items, limit, operator, **meta)


def evaluate(db, project, context, scene, requirements, pack, catalog):
    pinned = (
        ("scene_revision_id", scene),
        ("rule_pack_version_id", pack),
        ("catalog_version_id", catalog),
    )
    if isinstance(requirements, dict):
        pinned += (("requirement_set_version_id", requirements),)
    if context["project_id"] != project or any(
        document["project_id"] != project or context[k] != document[k] for k, document in pinned
    ):
        raise Problem(409, "CONTEXT_CONFLICT", "Check inputs must match the pinned review context.")
    validate_rule_pack(pack)
    check = Evaluation(db, project, context, scene, catalog)
    for rule in sorted(pack["rules"], key=lambda r: r["rule_id"]):
        check.run(rule)
    check.approved_requirements(
        requirements["requirements"] if isinstance(requirements, dict) else requirements
    )
    return check.findings


def quick_findings(db, project, context, candidate_scene, changed_ids):
    """Check only changed paths. Bind unscoped requirements against the complete candidate."""
    changed = set(changed_ids)
    paths = [
        e for e in candidate_scene["entities"] if e["kind"] == "path" and e["entity_id"] in changed
    ]
    if not paths:
        return []
    check = Evaluation(db, project, context, candidate_scene, {"items": []})
    pack = read_one(db, "rule_packs", "id", project, context["rule_pack_version_id"])["document"]
    reqs = read_one(db, "requirement_sets", "id", project, context["requirement_set_version_id"])[
        "document"
    ]
    for r in sorted(pack["rules"], key=lambda r: r["rule_id"]):
        if r["evaluator_key"] != "path_width":
            continue
        targets = subjects(r, paths)
        if r["evaluator_version"] != EVALUATOR_VERSION:
            for path in targets:
                check.emit(
                    r,
                    "unknown",
                    "이 버전의 보행로 폭 평가기를 확인해 주세요.",
                    [path],
                    missing=["지원되는 평가기 버전"],
                )
            continue
        p = setting(r, "min_width_m")
        check.check_width(r, targets, metric(p, "m"), p.get("operator", "gte"))
    check.approved_requirements(reqs["requirements"], {e["entity_id"] for e in paths})
    return check.findings
