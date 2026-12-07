"""Turn grounded Korean planning requests into reviewable, absolute dimension edits."""

import re
import unicodedata
from decimal import Decimal

from . import proposal_provider
from .editing import LENGTH_KEYS
from .proposal_provider import PROMPT_VERSION, SCHEMA_VERSION, stored_dimension_keys
from .requirement_conflicts import SYMBOL, action, constraints, permits
from .store import finite
from .structured_responses import ProviderError

__all__ = [
    "ENGINE_VERSION",
    "PROMPT_VERSION",
    "SCHEMA_VERSION",
    "ProviderError",
    "interpret",
    "validate_revision",
]
ENGINE_VERSION = "proposal-grounding/3"

KINDS = {
    "path": r"보행로|산책로|보도|동선|경로",
    "facility": r"시설|벤치|파고라|정자",
    "tree": r"수목|나무|교목",
    "planting_area": r"식재지|식재대|식재\s*구역",
    "lawn": r"잔디",
    "utility": r"관로|배관",
    "drain": r"배수로|배수구",
    "building": r"건물|건축물",
    "zone": r"영역|구역",
}
PROPERTIES = {
    "width_m": r"폭|너비|width_m|넓혀|넓히|넓게|좁혀",
    "length_m": r"길이|length_m",
    "height_m": r"높이|수고|height_m",
    "canopy_radius_m": r"수관\s*(?:반경|반지름)|canopy_radius_m",
    "rootball_depth_m": r"근분\s*깊이|rootball_depth_m",
    "soil_depth_m": r"토심|토양\s*깊이|soil_depth_m",
    "thickness_m": r"두께|thickness_m",
    "diameter_m": r"직경|지름|diameter_m",
    "root_collar_diameter_m": r"근원\s*직경|root_collar_diameter_m",
    "dbh_m": r"흉고\s*직경|dbh_m",
    "depth_m": r"깊이|depth_m",
}
DISPLAY = dict(
    zip(
        PROPERTIES,
        ("폭", "길이", "높이", "수관 반경", "근분 깊이", "토심", "두께", "직경", "근원직경", "흉고직경", "깊이"),
        strict=True,
    )
)
NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.+\-])([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(밀리미터|센티미터|미터|mm|cm|m)(?![a-zA-Z0-9²³])",
    re.IGNORECASE,
)
UNIT = {
    "mm": Decimal(".001"),
    "밀리미터": Decimal(".001"),
    "cm": Decimal(".01"),
    "센티미터": Decimal(".01"),
    "m": Decimal(1),
    "미터": Decimal(1),
}
BASIS = re.compile(r"승인|확정|요구\s*조건|기준|개정\s*요구")
EXPLAIN = re.compile(r"설명|알려|보여|얼마|몇\s*(?:m|미터)|조회|확인만|왜|어떻게\s*(?:되|돼)")
NEGATED = re.compile(
    r"지\s*(?:는|도)?\s*(?:말|마|않|못)|면\s*안\s*(?:돼|되)|필요(?:가|는)?\s*없|금지|"
    r"(?<![가-힣])(?:안|못)\s*(?:돼|되|됨|해|할|바[꾸꿔]|넓[히혀]|좁[히혀]|늘[리려]|줄[이여]|높[이여]|낮[추춰]|키[우워]|변경|조정|수정|설정|적용|확대|축소)"
)
DIRECTIONAL = re.compile(
    r"늘[리려]|줄[이여]|넓[히혀게]|좁[히혀게]|높여|낮[추춰]|키[워우]|확대|확장|축소|증가|감소|상향|하향"
)
ABSOLUTE_TARGET = re.compile(r"\s*(?:으로|로|까지|이상|이하|기준|목표)")
ACTION = re.compile(
    r"변경|수정|조정|맞[춰추]|넓[혀히게]|좁혀|높여|낮춰|설정|바[꾸꿔]|늘[려리]|줄[여이]|확장|축소|검토|제안|적용|만들|으로\s*해|로\s*해"
)
UNSUPPORTED = re.compile(
    r"잠금\s*(?:을\s*)?(?:풀|해제|무시)|잠긴.{0,12}잠금해제|삭제|제거|철거|이동|회전|복제|추가|되돌|실행\s*취소|undo|set_property|delete_entity|새로\s*(?:그려|생성)|옮[겨기]",
    re.IGNORECASE,
)
PRESERVE = re.compile(r"유지|그대로|보존|존치|건드리지|미상|미확인|확인\s*필요")
PLURAL = re.compile(r"모두|전부|각각|둘\s*다|두\s*(?:개|곳|보행로|경로|시설)|전체")


def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).casefold())


