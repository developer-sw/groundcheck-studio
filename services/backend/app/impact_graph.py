"""Trace actual preview edits through a published graph, retaining the original evidence."""

from collections import defaultdict, deque
from decimal import Decimal

from .foundation_graph import node
from .impact_comparison import Sources, decimal_value, metric, text_number
from .store import digest, read_one, scene

EDGE_LIMIT = 2048
DEPTH_LIMIT = 32


def display(value):
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return text_number(Decimal(str(value)))
    if isinstance(value, dict) and ("coordinates" in value or "rings" in value):
        return f"{value['type']} · {digest(value)[:12]}"
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return ", ".join(value)
    return digest(value)


def field_changes(before, after):
    """Keep source/quality-only edits distinct from dimensional edits and stable entity identity."""
    result = []
    for eid in sorted(before.keys() | after.keys()):
        result.extend(entity_changes(eid, before.get(eid), after.get(eid)))
    return result


def entity_changes(eid, old, new):
    result = []
    label = (new or old)["label"]

    def emit(field, a, b, unit=None, a_refs=(), b_refs=()):
        result.append(
            {
                "entity_id": eid,
                "label": label,
                "field": field,
                "before": display(a),
                "after": display(b),
                "unit": unit,
                "before_evidence_ids": list(a_refs),
                "after_evidence_ids": list(b_refs),
            }
        )

    if old is None or new is None:
        emit(
            "existence",
            eid if old else None,
            eid if new else None,
            None,
            (old or {}).get("evidence_ids", []),
            (new or {}).get("evidence_ids", []),
        )
        return result
    for field in sorted((old.keys() | new.keys()) - {"properties", "entity_id"}):
        if old.get(field) != new.get(field):
            emit(
                field,
                old.get(field),
                new.get(field),
                None,
                old["evidence_ids"],
                new["evidence_ids"],
            )
    old_props = {p["key"]: p for p in old["properties"]}
    new_props = {p["key"]: p for p in new["properties"]}
    for key in sorted(old_props.keys() | new_props.keys()):
        a, b = old_props.get(key, {}), new_props.get(key, {})
        if a == b:
            continue
        refs = a.get("evidence_ids", []), b.get("evidence_ids", [])
        if not a or not b or a.get("value") != b.get("value") or a.get("unit") != b.get("unit"):
            unit = b.get("unit") or a.get("unit")
            a_value, b_value = a.get("value"), b.get("value")
            if a and b and a["unit"] != b["unit"]:
                unit = None
                a_value, b_value = f"{a_value} {a['unit']}", f"{b_value} {b['unit']}"
            emit(key, a_value, b_value, unit, *refs)
        elif a["state"] != b["state"]:
            emit(key + ".state", a["state"], b["state"], None, *refs)
        else:
            emit(key + ".evidence_ids", *refs, None, *refs)
    return result


def ref(kind, identifier, version):
    return {"kind": kind, "id": identifier, "version_id": version}


def distinct(items, key):
    return list({key(item): item for item in items}.values())


