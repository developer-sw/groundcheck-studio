"""Resolve reviewed support specifications and three distinct document roles."""

import csv
import re
from decimal import Decimal, localcontext
from io import StringIO

from .foundation_refs import References, invalid
from .impact_comparison import SCALES, decimal_value, text_number
from .review_snapshot import source_access

COLUMNS = {
    "order": ("procurement_item_id", "ordered_height_"),
    "quantity": ("quantity_row_id", "recorded_height_"),
}
ANNOTATION = re.compile(r"(\S+)\s+reported\s+(\S+)(?:\s+(\S+))?", re.IGNORECASE)


def measurement(
    source,
    anchor=None,
    *,
    raw=None,
    unit=None,
    baseline=None,
    column=None,
    key=None,
    reason=None,
):
    value = decimal_value(raw)
    mm = delta = None
    if not reason:
        if value is None or value < 0:
            reason = "높이 공란" if not raw else "높이 숫자 확인 필요"
        elif unit not in SCALES:
            reason = "높이 단위 미확인"
        else:
            with localcontext() as ctx:
                # Up to 30 whole and 16 fractional digits in a source value.
                ctx.prec = 55
                height = value * SCALES[unit] * 1000
                mm = text_number(height)
                if baseline is not None:
                    if baseline["mm"] is not None:
                        delta = text_number(height - Decimal(baseline["mm"]))
                    else:
                        reason = "승인 높이 미확인"
    anchor = anchor or {}
    if anchor and source["source_version_id"] != anchor["source_version_id"]:
        invalid("SOURCE_PIN_MISMATCH", "The cited location belongs to another version.")
    return {
        "source_version_id": source["source_version_id"],
        "source_sha256": source["sha256"],
        "name": source["name"],
        "evidence_id": anchor.get("evidence_id"),
        "locator": anchor.get("locator"),
        "quote": anchor.get("quote") or None,
        "page": anchor.get("page"),
        "column": column,
        "row_key": key,
        "raw": raw or None,
        "unit": unit or None,
        "mm": mm,
        "delta_mm": delta,
        "reason": reason,
    }


def rows_for(role, anchors):
    """Use the importer's logical rows and verify the value at the cited cell."""
    cells = {a["locator"]: a for a, _ in anchors if a["locator_type"] == "csv_cell"}
    key, prefix = COLUMNS[role]
    keys, values = set(), {}
    for row, attrs in anchors:
        if row["locator_type"] != "csv_row":
            continue
        headers = attrs["headers"]
        fields = [h for h in headers if h.startswith(prefix)]
        if key not in headers or "entity_id" not in headers or len(fields) != 1:
            return {}
        field = fields[0]
        data = dict(
            zip(
                headers,
                next(csv.reader(StringIO(row["quote"], newline=""), strict=True)),
                strict=True,
            )
        )
        target, rid = data["entity_id"].strip(), data[key].strip()
        if not rid or not target or rid in keys or target in values:
            invalid(
                "AMBIGUOUS_INSPECTION_ROW",
                "행 키와 대상은 각각 하나여야 합니다. 중복·누락을 확인하세요.",
            )
        keys.add(rid)
        anchor = cells.get(f"{row['locator']}C{headers.index(field) + 1}")
        if not anchor or (anchor["quote"] or "") != data[field]:
            invalid("SOURCE_PIN_MISMATCH", "검수 행과 원문 셀이 일치하지 않습니다.")
        values[target] = {
            "anchor": anchor,
            "raw": data[field],
            "unit": field[len(prefix) :],
            "key": rid,
            "column": field,
        }
    return values


def drawing_values(anchors):
    values = {}
    for anchor, _ in anchors:
        if anchor["locator_type"] != "dxf_entity":
            continue
        match = ANNOTATION.fullmatch((anchor["quote"] or "").strip())
        if match:
            target, raw, unit = match.groups()
            if target in values:
                invalid(
                    "AMBIGUOUS_INSPECTION_TEXT",
                    "같은 대상에 준공 높이 문자가 여러 개입니다.",
                )
            values[target] = {"anchor": anchor, "raw": raw, "unit": unit, "key": target}
    return values