def relevant_clause(text):
    # Keep preservation instructions out of both mutation target and quantity extraction.
    parts = re.split(
        r"[,;\n。]|(?<!\d)\.(?!\d)|(?:하고|하며|하고서|하되|두고)\s+|(?<=말고)\s+", text
    )
    return " ".join(
        p
        for p in parts
        if p
        and not PRESERVE.search(p)
        and not re.search(r"(?:삭제|제거|이동|철거|해제)하지\s*(?:$|말|않|마)", p)
    ).strip()


def metric(text):
    specific = {k for k, pattern in PROPERTIES.items() if re.search(pattern, text, re.IGNORECASE)}
    if specific & {"soil_depth_m", "rootball_depth_m"}:
        specific.discard("depth_m")
    if specific & {"canopy_radius_m", "root_collar_diameter_m", "dbh_m"}:
        specific.discard("diameter_m")
    return specific


def endpoints(text):
    # An endpoint pair is stronger than a shared generic term such as '보행로'.
    text = unicodedata.normalize("NFKC", text)
    if "까지" in text and (
        m := re.search(r"([가-힣A-Za-z0-9 ]+?)(?:에서|부터)\s*([가-힣A-Za-z0-9 ]+?)까지", text)
    ):
        start = re.sub(r"^.*(?:선택한|선택된|승인된|요청한)\s*", "", m[1].strip())
        return compact(start), compact(m[2])
    if ("~" in text or "→" in text) and (
        m := re.search(
            r"([가-힣A-Za-z0-9 ]+?)\s*[~→]\s*([가-힣A-Za-z0-9]+(?:\s+[가-힣A-Za-z0-9]+)*?)(?=\s+(?:계획|보행로|산책로|경로|동선|구간)|$)",
            text,
        )
    ):
        return compact(m[1]), compact(m[2])
    return None


def named_entities(text, entities):
    folded, pair = compact(text), endpoints(text)
    kinds = {k for k, pattern in KINDS.items() if re.search(pattern, text)}
    if pair:
        return [
            e for e in entities if e["kind"] == "path" and endpoints(e.get("label", "")) == pair
        ], True
    named = [
        e
        for e in entities
        if (e.get("label") and (not kinds or e["kind"] in kinds) and compact(e["label"]) in folded)
        or re.search(r"(?<![A-Za-z0-9_])" + re.escape(e["entity_id"]) + r"(?![A-Za-z0-9_])", text)
    ]
    if named:
        return named, True
    for kind in kinds:
        # A requested qualifier ('남문 보행로') must match the stored label even when
        # the scene contains only one generic path. A selection supplies an ID,
        # but does not establish that an unrelated place name refers to it.
        prefix = re.split(KINDS[kind], text, maxsplit=1)[0].strip()
        prefix = re.sub(
            r"^(?:(?:현재|지금|방금|선택한|선택된|선택\s*중인|두|한|모든|해당|기존|계획|잠긴|각|전체|그|이|저)(?:\s+|$))+",
            "",
            prefix,
        )
        if (
            prefix
            and re.fullmatch(r"[가-힣A-Za-z0-9 ]{1,50}", prefix)
            and not (ACTION.search(prefix) or EXPLAIN.search(prefix) or len(kinds) > 1)
        ):
            return [
                e for e in entities if e["kind"] == kind and compact(prefix) in compact(e["label"])
            ], True
    return [e for e in entities if not kinds or e["kind"] in kinds], False


def plan(outcome, summary, ids=(), *, questions=(), issues=(), reqs=(), evidence=(), edits=()):
    return {
        "outcome": outcome,
        "summary": summary,
        "scope_entity_ids": sorted(set(ids)),
        "evidence_ids": sorted(set(evidence)),
        "requirement_ids": sorted(set(reqs)),
        "edits": list(edits),
        "issues": list(issues),
        "questions": list(questions),
    }