class Trace:
    def __init__(
        self, sources, graph, parent, basis, graph_scene, after, limit, continuous, check_findings
    ):
        self.sources = sources
        self.basis = basis
        self.graph_scene = graph_scene
        self.after = after
        self.continuous = continuous
        self.edges = defaultdict(list)
        for edge in graph["edges"]:
            if edge["review_status"] == "verified":
                self.edges[node(edge["from_ref"])].append(edge)
        for edge in parent.get("edges", []):
            if edge["review_status"] == "candidate":
                self.edges[node(edge["from_ref"])].append(edge)
        self.entries = {}
        self.limit = limit
        self.examined = 0
        self.skipped = set()
        self.check_findings = check_findings

    def record(
        self, cause, route, target, evidence, status="review", *, observation_id=None, **info
    ):
        scope = self.basis["scope"]
        key = (node(target), status, info.get("criterion_field"), scope, observation_id)
        if key not in self.entries:
            self.entries[key] = {
                "status": status,
                "target": target,
                "target_label": target["id"],
                "scope": scope,
                "criterion_field": None,
                "criterion_operator": None,
                "expected": None,
                "observed": None,
                "difference": None,
                "unit": None,
                "quantity": None,
                "quantity_unit": None,
                "entity_ids": [],
                "cause_entity_ids": [],
                "paths": [],
                "evidence": [],
                "reason": "검수한 관계가 변경된 속성의 적용 범위를 연결합니다.",
                "next_action": "연관 대상과 원문을 검토하세요.",
                **info,
            }
        item = self.entries[key]
        source, field = cause["entity_id"], cause["field"]
        entity_ids = [
            a["id"]
            for edge in route
            for a in (edge["from_ref"], edge["to_ref"])
            if a["kind"] == "scene_entity"
        ]
        item["entity_ids"] = list(dict.fromkeys(item["entity_ids"] + [source] + entity_ids))
        item["cause_entity_ids"] = list(dict.fromkeys(item["cause_entity_ids"] + [source]))
        steps = [
            {k: e[k] for k in ("edge_id", "relation_type", "from_ref", "to_ref")} for e in route
        ]
        path = {"source_entity_id": source, "source_field": field, "steps": steps}
        if path not in item["paths"]:
            item["paths"].append(path)
        pins = evidence + [p for edge in route for p in edge["evidence"]]
        item["evidence"] = distinct(
            item["evidence"] + pins, lambda p: (p["source_version_id"], p["evidence_id"])
        )

    def relevant(self, edge, field, related_id):
        triggers = [f.removeprefix("properties.") for f in edge["trigger_fields"]]
        if field in triggers or field == "existence":
            return True
        if edge["relation_type"] == "quantity_link" and "quantity" in triggers:
            # The measured quantity need not have changed for its original schedule row
            # to document the changed specification. Match its exact entity and column.
            target = edge["to_ref"]
            if target["kind"] == "document_row" and edge["review_status"] == "verified":
                _, _, row = self.sources.row(target)
                return row.get("entity_id") == related_id and any(
                    metric(c) == metric(field) for c in row
                )
        return False

    def check_rules(self, cause, route, rule_ids):
        edge = route[-1]
        ids = {r["id"] for r in (edge["from_ref"], edge["to_ref"]) if r["kind"] == "scene_entity"}
        can_trace = True
        for rid in rule_ids:
            target = ref("rule", rid, self.sources.refs.context["rule_pack_version_id"])
            rule = self.sources.refs.resolve(target)
            # E07 owns rule calculations. Match the pinned candidate result
            # to the rule and a local object rather than re-evaluating it here.
            rows = [
                f
                for f in self.check_findings
                if f["rule_id"] == rid and ids.intersection(f["entity_ids"])
            ]
            if not rows:
                self.record(
                    cause,
                    route,
                    target,
                    [self.sources.pin(i, design=True) for i in rule["evidence_ids"]],
                    "missing",
                    reason="이 대상과 관계 규칙에 대응하는 후보 장면의 E07 검사 결과가 없습니다.",
                    next_action="같은 후보 검토 맥락으로 공간 검사를 실행한 뒤 연결해 주세요.",
                )
                can_trace = False
            for f in rows:
                status = {
                    "pass": "match",
                    "fail": "mismatch",
                    "unknown": "missing",
                    "not_applicable": "review",
                }[f["outcome"]]
                self.record(
                    cause,
                    route,
                    target,
                    [self.sources.pin(i, design=True) for i in f["evidence_ids"]],
                    status,
                    observation_id=f["finding_id"],
                    target_label=rid,
                    criterion_field=f["evaluator_key"],
                    expected=display(f["threshold_value"]),
                    observed=display(f["measured_value"]),
                    difference=display(f["delta"]),
                    unit=f["unit"],
                    reason=f["message"],
                    next_action=" · ".join(f["missing_inputs"])
                    or "고정된 E07 공간 검사 결과를 확인하세요.",
                )
                if f["outcome"] in ("unknown", "not_applicable"):
                    can_trace = False
        return can_trace

    def walk(self, cause):
        root = ref("scene_entity", cause["entity_id"], self.graph_scene)
        if not self.edges.get(node(root)):
            self.skipped.add(
                f"{root['id']} · {cause['field']} · 기준 그래프에 이 객체의 출발 관계가 없습니다."
            )
            return
        queue = deque([(root, cause["field"], (), frozenset())])
        visited = set()
        while queue:
            source, field, prefix, inherited = queue.popleft()
            state = (node(source), field, inherited)
            if state in visited:
                continue
            visited.add(state)
            if (
                source["kind"] == "scene_entity"
                and source["id"] not in self.continuous
                and self.edges[node(source)]
            ):
                self.record(
                    cause,
                    prefix,
                    source,
                    [],
                    "missing",
                    reason="그래프 기준 장면에서 현재 기준 장면까지 동일 객체의 이력이 이어지지 않습니다.",
                    next_action="삭제·재생성 또는 신규 객체의 관계를 다시 검수하세요.",
                )
                continue
            for edge in self.edges[node(source)]:
                if edge["scope"] != self.basis["scope"]:
                    continue
                if self.examined >= self.limit or len(prefix) >= DEPTH_LIMIT:
                    self.skipped.add(
                        f"{cause['entity_id']} · {edge['edge_id']} → {edge['to_ref']['id']} · 탐색 한도"
                    )
                    continue
                self.examined += 1
                if not self.relevant(edge, field, source["id"]):
                    continue
                target = edge["to_ref"]
                route = (*prefix, edge)
                if any(e["edge_id"] == edge["edge_id"] for e in prefix):
                    continue
                if edge["review_status"] == "candidate":
                    self.record(
                        cause,
                        route,
                        target,
                        [],
                        "unverified",
                        reason="이 관계는 발행 당시 미확정 후보였습니다.",
                        next_action="원문과 적용 대상을 확인하고 새 그래프에서 검수하세요.",
                    )
                    continue
                if edge["rule_ids"] and not self.check_rules(cause, route, edge["rule_ids"]):
                    continue
                ids = inherited | frozenset(edge["requirement_ids"])
                if target["kind"] == "scene_entity" and (
                    target["id"] not in self.after or target["id"] not in self.continuous
                ):
                    self.record(
                        cause,
                        route,
                        target,
                        [],
                        "missing",
                        reason="관계 대상이 삭제되었거나 동일한 버전 이력을 확인할 수 없습니다.",
                        next_action="객체 ID와 관계 기준을 다시 대조하세요.",
                    )
                    continue
                kind = edge["relation_type"]
                if target["kind"] == "procurement_item" and kind == "procurement_link":
                    target = self.sources.canonical_row_target(target)
                    if cause["entity_id"] not in self.after:
                        self.record(
                            cause,
                            route,
                            target,
                            [],
                            reason="삭제된 객체의 발주 적용 범위를 재검토해야 합니다.",
                        )
                    else:
                        for check_field in edge["trigger_fields"]:
                            info = self.sources.order(
                                source["id"], target, check_field.removeprefix("properties."), ids
                            )
                            self.record(cause, route, target, **info)
                    continue
                if target["kind"] == "document_row" and kind == "quantity_link":
                    target = self.sources.canonical_row_target(target)
                    pin, _, row = self.sources.row(target)
                    qty = decimal_value(row.get("quantity"))
                    valid = (
                        row.get("entity_id") == source["id"]
                        and qty is not None
                        and qty >= 0
                        and row.get("unit")
                    )
                    self.record(
                        cause,
                        route,
                        target,
                        [pin],
                        "review" if valid else "missing",
                        target_label=row.get("quantity_row_id") or target["id"],
                        quantity=text_number(qty) if valid else None,
                        quantity_unit=row["unit"] if valid else None,
                        reason="연결된 원문 수량표의 해당 부재 행입니다."
                        if valid
                        else "수량표의 객체·수량·단위 확인이 필요합니다.",
                    )
                    continue
                label = (
                    self.after.get(target["id"], {}).get("label")
                    if target["kind"] == "scene_entity"
                    else None
                )
                self.record(cause, route, target, [], target_label=label or target["id"])
                if target["kind"] == "scene_entity":
                    scoped = self.sources.scoped(target["id"], ids)
                    for req in scoped:
                        req_ref = ref(
                            "requirement",
                            req["requirement_id"],
                            self.sources.refs.context["requirement_set_version_id"],
                        )
                        self.record(
                            cause,
                            route,
                            req_ref,
                            [self.sources.pin(e, design=True) for e in req["evidence_ids"]],
                            target_label=req["text"],
                            reason="관계에 연결된 대상별 승인 요구입니다.",
                        )
                    fields = {v["key"] for req in scoped for v in req["values"]}
                    if kind == "located_in":
                        fields = {"geometry"}
                    elif kind == "requires_review" and not fields:
                        # Surface verified downstream order records even when
                        # the required design criterion is still missing.
                        fields.update(
                            f
                            for e in self.edges[node(target)]
                            if e["review_status"] == "verified"
                            and e["relation_type"] == "procurement_link"
                            for f in e["trigger_fields"]
                        )
                    if field in {v["key"] for v in self.after[target["id"]]["properties"]}:
                        fields.add(field)
                else:
                    fields = {field}
                for next_field in sorted(fields):
                    queue.append((target, next_field, route, ids))


