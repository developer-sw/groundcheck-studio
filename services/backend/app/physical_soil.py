"""Compare surveyed soil with the registered rootball and in-scope structural depth caps."""

from .cad_registration import REGISTRATION_INPUT
from .physical_common import feature
from .spatial_rules import Evaluation

FORMULA = "유효 토심 = min(확인된 위치별 조사 토심, 해당 범위에 등록된 슬래브별 토심 상한). 유효 토심 ≥ 필요 근분 깊이."


def soil(db, project, docs):
    scene = docs["scene"]
    check = Evaluation(db, project, docs["context"], scene, docs["catalog"])
    trees = [e for e in check.objects if e["kind"] == "tree"]
    if not trees:
        return [
            feature(
                "effective_soil_depth_m",
                "수목별 유효 토심",
                None,
                "m",
                FORMULA,
                missing=["위치와 수종이 등록된 수목"],
            )
        ]
    # Reuse the same evidence- and coverage-aware survey interpretation as F-13.
    check.soil(
        {
            "rule_id": "analysis.soil",
            "evaluator_key": "soil_depth",
            "scope_kinds": ["tree"],
            "parameters": [],
            "evidence_ids": [],
            "enforcement": "advisory",
            "severity": "warning",
        },
        survey_kinds={"zone", "planting_area", "lawn"},
    )
    limits = docs["analysis_profile"].get("slab_limits", [])
    zones = {s["zone_entity_id"]: check.by_id.get(s["zone_entity_id"]) for s in limits}
    covers = {
        (row["left_id"], row["right_id"])
        for row in check.pairs(trees, [z for z in zones.values() if z])
        if row["covered"]
    }
    results = []
    for found in check.findings:
        tree = next(e for e in trees if e["entity_id"] in found["entity_ids"])
        ids = [tree["entity_id"], *(eid for eid in found["entity_ids"] if eid != tree["entity_id"])]
        surveys = [check.by_id[eid]["geometry"] for eid in ids[1:]]
        sources = set(found["evidence_ids"])
        needed, surveyed = found["threshold_value"], found["measured_value"]
        missing = list(found["missing_inputs"])
        assumptions = [
            "등록된 조사구역과 인공지반 토심 상한에 대한 기획 비교. 구조 하중 검토 자료는 별도입니다."
        ]
        if surveyed is not None:
            assumptions.append(f"확인된 조사 토심 {surveyed:g} m.")
        caps = []
        unknown_cap = False
        for s in limits:
            zid = s["zone_entity_id"]
            if not zones[zid]:
                missing.append("슬래브 적용구역의 확인된 평면 범위")
                sources.update(s["evidence_ids"])
                unknown_cap = True
                continue
            if check.registration.needs_controls((tree["entity_id"], zid)):
                missing.append(REGISTRATION_INPUT)
                ids.append(zid)
                sources.update(s["evidence_ids"])
                sources.update(zones[zid]["evidence_ids"])
                unknown_cap = True
                continue
            if (tree["entity_id"], zid) not in covers:
                continue
            zone = zones[zid]
            ids.append(zid)
            sources.update(s["evidence_ids"])
            sources.update(zone["evidence_ids"])
            if zone["geometry"] not in surveys:
                surveys.append(zone["geometry"])
            maximum = s["max_soil_depth_m"]
            if maximum is None:
                missing.append(f"{zone['label']} 인공지반의 확인된 토심 상한")
                unknown_cap = True
            else:
                caps.append(maximum)
                assumptions.append(f"{zone['label']} 인공지반의 등록 토심 상한 {maximum:g} m.")
        effective = None if surveyed is None or unknown_cap else min([surveyed, *caps])
        outcome = (
            "unknown"
            if missing or effective is None or needed is None
            else ("pass" if effective >= needed else "fail")
        )
        results.append(
            feature(
                "effective_soil_depth_m",
                f"{tree['label']} 유효 토심",
                effective,
                "m",
                FORMULA,
                entity_ids=ids,
                geometry=tree["geometry"],
                overlays=surveys,
                evidence_ids=sources,
                assumptions=assumptions,
                missing=missing,
                outcome=outcome,
                threshold=needed,
            )
        )
    return results