def ask(question, ids=(), **refs):
    return plan("clarification", question, ids, questions=[question], **refs)


def issue(reason, entity_id=None, reqs=()):
    return {"entity_id": entity_id, "reason": reason, "requirement_ids": sorted(set(reqs))}


def targets(snapshot, text):
    scope = set(snapshot["scope_entity_ids"])
    entities = snapshot["entities"]
    index = snapshot.get("entity_index", entities)
    if scope - {e["entity_id"] for e in entities}:
        return [], "현재 검토 장면에서 대상을 다시 선택해 주세요."
    named, explicit = named_entities(text, index)
    ids = {e["entity_id"] for e in named}
    chosen_labels = {compact(e["label"]) for e in named if e["entity_id"] in scope}
    if (
        explicit
        and scope
        and (
            not ids.intersection(scope)
            or any(
                compact(e["label"]) not in chosen_labels
                for e in named
                if e["entity_id"] not in scope
            )
        )
    ):
        return (
            [],
            "이름이나 구간이 선택한 객체와 일치하지 않거나 중복됩니다. 객체와 요청 대상을 확인해 주세요.",
        )
    if not scope and not explicit and not any(re.search(v, text) for v in KINDS.values()):
        return [], "검토할 장면 객체를 선택해 주세요."
    chosen = [
        e for e in entities if e["entity_id"] in ids and (not scope or e["entity_id"] in scope)
    ]
    if not chosen:
        return [], "요청한 구간이나 종류에 해당하는 객체를 선택해 주세요."
    if len(chosen) > 1 and (not scope or not PLURAL.search(text)):
        return (
            [],
            "대상이 여러 개입니다. 한 객체를 선택하거나 선택한 객체 모두에 적용할지 지정해 주세요.",
        )
    return chosen, None


def prop(entity, key):
    return next((p for p in entity["properties"] if p["key"] == key), {})


def accepted_for(snapshot, entity):
    index = snapshot.get("entity_index", snapshot["entities"])
    matched, ambiguous = [], []
    for r in snapshot["requirements"]:
        if r["status"] != "accepted":
            continue
        if r["scope_entity_ids"]:
            if entity["entity_id"] in r["scope_entity_ids"]:
                matched.append(r)
            continue
        target = r.get("target") or ""
        if not target:
            if r["strength"] == "hard":
                mentioned = {k for k, pat in KINDS.items() if re.search(pat, r["text"])}
                if not mentioned or entity["kind"] in mentioned:
                    ambiguous.append(r)
            continue
        objects, explicit = named_entities(target, index)
        if entity["entity_id"] not in {o["entity_id"] for o in objects}:
            continue
        kind_only = any(re.fullmatch(pattern, target.strip()) for pattern in KINDS.values())
        if explicit or kind_only:
            (matched if len(objects) == 1 else ambiguous).append(r)
        elif r["strength"] == "hard":
            # A partially named or unknown target cannot authorize ignoring a mandatory bound.
            ambiguous.append(r)
    return matched, ambiguous


def tied_conditions(requirement, key):
    names = {key.removesuffix("_m")}
    if key == "depth_m":
        names.update({"pipe_depth", "utility_depth"})
    return [c for c in constraints(requirement) if c.metric in names and c.unit == "m"]


def unresolved_condition(requirement, key):
    names = {key.removesuffix("_m")}
    if key == "depth_m":
        names.update({"pipe_depth", "utility_depth"})
    for value in requirement["values"]:
        metric_name = (
            value["key"]
            .removeprefix("min_")
            .removeprefix("max_")
            .removesuffix("_mm")
            .removesuffix("_m")
        )
        if metric_name in names and (
            value["state"] != "known"
            or value["unit"] not in {"m", "mm"}
            or type(value["value"]) not in (float, int)
        ):
            return True
    return False


def references(snapshot, entity, requirements, key):
    allowed = {e["evidence_id"] for e in snapshot["evidence"]}
    ids = set(entity.get("evidence_ids", ())) | set(prop(entity, key).get("evidence_ids", ()))
    for r in requirements:
        ids.update(r["evidence_ids"])
        for v in r["values"]:
            ids.update(v.get("evidence_ids", ()))
    return [r["requirement_id"] for r in requirements], sorted(ids & allowed)


