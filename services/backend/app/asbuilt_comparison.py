"""Compare reviewed as-built originals against an approved canonical scene, without writing either."""

import re
from collections import Counter, defaultdict
from decimal import Decimal

from psycopg.types.json import Jsonb

from .asbuilt_sources import (
    LENGTH,
    Observations,
    anchor_pin,
    formatted,
    linked_identifier,
    number,
    recorded_property,
    semantic,
)
from .cad_registration import REGISTRATION_INPUT, CadRegistration, display_only
from .foundation_refs import References
from .physical_common import geojson
from .requirement_conflicts import infer_operator
from .store import digest, read_one, scene


def unique_pins(values):
    return list({p["evidence_id"]: p for p in values}.values())


def distance(db, a, b):
    """Planar, symmetric design/document distance in the shared local metre frame."""
    if a["type"] != b["type"]:
        return None
    row = db.execute(
        """WITH g AS (SELECT ST_GeomFromGeoJSON(%s::jsonb) AS a, ST_GeomFromGeoJSON(%s::jsonb) AS b)
            SELECT CASE WHEN ST_IsValid(a) AND ST_IsValid(b)
              THEN ST_HausdorffDistance(a,b,0.1) END AS metres FROM g""",
        (Jsonb(geojson(a)), Jsonb(geojson(b))),
    ).fetchone()
    return Decimal(str(row["metres"])) if row["metres"] is not None else None


def position(shape):
    if shape["type"] == "point":
        points = [shape["coordinates"]]
    elif shape["type"] == "polygon":
        points = shape["rings"][0]
    else:
        points = shape["coordinates"]
    return f"{shape['type']} · ({min(p[0] for p in points)}, {min(p[1] for p in points)}) – ({max(p[0] for p in points)}, {max(p[1] for p in points)})"


def unknown(row, reason, *, review=False):
    return {
        **row,
        "status": "needs_review" if review else "unknown",
        "reason": reason,
        "next_action": "해당 판본의 대상·범위·원문을 확인하고 새 매핑을 검수하세요.",
    }


def verdict(row, passed, reason):
    return {
        **row,
        "status": "pass" if passed else "mismatch",
        "reason": reason,
        "next_action": "해당 문서와 원문 근거를 보관하세요."
        if passed
        else "해당 준공 문서 행 또는 도면 요소를 확인하고 수정 판본으로 다시 검사하세요.",
    }