def documents(db, p, files, targets, *, role=None, imports=None):
    """Recognise the role by schema and semantics, never by upload name."""
    ids = [f["source_version_id"] for f in files if f["kind"] in ("csv", "dxf")]
    source_access(db, p, ids)
    # A report pins the successful adapter result too, even if the bytes are re-read later.
    rows = db.execute(
        """SELECT DISTINCT ON(i.source_id) i.source_id,i.job_id,s.document
       FROM import_inputs i JOIN source_versions s ON (i.project_id,i.source_id)=(s.project_id,s.id)
       JOIN import_results r ON (i.project_id,i.job_id)=(r.project_id,r.id)
       JOIN jobs j ON (i.project_id,i.job_id)=(j.project_id,j.job_id)
       WHERE i.project_id=%s AND i.source_id=ANY(%s) AND j.status='succeeded'
       AND (%s::text[] IS NULL OR i.job_id=ANY(%s))
       ORDER BY i.source_id,i.adapter_version DESC,i.job_id""",
        (p, ids, imports, imports),
    ).fetchall()
    found, parsed = {}, {}
    for row in rows:
        s, jid = row["document"], row["job_id"]
        if role and (role == "drawing") != (s["kind"] == "dxf"):
            continue
        anchors = [
            (r["a"], r["attrs"])
            for r in db.execute(
                """
            SELECT e.document a, c.document->'feature'->'attributes' attrs
            FROM import_candidates c JOIN evidence e ON e.project_id=c.project_id
            AND e.id=c.document->'feature'->>'evidence_id'
            WHERE c.project_id=%s AND c.result_id=%s AND e.source_version_id=%s
            AND e.document->>'import_result_id'=c.result_id
            AND e.document->>'candidate_id'=c.id AND
            (e.document->>'locator_type' IN ('csv_row','csv_cell') OR e.document->>'quote' IS NOT NULL)
            """,
                (p, jid, row["source_id"]),
            )
        ]
        for kind in ("drawing",) if s["kind"] == "dxf" else COLUMNS:
            if role and role != kind:
                continue
            data = (
                drawing_values(anchors)
                if kind == "drawing"
                else rows_for(kind, anchors)
            )
            if not targets.intersection(data):
                continue
            if kind in found or any(
                f["source_version_id"] == row["source_id"] for f in found.values()
            ):
                invalid("AMBIGUOUS_DOCUMENT", "자료 역할을 한 판본에만 연결하세요.")
            found[kind] = {
                "source_version_id": row["source_id"],
                "name": s["name"],
                "sha256": s["sha256"],
                "import_result_id": jid,
            }
            parsed[kind] = (s, data)
    if len(found) != (1 if role else 3):
        invalid(
            "INSPECTION_ROLE_MISMATCH",
            "해당 역할의 자료 형식, 대상 ID 및 반입 완료 여부를 확인하세요.",
        )
    return found, parsed


def states(order, quantity, drawing):
    def compare(value):
        delta = value["delta_mm"]
        return (
            "unknown"
            if delta is None
            else ("match" if Decimal(delta) == 0 else "mismatch")
        )

    if None in (quantity["mm"], drawing["mm"]):
        completion = "unknown"
    elif Decimal(quantity["mm"]) != Decimal(drawing["mm"]):
        completion = "conflict"
    else:
        completion = compare(quantity)
    return compare(order), completion


def descends_from(refs, version, requirement, original, entity_id):
    """Follow replacements through the exact predecessor sets, including unchanged editions."""
    seen = set()
    while version and version not in seen:
        seen.add(version)
        current = refs.doc("requirement_sets", version)
        matches = [
            r
            for r in current["requirements"]
            if r["requirement_id"] == requirement
            and r["status"] == "accepted"
            and entity_id in r["scope_entity_ids"]
            and any(v["key"] == "height_m" for v in r["values"])
        ]
        if len(matches) != 1:
            return False
        if requirement == original:
            return True
        version = current.get("previous_set_version_id")
        prior = matches[0].get("supersedes_requirement_id")
        if prior and version:
            preceding = refs.doc("requirement_sets", version)
            if not any(
                r["requirement_id"] == requirement for r in preceding["requirements"]
            ):
                requirement = prior
    return False