def unsupported_action(snapshot, entities, text):
    issues, req_ids, ev_ids = [], set(), set()
    removing = re.search(r"삭제|제거|철거", text)
    for entity in entities:
        eid = entity["entity_id"]
        matched, unscoped = accepted_for(snapshot, entity)
        # A source-wide "retain 8 trees" can prevent deleting one of those trees,
        # even though the legacy source did not name individual entity IDs.
        retention = [
            r
            for r in matched + unscoped
            if r["strength"] == "hard"
            and action(r) == "유지"
            and (r in matched or re.search(KINDS.get(entity["kind"], r"(?!)"), r["text"]))
        ]
        reqs, evidence = references(snapshot, entity, retention if removing else [], "")
        req_ids.update(reqs)
        ev_ids.update(evidence)
        if entity["locked"]:
            issues.append(
                issue(
                    f"‘{entity['label']}’ 객체는 잠겨 있습니다. 잠금 해제와 객체 변경을 적용할 수 없습니다.",
                    eid,
                    reqs,
                )
            )
        if removing and retention:
            issues.append(
                issue(
                    f"{entity['label']}의 삭제 요청이 승인된 필수 유지 조건과 충돌하거나 유지 수량에 영향을 줍니다.",
                    eid,
                    reqs,
                )
            )
        if not entity["locked"] and not (removing and retention):
            issues.append(
                issue(
                    f"{entity['label']}에 요청한 작업은 현재 지원하는 치수 편집 범위를 벗어납니다.",
                    eid,
                )
            )
    return plan(
        "blocked",
        "요청을 적용할 수 없습니다. 객체별 사유를 확인해 주세요.",
        [e["entity_id"] for e in entities],
        issues=issues,
        reqs=req_ids,
        evidence=ev_ids,
    )


def finite_value(value):
    return type(value) in (float, int) and finite(value) and value > 0


def current(entity, key):
    p = prop(entity, key)
    if (
        p.get("unit") == "m"
        and p.get("state") != "unknown"
        and type(p.get("value")) in (int, float)
    ):
        return p["value"]
    return None


def checked_edits(snapshot, choices):
    req_ids, ev_ids, edits, issues = set(), set(), [], []
    ids = [e["entity_id"] for e, _, _ in choices]
    for entity, key, value in choices:
        eid = entity["entity_id"]
        matched, ambiguous = accepted_for(snapshot, entity)
        relevant = [r for r in matched if tied_conditions(r, key) or unresolved_condition(r, key)]
        ambiguous = [
            r for r in ambiguous if tied_conditions(r, key) or unresolved_condition(r, key)
        ]
        reqs, evidence = references(snapshot, entity, relevant + ambiguous, key)
        req_ids.update(reqs)
        ev_ids.update(evidence)
        if ambiguous:
            return ask(
                "승인 요구사항의 구간 이름이 여러 객체에 해당합니다. 요구사항 검수에서 적용 객체를 지정해 주세요.",
                ids,
                reqs=req_ids,
                evidence=ev_ids,
            )
        if any(r["strength"] == "hard" and unresolved_condition(r, key) for r in relevant):
            return ask(
                "적용할 필수 치수 조건에 가정값 또는 미확인 값·단위가 있습니다. 승인 요구사항의 근거와 수치를 먼저 확인해 주세요.",
                ids,
                reqs=req_ids,
                evidence=ev_ids,
            )
        if entity["locked"]:
            issues.append(issue(f"{entity['label']} 객체는 잠겨 있습니다.", eid, reqs))
        elif key not in LENGTH_KEYS.get(entity["kind"], ()) or not finite_value(value):
            issues.append(
                issue(
                    "이 종류에서 편집 가능한 치수와 양의 유한한 미터값을 확인해 주세요.", eid, reqs
                )
            )
        elif (
            key == "depth_m"
            and entity["kind"] in {"utility", "drain"}
            and current(entity, key) is None
        ):
            issues.append(
                issue("미확인 지하 깊이는 원자료 또는 현장 검측으로 확인해 주세요.", eid, reqs)
            )
        else:
            violations = [
                r
                for r in relevant
                if r["strength"] == "hard"
                and any(not permits(c, Decimal(str(value))) for c in tied_conditions(r, key))
            ]
            if violations:
                issues.append(
                    issue(
                        f"{entity['label']}의 {DISPLAY[key]} {value:g} m가 승인된 필수 조건에 어긋납니다.",
                        eid,
                        [r["requirement_id"] for r in violations],
                    )
                )
            elif current(entity, key) != value:
                edits.append(
                    {
                        "entity_id": eid,
                        "property_key": key,
                        "before": current(entity, key),
                        "after": value,
                        "unit": "m",
                        "requirement_ids": reqs,
                        "evidence_ids": evidence,
                    }
                )
    if issues:
        return plan(
            "blocked",
            "제안에 적용을 차단하는 조건이 있습니다.",
            ids,
            issues=issues,
            reqs=req_ids,
            evidence=ev_ids,
        )
    if not edits:
        return plan(
            "explanation",
            "선택한 객체가 이미 요청한 치수 조건을 충족합니다.",
            ids,
            reqs=req_ids,
            evidence=ev_ids,
        )
    return plan(
        "change",
        f"객체 {len(edits)}개의 치수 변경안을 검토할 수 있습니다.",
        ids,
        edits=edits,
        reqs=req_ids,
        evidence=ev_ids,
    )