class Comparison:
    def __init__(
        self, db, project, context, mapping, prior_scene_id, approved_evidence, approved_bases
    ):
        self.db, self.project = db, project
        self.context = context
        self.mapping = mapping
        self.sources = {s["source_version_id"]: s for s in mapping["sources"]}
        self.docs = Observations(db, project)
        self.design = References(db, project, context_id=context["review_context_id"])
        current = scene(db, project, context["scene_revision_id"])
        self.cad_registration = CadRegistration(db, project, context, current)
        self.entities = {e["entity_id"]: e for e in current["entities"]}
        self.frame = current["frame_version_id"]
        self.approval = approved_evidence or {}
        self.previous = {}
        if prior_scene_id:
            previous = scene(db, project, prior_scene_id)
            if previous["frame_version_id"] == self.frame:
                self.previous = {e["entity_id"]: e for e in previous["entities"]}
        # An intervening save may leave the approved move intact. Compare its exact
        # target with the scene before that field change, even after unrelated edits.
        for base_id, targets in (approved_bases or {}).items():
            if base_id != prior_scene_id:
                base = scene(db, project, base_id)
                if base["frame_version_id"] == self.frame:
                    self.previous.update(
                        (e["entity_id"], e) for e in base["entities"] if e["entity_id"] in targets
                    )
        self.requirements = self.design.doc(
            "requirement_sets", context["requirement_set_version_id"]
        )["requirements"]
        self.claims = defaultdict(set)
        for entry in mapping["entries"]:
            for aid in entry["evidence_ids"]:
                anchor = self.docs.refs.doc("evidence", aid)
                locator = anchor["locator"]
                if anchor["locator_type"] in ("csv_cell", "csv_row"):
                    locator = locator.split("C", 1)[0]
                key = (entry["source_version_id"], locator, entry["field"])
                self.claims[key].add(tuple(sorted(entry["entity_ids"])))

    def design_pins(self, eid, field):
        entity = self.entities[eid]
        prop = next((p for p in entity["properties"] if p["key"] == field), {})
        ids = list(prop.get("evidence_ids") or entity["evidence_ids"])
        for req in self.requirements:
            if req["status"] != "accepted" or eid not in req["scope_entity_ids"]:
                continue
            for v in req["values"]:
                if semantic(v["key"]) == semantic(field) and v["state"] == "known":
                    ids.extend(v["evidence_ids"] or req["evidence_ids"])
        # Applicability is established by the pinned approval/receipt and entity target.
        # These ChangeSet originals may be separate from the scene's original manifest.
        return unique_pins(
            [anchor_pin(self.docs.refs, i) for i in dict.fromkeys(ids + self.approval.get(eid, []))]
        )

    def base(self, index, entry, kind, source_id):
        ids = entry["entity_ids"]
        design_pins = unique_pins([p for eid in ids for p in self.design_pins(eid, entry["field"])])
        return {
            "finding_id": "ab-"
            + digest([self.mapping["mapping_id"], source_id, index, entry["field"], ids])[:32],
            "kind": kind,
            "field": entry["field"],
            "scope": self.mapping["scope"],
            "entity_ids": ids,
            "mapping_index": index,
            "status": "unknown",
            "expected": None,
            "observed": None,
            "delta": None,
            "unit": None,
            "tolerance": entry["tolerance"],
            "tolerance_basis": entry["tolerance_basis"],
            "reason": "준공 원문과 승인 근거를 검토하세요.",
            "next_action": "판본과 적용 대상을 확인하세요.",
            "design_evidence": design_pins,
            "asbuilt_evidence": [],
        }

    def count(self, row, entry, records, source):
        kinds = {self.entities[e]["kind"] for e in row["entity_ids"]}
        if len(kinds) != 1 or source["role"] != "quantity" or len(records) != 1:
            return unknown(
                row, "동일한 객체 종류와 적용 범위의 완전한 수량표 집계 행이 필요합니다."
            )
        pin, anchor, feature, csv = records[0]
        if not csv or csv.get("scope") != row["scope"] or csv.get("kind") not in kinds:
            return unknown(row, "준공 수량표 행의 범위·종류를 승인 설계와 확인할 수 없습니다.")
        targets = set(row["entity_ids"])
        if row["scope"] == "project":
            expected_targets = {eid for eid, e in self.entities.items() if e["kind"] in kinds}
        else:
            expected_targets = {
                x.strip() for x in csv.get("entity_ids", "").split("|") if x.strip()
            }
        if not targets or targets != expected_targets:
            return unknown(
                row, "고정된 비교 범위의 승인 객체 목록과 수량표가 일치하는지 확인해야 합니다."
            )
        attrs = feature["attributes"]
        if (
            anchor["locator_type"] == "csv_cell"
            and attrs["headers"][attrs["column"] - 1] != "quantity"
        ) or entry.get("column", "quantity") != "quantity":
            return unknown(row, "수량 열 또는 해당 수량표 전체 행을 선택하세요.")
        includes = [
            p
            for items in self.docs.inventory(source).values()
            for p, r in items
            if r.get("scope") == csv["scope"]
            and r.get("kind") == csv["kind"]
            and r.get("quantity") is not None
            and "entity_id" not in r
        ]
        if len(includes) != 1:
            row.update(kind="duplicate_item", asbuilt_evidence=unique_pins([pin] + includes))
            return unknown(
                row,
                "같은 범위·종류에 여러 집계 행이 있어 합산 범위를 확정할 수 없습니다.",
                review=True,
            )
        observed = number(csv.get("quantity"))
        if (
            observed is None
            or observed < 0
            or observed != int(observed)
            or csv.get("unit") not in ("EA", "ea", "개", "그루", "주")
        ):
            return unknown(row, "검수한 개체 수 단위와 음수가 아닌 정수 수량이 필요합니다.")
        expected = Decimal(len(targets))
        row.update(
            expected=formatted(expected),
            observed=formatted(observed),
            delta=formatted(observed - expected),
            unit="EA",
        )
        return verdict(
            row,
            abs(observed - expected) <= Decimal(entry["tolerance"]),
            "한 범위의 승인 장면 객체 수와 제출된 전체 수량표의 기재 수량을 비교했습니다.",
        )

    def presence(self, row, eid, source):
        if (
            source["role"] not in ("quantity", "specification")
            or self.docs.refs.source(source["source_version_id"])["kind"] != "csv"
        ):
            return unknown(
                row,
                "필수 ID 누락은 적용 범위와 완전성이 검수된 구조화 명세서에서만 확인할 수 있습니다.",
            )
        table = self.docs.inventory(source)
        kind = self.entities[eid]["kind"]
        scope_rows = [
            (p, r)
            for group in table.values()
            for p, r in group
            if r.get("kind") == kind and r.get("scope") == row["scope"]
        ]
        if (
            row["scope"] != "project"
            or not scope_rows
            or any(not r.get("entity_id") for _, r in scope_rows)
        ):
            return unknown(row, "전체 대상 범위와 명세서의 개별 객체 ID 목록 확인이 필요합니다.")
        matching = [p for p, r in scope_rows if r["entity_id"] == eid]
        row.update(
            expected="1",
            observed=str(len(matching)),
            delta=str(len(matching) - 1),
            unit="EA",
            asbuilt_evidence=matching or [p for p, _ in scope_rows][:2],
        )
        if len(matching) > 1:
            row["kind"] = "duplicate_item"
        return verdict(
            row,
            len(matching) == 1,
            "해당 종류의 검수된 전체 명세서 범위에서 승인 객체 ID의 등장 횟수를 확인했습니다.",
        )

    def geometry(self, row, entry, record, source):
        eid = entry["entity_ids"][0]
        if display_only(self.entities[eid]) or self.cad_registration.needs_document_controls(
            eid, source["source_version_id"]
        ):
            return unknown(row, REGISTRATION_INPUT)
        expected = self.entities[eid]["geometry"]
        actual = self.docs.location(source, record, self.frame, Decimal(entry["tolerance"]))
        row.update(expected=position(expected), unit="m")
        if not actual:
            return unknown(
                row,
                "이 준공 도면 요소에 대해 승인 설계 좌표계로 검수된 단위·평면 보정과 형상이 필요합니다.",
            )
        row["observed"] = position(actual)
        delta = distance(self.db, expected, actual)
        if delta is None:
            return unknown(row, "두 형상의 유형·유효성 또는 단위를 맞출 수 없습니다.")
        row["delta"] = formatted(delta)
        tol = Decimal(entry["tolerance"])
        if delta > tol and eid in self.previous:
            prior = distance(self.db, self.previous[eid]["geometry"], actual)
            if prior is not None and prior <= tol:
                row["kind"] = "change_omitted"
                return verdict(
                    row,
                    False,
                    "준공도형이 승인 전 위치에 남아 있습니다. 현재 승인 위치와 평면 거리 오차를 대조했습니다.",
                )
        return verdict(
            row,
            delta <= tol,
            "같은 기준면에 정합된 승인·준공 형상의 대칭 Hausdorff 거리를 비교했습니다.",
        )

    def attribute(self, row, entry, record):
        eid, field = entry["entity_ids"][0], entry["field"]
        target = self.entities[eid]
        prop = next((p for p in target["properties"] if p["key"] == field), None)
        if prop:
            expected = prop["value"] if prop["state"] == "known" else None
            unit = prop.get("unit")
        elif entry.get("landscape_record_id"):
            material = self.design.doc("landscape_records", entry["landscape_record_id"])
            expected = material["attributes"].get(field)
            unit = "m" if field.endswith("_m") else None
            for pid in material["provenance_ids"]:
                pin = self.docs.refs.doc("data_provenance_versions", pid)
                if pin["review_status"] == "verified":
                    row["design_evidence"] = unique_pins(row["design_evidence"] + [pin["source"]])
        else:
            expected, unit = None, None
        fixed_dimensions = {
            number(v["value"]) * LENGTH[v["unit"]]
            for r in self.requirements
            if r["status"] == "accepted"
            and r["strength"] == "hard"
            and eid in r["scope_entity_ids"]
            for v in r["values"]
            if v["state"] == "known"
            and v["key"] == field
            and (v.get("operator") or infer_operator(v["key"], r["text"])) == "eq"
            and v["unit"] in LENGTH
            and number(v["value"]) is not None
            and (v["evidence_ids"] or r["evidence_ids"])
        }
        if fixed_dimensions:
            if len(fixed_dimensions) != 1 or (
                expected is not None
                and (
                    unit not in LENGTH
                    or number(expected) is None
                    or number(expected) * LENGTH[unit] not in fixed_dimensions
                )
            ):
                return unknown(
                    row,
                    "승인 장면·필수 치수 간에 상충하는 값이 있습니다. 적용 기준을 확인하세요.",
                    review=True,
                )
            if expected is None:
                expected, unit = fixed_dimensions.pop(), "m"
        if expected is None:
            return unknown(
                row,
                "승인 설계에 검수된 해당 속성값이 없습니다. 미확인 표고·깊이·수종은 추정하지 않습니다.",
            )
        if unit in LENGTH:
            value = number(expected)
            if value is None:
                return unknown(row, "승인 치수와 단위를 대조할 수 없습니다.")
            expected = value * LENGTH[unit]
            row.update(expected=formatted(expected), unit="m", kind="dimension")
        elif isinstance(expected, str) and (not unit or unit in ("text", "name")):
            row.update(expected=expected, kind="specification")
        else:
            return unknown(row, "이 속성의 수치·단위 변환 기준이 없습니다.")
        actual = recorded_property(entry, record, unit)
        if not actual:
            return unknown(row, "선택한 원문에서 이 항목의 단일 값과 단위를 확인할 수 없습니다.")
        observed, actual_unit = actual
        if actual_unit == "m":
            row.update(observed=formatted(observed), delta=formatted(observed - expected))
            equal = abs(observed - expected) <= Decimal(entry["tolerance"])
        else:
            row["observed"] = observed
            equal = expected == observed
        previous = self.previous.get(eid)
        if previous and not equal:
            old = next(
                (p for p in previous["properties"] if p["key"] == field and p["state"] == "known"),
                None,
            )
            if old and actual_unit == "m" and old["unit"] in LENGTH:
                value = number(old["value"])
                if value is not None and abs(observed - value * LENGTH[old["unit"]]) <= Decimal(
                    entry["tolerance"]
                ):
                    row["kind"] = "superseded_design"
                    return verdict(
                        row,
                        False,
                        "준공 문서가 승인 이전 설계의 속성값과 일치하며 현재 승인값과 다릅니다.",
                    )
        return verdict(
            row, equal, "검수된 대상의 승인 속성과 해당 준공 원문을 같은 기준으로 대조했습니다."
        )

    def compare(self, i, entry):
        sid, field = entry["source_version_id"], entry["field"]
        source = self.sources[sid]
        kind = {"position": "position", "quantity": "quantity", "presence": "missing_item"}.get(
            field, "specification"
        )
        row = self.base(i, entry, kind, sid)
        records = self.docs.data(entry)
        row["asbuilt_evidence"] = [r[0] for r in records]
        if (
            source["parse_status"] not in ("ready", "needs_review")
            or source["coverage"] != "complete"
            or source["scope"] != row["scope"]
        ):
            return unknown(
                row,
                "원문 파싱·검수 완전성 또는 비교 범위가 부족합니다. 자료 누락 여부를 확정할 수 없습니다.",
            )
        if (
            entry["match"] == "candidate"
            or not entry["entity_ids"]
            or field != "quantity"
            and len(entry["entity_ids"]) != 1
        ):
            row["kind"] = "mapping"
            return unknown(
                row,
                entry.get("question")
                or "원문이 가리키는 승인 객체를 특정해 주세요. 동명이름과 대응 후보를 검수해야 합니다.",
                review=True,
            )
        for _, anchor, _, _ in records:
            locator = anchor["locator"]
            if anchor["locator_type"] in ("csv_cell", "csv_row"):
                locator = locator.split("C", 1)[0]
            if len(self.claims[(sid, locator, field)]) > 1:
                row["kind"] = "mapping"
                return unknown(
                    row,
                    "한 준공 원문 항목의 같은 속성이 서로 다른 설계 대상에 대응합니다. 대응을 하나로 확정하세요.",
                    review=True,
                )
        if not row["design_evidence"]:
            return unknown(row, "승인 객체 또는 정식 변경의 원문 근거가 필요합니다.")
        if any(p["source_sha256"] == source["source_sha256"] for p in row["design_evidence"]):
            return unknown(
                row,
                "동일한 원본을 승인·준공 양쪽에 사용할 수 없습니다. 독립된 준공 판본을 제출하세요.",
            )
        if field == "quantity":
            return self.count(row, entry, records, source)
        eid = entry["entity_ids"][0]
        if field == "presence":
            return self.presence(row, eid, source)
        if len(records) != 1:
            return unknown(row, "비교할 단일 원문 요소나 셀을 특정해 주세요.", review=bool(records))
        _, anchor, feature, csv = records[0]
        named = (
            set(self.entities).intersection(
                re.findall(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", anchor.get("quote") or "")
            )
            if not csv
            else set()
        )
        if feature["layer"] in self.entities and feature["layer"] != eid or named - {eid}:
            return unknown(
                row,
                "준공 요소의 레이어 또는 원문이 서로 다른 승인 객체를 가리킵니다.",
                review=True,
            )
        if csv and csv.get("scope") and csv["scope"] != source["scope"]:
            return unknown(row, "준공 원문 행에 기재된 적용 범위가 이 검토의 범위와 다릅니다.")
        if csv and csv.get("entity_id") and csv["entity_id"] != eid:
            return unknown(row, "선택한 문서 행의 객체 ID와 승인 대상이 다릅니다.", review=True)
        if entry["match"] == "exact_id" and not linked_identifier(eid, anchor, feature, csv):
            return unknown(
                row, "원문에 승인 객체와 정확히 일치하는 식별자가 없습니다.", review=True
            )
        if csv and csv.get("entity_id"):
            matches = self.docs.inventory(source)[eid]
            repeats = [
                pin
                for pin, r in matches
                if r.get("scope") == csv.get("scope")
                and (entry.get("column") or "") in r
                and r[entry["column"]].strip()
            ]
            if len(repeats) > 1:
                row.update(
                    kind="duplicate_item",
                    asbuilt_evidence=unique_pins(row["asbuilt_evidence"] + repeats),
                )
                return verdict(
                    row, False, "같은 원본에서 하나의 승인 객체·속성에 중복된 명세 행이 있습니다."
                )
        if field == "position":
            return self.geometry(row, entry, records[0], source)
        return self.attribute(row, entry, records[0])


def calculate(
    db, project, context_id, mapping, prior_scene_id=None, *, approved_evidence=None, approved_bases=None
):
    context = read_one(db, "contexts", "review_context_id", project, context_id)
    comp = Comparison(
        db, project, context, mapping, prior_scene_id, approved_evidence, approved_bases
    )
    results = [comp.compare(i, entry) for i, entry in enumerate(mapping["entries"])]
    mapped = Counter(e["source_version_id"] for e in mapping["entries"])
    for source in mapping["sources"]:
        sid = source["source_version_id"]
        if (
            not mapped[sid]
            or source["coverage"] != "complete"
            or source["parse_status"] not in ("ready", "needs_review")
        ):
            row = comp.base(
                None,
                {
                    "entity_ids": [],
                    "field": "coverage",
                    "tolerance": "0",
                    "tolerance_basis": "원문 파싱·매핑 검수 범위",
                },
                "information",
                sid,
            )
            results.append(
                unknown(
                    row,
                    "선택한 자료의 대상 매핑 또는 전체 파싱·범위 검수가 완료되지 않았습니다. "
                    + sid,
                )
            )
    return results