def inspect_items(db, p, pack, context, parsed):
    refs = References(db, p, context_id=context["review_context_id"])
    graph = refs.doc("dependency_graph_versions", pack["graph_version_id"])
    requirements = refs.doc("requirement_sets", context["requirement_set_version_id"])[
        "requirements"
    ]
    items = []
    for record_id in pack["record_ids"]:
        rec = refs.doc("landscape_records", record_id)
        attrs = rec["attributes"]
        if attrs["kind"] != "support":
            continue
        eid = rec["target"]["id"]
        entity = refs.local("scene_entity", eid)
        linked = attrs.get("linked_tree_entity_id")
        pins = [refs.provenance(k)["source"] for k in rec["provenance_ids"]]
        spec = next(
            (
                pin
                for pin in pins
                if refs.source(pin["source_version_id"])["kind"] == "pdf"
            ),
            None,
        )
        if not spec:
            invalid("SPEC_REQUIRED", "검수된 명세 원문이 필요합니다.")
        source = refs.source(spec["source_version_id"])
        anchor = refs.pin(spec)
        related = measurement(source, anchor, reason="관계 근거")
        if linked:
            refs.local("scene_entity", linked)
            if not all(x in (anchor["quote"] or "") for x in (eid, linked)):
                invalid("MISSING_LINK", "부재와 연결 수목의 원문을 확인하세요.")
        citations = []
        for edge in graph["edges"]:
            if edge["from_ref"]["id"] == eid and edge["relation_type"] == "paired_spec":
                for pin in edge["evidence"]:
                    citations.append(
                        measurement(
                            refs.source(pin["source_version_id"]),
                            refs.pin(pin),
                            reason="상세도",
                        )
                    )
        criteria = [
            (r, v)
            for r in requirements
            if r["status"] == "accepted" and eid in r["scope_entity_ids"]
            for v in r["values"]
            if v["key"] == "height_m"
        ]
        rid = attrs.get("criterion_requirement_id")
        if len(criteria) == 1 and (
            not rid
            or descends_from(
                refs,
                context["requirement_set_version_id"],
                criteria[0][0]["requirement_id"],
                rid,
                eid,
            )
        ):
            r, v = criteria[0]
            evidence = v["evidence_ids"] or r["evidence_ids"]
            if (
                len(evidence) != 1
                or v["state"] != "known"
                or v.get("operator", "eq") != "eq"
            ):
                invalid(
                    "AMBIGUOUS_CRITERION", "지주 높이의 단일 승인 근거를 확인하세요."
                )
            a = refs.doc("evidence", evidence[0])
            approval = measurement(
                refs.source(a["source_version_id"]),
                a,
                raw=str(v["value"]),
                unit=v["unit"],
            )
        elif not criteria and not rid and attrs.get("height_m") is not None:
            approval = measurement(source, anchor, raw=str(attrs["height_m"]), unit="m")
        else:
            approval = measurement(
                source, anchor, reason="승인 높이 근거 누락 또는 상충"
            )
        values = {}
        for role, (doc, data) in parsed.items():
            fields = data.get(eid, {"reason": "해당 대상의 원문 행 또는 문자 없음"})
            values[role] = measurement(doc, **fields, baseline=approval)
        order_state, ab_state = states(**values)
        items.append(
            dict(
                entity_id=eid,
                label=attrs.get("support_type") or entity["label"],
                tree_id=linked,
                relation=related,
                approval=approval,
                **values,
                order_state=order_state,
                ab_state=ab_state,
                references=citations,
            )
        )
    return items