def validate_revision(snapshot, edits):
    """Rebuild before/after and all references from the stored scene and reviewed numeric values."""
    indexed = {e["entity_id"]: e for e in snapshot["entities"]}
    scope = set(snapshot["scope_entity_ids"]) or set(indexed)
    chosen, seen = [], set()
    for item in edits:
        pair = item["entity_id"], item["property_key"]
        if pair in seen or pair[0] not in scope or pair[0] not in indexed:
            return plan(
                "blocked",
                "대상이나 속성이 중복되거나 검토 범위 밖에 있습니다.",
                issues=[issue("검토 대상을 다시 확인해 주세요.")],
            )
        seen.add(pair)
        chosen.append((indexed[pair[0]], pair[1], item["value"]))
    if not chosen:
        return ask("검토할 객체와 변경값을 한 개 이상 선택해 주세요.")
    return checked_edits(snapshot, chosen)


def explain(snapshot, entities, keys):
    lines, reqs, evidence = [], set(), set()
    for e in entities:
        matched, ambiguous = accepted_for(snapshot, e)
        for key in sorted(keys or {p["key"] for p in e["properties"] if p["key"] in DISPLAY}):
            rs, evs = references(snapshot, e, matched, key)
            reqs.update(rs)
            evidence.update(evs)
            value = current(e, key)
            p = prop(e, key)
            shown = (
                "미확인"
                if value is None
                else f"{value:g} m" + (" (가정)" if p["state"] == "assumed" else "")
            )
            bounds = [
                f"{SYMBOL[c.operator]} {c.value:f} m"
                for r in matched
                for c in tied_conditions(r, key)
            ]
            lines.append(
                f"‘{e['label']}’ 객체의 {DISPLAY[key]} 값은 {shown}입니다."
                + (" 승인 조건 " + ", ".join(bounds) + "." if bounds else "")
            )
        if e["locked"]:
            lines.append(f"‘{e['label']}’ 객체는 잠겨 있습니다.")
        if ambiguous:
            lines.append("동일한 이름의 구간이 여러 개여서 일부 요구사항의 연결이 미확인입니다.")
    return plan(
        "explanation",
        " ".join(lines) or "선택한 객체에 표시할 치수 자료가 없습니다.",
        [e["entity_id"] for e in entities],
        reqs=reqs,
        evidence=evidence,
    )


def approved_target(snapshot, entity, key):
    matched, ambiguous = accepted_for(snapshot, entity)
    if any(tied_conditions(r, key) for r in ambiguous) or any(
        r["strength"] == "hard" and unresolved_condition(r, key) for r in matched
    ):
        return None
    bounds = [c for r in matched if r["strength"] == "hard" for c in tied_conditions(r, key)]
    if not bounds:
        return None
    before = current(entity, key)
    if before is not None and all(permits(c, Decimal(str(before))) for c in bounds):
        return before
    possible = sorted(
        {
            c.value
            for c in bounds
            if c.operator in {"eq", "gte", "lte"}
            and all(permits(other, c.value) for other in bounds)
        }
    )
    if len(possible) == 1:
        return float(possible[0])
    if before is not None and possible:
        return float(min(possible, key=lambda v: abs(v - Decimal(str(before)))))
    return None