def analyze(
    db,
    project,
    base_context,
    candidate_context,
    preview,
    basis,
    graph,
    economic_input,
    *,
    record_ids=(),
    check_runs=(),
    limit=EDGE_LIMIT,
):
    before, after = (
        {e["entity_id"]: e for e in scene(db, project, ctx["scene_revision_id"])["entities"]}
        for ctx in (base_context, candidate_context)
    )
    changes = field_changes(before, after)
    parent = {}
    if graph.get("parent_graph_version_id"):
        parent = read_one(
            db, "dependency_graph_versions", "id", project, graph["parent_graph_version_id"]
        )["document"]
    sources = Sources(db, project, graph, candidate_context, economic_input, record_ids)
    anchor = sources.refs.context["scene_revision_id"]
    # A deleted ID reintroduced on a later revision has no continuous identity
    # for this graph, even if the name, shape and ID text happen to match.
    continuous = {
        r["entity_id"]
        for r in db.execute(
            """
        WITH RECURSIVE lineage AS (
          SELECT scene_revision_id,parent_revision_id FROM scenes WHERE project_id=%s AND scene_revision_id=%s
          UNION ALL SELECT s.scene_revision_id,s.parent_revision_id FROM scenes s JOIN lineage l
          ON s.scene_revision_id=l.parent_revision_id WHERE s.project_id=%s AND l.scene_revision_id<>%s)
        SELECT m.entity_id FROM scene_entities m JOIN lineage USING(scene_revision_id)
        WHERE m.project_id=%s GROUP BY m.entity_id HAVING count(*)=(SELECT count(*) FROM lineage)
        AND EXISTS (SELECT 1 FROM lineage WHERE scene_revision_id=%s)""",
            (project, base_context["scene_revision_id"], project, anchor, project, anchor),
        )
    }
    findings = [
        f
        for r in check_runs
        if r["review_context_id"] == candidate_context["review_context_id"]
        and r["status"] == "succeeded"
        for f in r["findings"]
    ]
    findings += preview["local_findings"]
    trace = Trace(
        sources,
        graph,
        parent,
        basis,
        anchor,
        after,
        limit,
        continuous,
        distinct(findings, lambda f: f["finding_id"]),
    )
    for change in changes:
        trace.walk(change)
    findings = list(trace.entries.values())
    return {
        "changes": changes,
        "findings": findings,
        "coverage": {
            "complete": not trace.skipped
            and not any(f["status"] in ("unverified", "missing") for f in findings),
            "examined_edges": trace.examined,
            "limit": limit,
            "unreviewed": sorted(trace.skipped),
        },
    }