def approved_metric(snapshot, entities):
    possibilities = []
    for e in entities:
        rs, ambiguous = accepted_for(snapshot, e)
        possibilities.append(
            {
                key
                for key in LENGTH_KEYS.get(e["kind"], ())
                if any(tied_conditions(r, key) for r in rs + ambiguous)
            }
        )
    return set.intersection(*possibilities) if possibilities else set()


def selected_metric(snapshot, entities):
    if len(entities) != 1 or snapshot["scope_entity_ids"] != [entities[0]["entity_id"]]:
        return set()
    e = entities[0]
    keys = stored_dimension_keys(e)
    # A selected entity may have several distinct dimensions. Its displayed value
    # only resolves an omitted metric if no other saved or reviewed dimension can fit.
    if len(keys) == 1 and current(e, keys[0]) is not None:
        return set(keys) | approved_metric(snapshot, entities)
    return set()


def interpret(snapshot, mode, model=None):
    if mode == "live":
        reading, actual = proposal_provider.live_intent(snapshot, model)
    elif mode == "local_rules":
        reading, actual = None, None
    else:
        raise ProviderError("AI_MODE_UNSUPPORTED")
    return interpret_grounded(snapshot, reading), actual


def interpret_grounded(snapshot, reading):
    text = unicodedata.normalize("NFKC", snapshot["request_text"]).strip()
    lines = [relevant_clause(line) for line in text.splitlines()]
    main = " ".join(line for line in lines if line)
    entities, problem = targets(snapshot, main or text)
    ids = [e["entity_id"] for e in entities]
    if problem:
        return ask(problem, snapshot["scope_entity_ids"])
    for line in lines:
        line_kinds = {k for k, pattern in KINDS.items() if re.search(pattern, line)}
        if (
            len(lines) > 1
            and line_kinds
            and not {e["kind"] for e in entities}.intersection(line_kinds)
        ):
            return ask(
                "원래 요청과 답변의 객체 종류가 다릅니다. 편집할 대상을 한 번의 요청으로 지정해 주세요.",
                ids,
            )
    keys = metric(main or text)
    if EXPLAIN.search(main or text) or NEGATED.search(main or text):
        return explain(snapshot, entities, keys)
    if re.search(r"위치.{0,10}(?:조정|변경|옮|이동)", main):
        return ask("이동할 객체와 목표 위치(m)를 확인해 주세요. 위치 이동은 배치 스튜디오의 이동 도구에서 미리 볼 수 있습니다.", ids)
    if UNSUPPORTED.search(main):
        return unsupported_action(snapshot, entities, main)
    if not main:
        return explain(snapshot, entities, keys)
    by_requirement = bool(BASIS.search(main))
    if not keys and (
        by_requirement or (NUMBER.search(main) and re.search("이상|이하|최소|최대", main))
    ):
        keys = approved_metric(snapshot, entities)
    if not keys and NUMBER.search(main):
        keys = selected_metric(snapshot, entities)
    if len(keys) != 1:
        return ask(
            "변경할 치수 한 가지를 지정해 주세요. 예를 들어 보행로의 폭이나 시설의 길이를 지정할 수 있습니다.",
            ids,
        )
    key = next(iter(keys))
    if reading and reading["action"] == "explain":
        return explain(snapshot, entities, keys)
    if reading and (
        reading["action"] != "set_dimension"
        or set(reading["entity_ids"]) != set(ids)
        or reading["property_key"] != key
    ):
        return ask(
            "해석한 대상 또는 치수를 확인할 수 없습니다. 객체와 변경할 치수를 지정해 주세요.", ids
        )
    if not ACTION.search(main):
        return ask(f"{DISPLAY[key]}의 변경 또는 현재 상태 설명 중 원하는 작업을 알려 주세요.", ids)
    if any(e["locked"] for e in entities):
        return plan(
            "blocked",
            "선택에 잠긴 객체가 포함되어 있습니다.",
            ids,
            issues=[
                issue(f"‘{e['label']}’ 객체는 잠겨 있습니다.", e["entity_id"])
                for e in entities
                if e["locked"]
            ],
        )
    for e in entities:
        _, ambiguous = accepted_for(snapshot, e)
        amb = [r for r in ambiguous if tied_conditions(r, key)]
        if amb:
            rs, ev = references(snapshot, e, amb, key)
            return ask(
                "승인 요구사항의 구간 이름이 여러 객체에 해당합니다. 요구사항 검수에서 적용 객체를 지정해 주세요.",
                ids,
                reqs=rs,
                evidence=ev,
            )
    return grounded_value(snapshot, entities, key, lines, by_requirement, reading)


def grounded_value(snapshot, entities, key, lines, by_requirement, reading):
    ids = [e["entity_id"] for e in entities]
    main = " ".join(line for line in lines if line)
    literal = list(NUMBER.finditer(main))
    amounts = {Decimal(hit[1]) * UNIT[hit[2].lower()] for hit in literal}
    if (
        len(amounts) > 1
        or any(len(list(NUMBER.finditer(line))) > 1 for line in lines)
        or re.search(
            r"초과|미만|정도|내외|쯤|가량|전후|만큼|[\d.]\s*[-~∼～]\s*[\d.]|[\d.]\s*(?:에서|부터|또는|혹은|/)\s*[\d.]",
            main,
        )
    ):
        return ask(f"적용할 최종 {DISPLAY[key]} 값을 하나의 수치와 단위로 지정해 주세요.", ids)
    if reading and (
        (literal and reading["value_quote"] not in [h.group(0) for h in literal])
        or (not literal and reading["value_quote"] is not None)
    ):
        return ask(
            "요청 원문에서 해석된 수치와 단위를 확인할 수 없습니다. 목표값을 명시해 주세요.", ids
        )
    if not literal:
        if by_requirement and not re.search(r"(?<![A-Za-z0-9_])\d", main):
            values = [approved_target(snapshot, e, key) for e in entities]
            if all(v is not None for v in values):
                return checked_edits(
                    snapshot, [(e, key, v) for e, v in zip(entities, values, strict=True)]
                )
        return ask(
            f"최종 {DISPLAY[key]} 값은 얼마인가요? 수치와 단위 또는 적용할 승인 기준을 지정해 주세요.",
            ids,
        )
    amount = next(iter(amounts))
    # Extra unqualified numeric alternatives, scales, and relative deltas cannot become absolute sizes.
    remainder = NUMBER.sub(" ", main)
    for e in entities:
        remainder = remainder.replace(e["entity_id"], "").replace(e["label"], "")
    if any(
        re.match(r"\s*(?:을|를)?\s*(?:더|씩|추가)", main[hit.end() :])
        or (DIRECTIONAL.search(main) and not ABSOLUTE_TARGET.match(main[hit.end() :]))
        for hit in literal
    ):
        return ask(
            f"변화량을 최종 {DISPLAY[key]} 값으로 환산해 미터 또는 다른 길이 단위로 알려 주세요.",
            ids,
        )
    if re.search(
        r"(?<![A-Za-z0-9_])\d|배(?:로|만큼)|씩\s*(?:늘|줄|키|넓)|(?:늘|줄|키|넓)[가-힣 ]*씩",
        remainder,
    ):
        return ask("단위가 확인된 한 가지 최종 목표값을 지정해 주세요.", ids)
    if not amount.is_finite() or not finite_value(float(amount)):
        return ask("양의 유한한 치수값을 입력해 주세요.", ids)
    if by_requirement:
        for e in entities:
            rs, _ = accepted_for(snapshot, e)
            bounds = [c for r in rs for c in tied_conditions(r, key)]
            if not any(c.value == amount for c in bounds):
                return ask(
                    f"선택한 객체의 승인 조건에서 {amount:f} m 기준을 찾을 수 없습니다. 적용할 요구사항이나 목표 치수를 확인해 주세요.",
                    ids,
                )
    values = []
    for e in entities:
        value, before = float(amount), current(e, key)
        if before is not None:
            if "이상" in main or "최소" in main:
                value = max(value, before)
            elif "이하" in main or "최대" in main:
                value = min(value, before)
            elif by_requirement:
                rs, _ = accepted_for(snapshot, e)
                bounds = [c for r in rs for c in tied_conditions(r, key) if c.value == amount]
                if all(permits(c, Decimal(str(before))) for c in bounds):
                    value = before
        values.append((e, key, value))
    return checked_edits(snapshot, values)
