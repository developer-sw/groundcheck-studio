"""Evaluate each actual preview with the same versioned spatial and business engines."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import impact_jobs, impact_pins, physical_profiles, spatial_jobs, spatial_rules
from .alternative_engine import design_key, geometry, registered_site
from .cad_registration import REGISTRATION_INPUT, CadRegistration, cad_scene
from .requirement_conflicts import action, infer_operator
from .store import Problem, checked, digest, finite, insert_row

# Fixed reference magnitudes, independent of which candidates happen to be displayed.
# Compact monotone normalization handles outliers without clipping every large value to the same score.
SCALES = {
    key: {"direction": direction, "scale": scale, "unit": unit}
    for key, direction, scale, unit in [
        ("moved_count", "min", 1, "EA"),
        ("movement_m", "min", 1, "m"),
        ("path_paving", "min", 100, "m2"),
        ("canopy_area_m2", "max", 100, "m2"),
        ("effective_width_m", "max", 1, "m"),
        ("walk_connected", "max", 1, "ratio"),
        ("walk_detour_m", "min", 10, "m"),
        ("facility_access_distance_m", "min", 10, "m"),
        ("planting_area_m2", "max", 100, "m2"),
        ("finish_delta_days", "min", 1, "day"),
        ("normal_change_cost", "min", 1, "통화 미확인"),
        ("early_extra_cost", "min", 1, "통화 미확인"),
        ("late_extra_cost", "min", 1, "통화 미확인"),
        ("potential_avoidance", "max", 1, "통화 미확인"),
    ]
}
MONEY = {
    "normal_change_cost": {"normal_before", "normal_after"},
    "early_extra_cost": {"early"},
    "late_extra_cost": {"late"},
    "potential_avoidance": {"early", "late"},
}


def _price_basis(outcome, key):
    if not outcome:
        return None
    econ = outcome["economics"]
    rows = [r for r in econ["lines"] if r["role"] in MONEY[key]]
    dates = {r["as_of"] for r in rows}
    scopes = {r["included_scope"] for r in rows}
    if not rows and key == "normal_change_cost":
        priced = [r for r in econ["quantity_changes"] if r["unit_price"] is not None]
        dates = {r["as_of"] for r in priced}
        scopes = {r["price_scope"] for r in priced}
    if (
        not econ["currency"]
        or not econ["scope"]
        or len(dates) != 1
        or not all(dates)
        or not scopes
        or not all(scopes)
    ):
        return None
    return (
        econ["currency"],
        econ["scope"],
        next(iter(dates)),
        tuple(sorted(scopes)),
        econ["rounding_rule"],
    )


def scales_for(candidates):
    scales = SCALES.copy()
    for key in MONEY:
        bases = {
            _price_basis(c.get("impact"), key)
            for c in candidates
            if c["constraint_status"] != "violated"
        }
        if len(bases) == 1 and None not in bases:
            currency = next(iter(bases))[0]
            scales[key] = {
                **SCALES[key],
                "unit": currency,
                "scale": 1_000_000 if currency == "KRW" else 1_000,
            }
    return scales


PROFILE_WEIGHTS = {
    "minimal_change": {"moved_count": 1, "movement_m": 1},
    "green_shade": {"canopy_area_m2": 1, "planting_area_m2": 1},
    "walk_access": {"effective_width_m": 1, "walk_connected": 1},
}


def default_weights(profiles):
    weights = {}
    for profile in profiles:
        if profile not in PROFILE_WEIGHTS:
            raise Problem(422, "GENERATION_OBJECTIVE", "Select a registered objective profile.")
        for key, amount in PROFILE_WEIGHTS[profile].items():
            weights[key] = weights.get(key, 0) + amount
    return weights


def compare(candidates, weights):
    selected = {k: v for k, v in weights.items() if type(v) in (int, float) and finite(v) and v > 0}
    if (
        not selected
        or set(weights) - SCALES.keys()
        or any(type(v) not in (int, float) or not finite(v) or v < 0 for v in weights.values())
    ):
        raise Problem(
            422, "GENERATION_WEIGHTS", "Choose at least one positive weight for registered metrics."
        )
    maximum = max(selected.values())
    selected = {key: value / maximum for key, value in selected.items()}
    scales = scales_for(candidates)
    vectors = {}
    for c in candidates:
        if c["constraint_status"] != "satisfied":
            continue
        values = {m["key"]: m for m in c["metrics"]}
        vector = {}
        for key in selected:
            m, norm = values.get(key), scales[key]
            if not m or m["value"] is None or m["state"] == "unknown" or m["unit"] != norm["unit"]:
                break
            value = m["value"]
            scaled = 0.5 + 0.5 * value / (abs(value) + norm["scale"])
            vector[key] = scaled if norm["direction"] == "max" else 1 - scaled
        if len(vector) == len(selected):
            vectors[c["alternative_id"]] = vector
    comparable = len(vectors) == len(
        [c for c in candidates if c["constraint_status"] != "violated"]
    )
    result = []
    for c in candidates:
        cid = c["alternative_id"]
        vec = vectors.get(cid)
        score = (
            sum(vec[k] * w for k, w in selected.items()) / sum(selected.values()) if vec else None
        )
        dominated = bool(vec) and any(
            all(other[k] >= vec[k] for k in selected) and any(other[k] > vec[k] for k in selected)
            for oid, other in vectors.items()
            if oid != cid
        )
        result.append(
            {
                "alternative_id": cid,
                "score": score,
                "pareto": not dominated if vec and comparable else None,
            }
        )
    return result


def _spatial(db, project, branch, actor, docs, kind, *, analyzer=None):
    jid = str(uuid4())
    context = docs["context"]["review_context_id"]
    baseline = docs.get("baseline_context", {}).get("review_context_id")
    cad = cad_scene(docs["scene"]) or cad_scene(docs.get("baseline_scene"))
    run = {
        "project_id": project,
        "id": jid,
        "kind": kind,
        "actor": actor,
        "branch_id": branch,
        "context_id": context,
        "baseline_id": baseline,
        "analyzer_key": analyzer,
        "fingerprint": {
            "engine": spatial_jobs.ENGINE[kind] + ("." + analyzer if analyzer else ""),
            "engine_version": spatial_jobs.engine_version(db, analyzer, cad=cad),
            "schema_version": "1.1" if cad else "1.0",
            "model_id": None,
            "prompt_version": None,
            "input_sha256": digest(docs),
            "execution_mode": "local_rules",
        },
    }
    result = spatial_jobs.compute(db, project, run, docs)
    insert_row(
        db,
        "jobs",
        {
            "project_id": project,
            "job_id": jid,
            "review_context_id": context,
            "kind": kind,
            "status": "succeeded",
            "attempt": 1,
        },
    )
    insert_row(db, "spatial_runs", {**run, "fingerprint": Jsonb(run["fingerprint"])})
    insert_row(
        db, "spatial_results", {"project_id": project, "run_id": jid, "document": Jsonb(result)}
    )
    return result


def _scenario(body, docs, context_id):
    matches = []
    old = {e["entity_id"]: e for e in docs["baseline_scene"]["entities"]}
    current = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    changed = {k for k in old.keys() | current.keys() if old.get(k) != current.get(k)}
    for binding in body.get("economic_scenarios", []):
        eid, key = binding["entity_id"], binding["property_key"]
        if eid not in old or eid not in current:
            raise Problem(
                422,
                "CROSS_PROJECT_REFERENCE",
                "Economic scenario target is absent from this scene.",
            )
        before, after = spatial_rules.prop(old[eid], key), spatial_rules.prop(current[eid], key)

        # A per-specification estimate cannot price another object's move or
        # an extra unpriced operation. The default P3 quantity calculation
        # still runs for the real diff and reports any missing inputs.
        def other_props(obj, excluded):
            return {p["key"]: p for p in obj["properties"] if p["key"] != excluded}

        if (
            changed == {eid}
            and old[eid]["geometry"] == current[eid]["geometry"]
            and other_props(old[eid], key) == other_props(current[eid], key)
            and before
            and after
            and before["value"] != after["value"]
            and after["state"] == "known"
            and after["value"] == binding["property_value"]
        ):
            matches.append(binding["scenario"])
    if len(matches) > 1:
        raise Problem(
            422, "AMBIGUOUS_SCENARIO", "Multiple economic scenarios match this candidate's changes."
        )
    if not matches:
        return None
    scenario = matches[0].copy()
    for key in ("early_goal", "late_goal"):
        if scenario[key] == "candidate":
            scenario[key] = context_id
    return scenario


def _impact(
    db,
    project,
    actor,
    branch,
    branch_version,
    body,
    preview,
    basis_id,
    docs,
    base_quantity,
    quantity,
    checks,
    analyses,
):
    base, candidate = docs["baseline_context"], docs["context"]
    request = {
        key: preview[key]
        for key in (
            "base_review_context_id",
            "candidate_review_context_id",
            "change_set_id",
            "preview_id",
            "payload_sha256",
            "candidate_sha256",
        )
    }
    scenario = _scenario(body, docs, candidate["review_context_id"])
    request.update(
        impact_basis_version_id=basis_id,
        base_quantity_run_id=base_quantity["quantity_run_id"],
        candidate_quantity_run_id=quantity["quantity_run_id"],
        check_run_ids=[checks["check_run_id"]],
        analysis_run_ids=[a["analysis_run_id"] for a in analyses],
    )
    if scenario:
        request["economic_scenario"] = scenario
    checked("CreateChangeImpactRun", request)
    pinned = {
        "branch_id": branch,
        "branch_version": branch_version,
        "head_revision_id": base["scene_revision_id"],
        "active_review_context_id": base["review_context_id"],
        "active_impact_basis_version_id": basis_id,
    }
    pins, reports = impact_pins.resolve(
        db, project, request, f'"{branch_version}"', generation_branch=pinned
    )
    jid = str(uuid4())
    fp = {
        "engine": impact_jobs.ENGINE,
        "engine_version": impact_jobs.VERSION,
        "schema_version": "1.0",
        "model_id": None,
        "prompt_version": None,
        "execution_mode": "local_rules",
        "input_sha256": digest({"project_id": project, "pins": pins, "scenario": scenario}),
    }
    run = {
        "project_id": project,
        "id": jid,
        "actor": actor,
        "branch_id": branch,
        "base_context_id": base["review_context_id"],
        "candidate_context_id": candidate["review_context_id"],
        "preview_id": preview["preview_id"],
        "basis_id": basis_id,
        "pins": pins,
        "scenario": scenario,
        "fingerprint": fp,
    }
    result = impact_jobs.calculate(db, project, run)
    insert_row(
        db,
        "jobs",
        {
            "project_id": project,
            "job_id": jid,
            "review_context_id": candidate["review_context_id"],
            "kind": impact_jobs.KIND,
            "status": "succeeded",
            "attempt": 1,
        },
    )
    insert_row(
        db,
        "change_impact_runs",
        {
            **run,
            "fingerprint": Jsonb(fp),
            "pins": Jsonb(pins),
            "scenario": Jsonb(scenario) if scenario is not None else None,
        },
    )
    for identifier, (role, _) in reports.items():
        insert_row(
            db,
            "change_impact_spatial_refs",
            {"project_id": project, "run_id": jid, "spatial_id": identifier, "role": role},
        )
    insert_row(
        db,
        "change_impact_results",
        {"project_id": project, "run_id": jid, "document": Jsonb(result)},
    )
    return jid, result


def _metric(key, value, unit, definition, missing=(), state=None):
    return {
        "key": key,
        "value": value,
        "unit": unit,
        "definition": definition,
        "state": state or ("unknown" if value is None else "computed"),
        "missing_inputs": list(missing) if value is None else [],
    }


def _area_metric(key, rows, field, definition):
    if not rows:
        return _metric(
            key,
            None,
            "m2",
            definition,
            ["해당 범위의 검수된 면적 산출 행 또는 검수된 부재 없음 근거"],
        )
    if any(r["unit"] != "m2" or r[field] is None for r in rows):
        notes = sorted({note for r in rows for note in r["warnings"]})
        return _metric(
            key,
            None,
            "m2",
            definition,
            notes or ["m² 기준의 검수된 경계·설계 폭과 동일한 산출 범위"],
        )
    # A documented group with zero measured quantity is different from no inventory.
    return _metric(key, round(sum(r[field] for r in rows), 6), "m2", definition)


def _facility_access(docs, registration):
    entities = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    facilities = [e for e in entities.values() if e["kind"] == "facility"]
    surfaces = {
        sid
        for route in docs["analysis_profile"].get("walk_routes", [])
        for sid in route["surface_entity_ids"]
    }
    formula = "등록 시설 형상과 검수한 통행면 사이 최근접 평면거리의 최대값. 점 형상은 기준점. 출입구·단차는 별도 확인."
    if not facilities or not surfaces or surfaces - entities.keys():
        return _metric(
            "facility_access_distance_m", None, "m", formula, ["등록 시설과 경로별 검수한 통행면"]
        )
    surface_ids = sorted(surfaces)
    if registration and registration.needs_controls(
        [*(e["entity_id"] for e in facilities), *surface_ids]
    ):
        return _metric("facility_access_distance_m", None, "m", formula, [REGISTRATION_INPUT])
    from shapely.strtree import STRtree

    index = STRtree([geometry(entities[sid]) for sid in surface_ids])
    distances = []
    for facility in facilities:
        geom = geometry(facility)
        distances.append(geom.distance(index.geometries[index.nearest(geom)]))
    return _metric("facility_access_distance_m", max(distances), "m", formula)


def _metrics(docs, quantity, features, impact, registration):
    current = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    base = {e["entity_id"]: e for e in docs["baseline_scene"]["entities"]}
    changes = [
        k for k in base.keys() & current.keys() if current[k]["geometry"] != base[k]["geometry"]
    ]
    distances = [
        geometry(base[k]).centroid.distance(geometry(current[k]).centroid) for k in changes
    ]
    moves = [d for d in distances if d > 1e-8]
    result = [
        *(m for m in quantity["metrics"] if m["key"] != "path_paving"),
        _metric(
            "added_count",
            len(current.keys() - base.keys()),
            "EA",
            "기준 장면에 없는 후보 객체 ID 수",
        ),
        _metric(
            "removed_count",
            len(base.keys() - current.keys()),
            "EA",
            "후보에서 사라진 기준 객체 ID 수",
        ),
        _metric("moved_count", len(moves), "EA", "기준 대비 평면 중심 위치가 달라진 고유 객체 수"),
        _metric("movement_m", sum(moves), "m", "이동 객체의 기준·후보 평면 중심 사이 거리 합"),
        _facility_access(docs, registration),
    ]
    planting = [r for r in quantity["rows"] if r["category"] in {"lawn", "planting_area"}]
    paving = [r for r in quantity["rows"] if r["category"] == "path_paving"]
    for key, group, label in (
        ("planting_area_m2", planting, "식재·잔디 영역 개별 면적"),
        ("path_paving", paving, "포장 개략 면적"),
    ):
        result.append(
            _area_metric(
                key, group, "quantity", f"E07 수량 행의 {label} 합. 산식·제외 범위는 각 행 기준."
            )
        )
        result.append(
            _area_metric(
                key + "_delta", group, "delta", f"같은 산출 범위의 후보·기준 {label} 차이 합"
            )
        )
    for key, unit, label in [
        ("canopy_area_m2", "m2", "대상 구역의 수관 합집합 면적"),
        ("effective_width_m", "m", "등록된 모든 보행 구간 중 최소 유효폭"),
        ("walk_connected", "ratio", "등록 보행 경로 중 연결된 경로 비율"),
        ("walk_detour_m", "m", "등록 보행 경로 가운데 장애물 때문에 증가한 최대 우회 거리"),
    ]:
        selected = [
            f["metric"]
            for f in features
            if f["metric"]["key"] == key and not f.get("external_provenance")
        ]
        values = [m["value"] for m in selected]
        if not values or None in values:
            missing = sorted({x for m in selected for x in m["missing_inputs"]})
            result.append(
                _metric(key, None, unit, label, missing or ["활성 분석 프로필과 검수된 공간 입력"])
            )
        else:
            value = (
                sum(values) / len(values)
                if key == "walk_connected"
                else max(values)
                if key == "walk_detour_m"
                else min(values)
            )
            result.append(
                _metric(
                    key,
                    value,
                    unit,
                    label,
                    state="assumed"
                    if any(m["state"] == "assumed" for m in selected)
                    else "computed",
                )
            )
    widths = [
        spatial_rules.metric(spatial_rules.prop(e, "width_m"), "m")
        for e in current.values()
        if e["kind"] == "path"
    ]
    result.append(
        _metric(
            "design_width_m",
            min(widths) if widths and None not in widths else None,
            "m",
            "등록 경로 중 최소 설계 폭",
            ["경로별 검수한 설계 폭 및 단위"],
        )
    )
    days = impact and impact["schedule"]["finish_delta_days"]
    result.append(
        _metric(
            "finish_delta_days",
            float(days) if days is not None else None,
            "day",
            "후보 공정 종료일과 기준 종료일의 차이",
            ["같은 범위의 검수된 공정·후보별 작업량"],
        )
    )
    econ = impact["economics"] if impact else {}
    amounts = {
        "normal_change_cost": econ.get("normal_change"),
        "early_extra_cost": econ.get("early", {}).get("total"),
        "late_extra_cost": econ.get("late", {}).get("total"),
        "potential_avoidance": econ.get("potential_avoidance"),
    }
    definitions = {
        "normal_change_cost": "검수된 후보 정상 계획비 − 기준 계획비",
        "early_extra_cost": "동일 목표의 조기 발견 추가비 합계",
        "late_extra_cost": "동일 목표의 늦은 발견 추가비 합계",
        "potential_avoidance": "같은 비교 조건에서 늦은 발견 추가비 − 조기 발견 추가비 (가정)",
    }
    for key, amount in amounts.items():
        missing = []
        if not _price_basis(impact, key):
            missing.append("검수된 단가 통화·날짜·근거와 비용 포함 범위")
        if moves and not econ.get("lines"):
            missing.append("이동에 필요한 시공·이식 작업 등의 비용 근거")
        if key != "normal_change_cost" and econ.get("comparison_reasons"):
            missing.extend(econ["comparison_reasons"])
        if amount is None and not missing:
            missing.append("대상의 비용 행·규격·수량과 완전한 소계")
        result.append(
            _metric(
                key,
                float(amount) if amount is not None and not missing else None,
                econ.get("currency") or "통화 미확인",
                definitions[key],
                missing,
            )
        )
    return result


def _hard_properties(docs, findings):
    """Include approved typed conditions outside E07's registered path/count evaluators."""
    entities = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    original = {e["entity_id"]: e for e in docs["baseline_scene"]["entities"]}
    for req in docs["requirement_set"]["requirements"]:
        if req["status"] != "accepted" or req["strength"] != "hard":
            continue
        rid = req["requirement_id"]
        for i, val in enumerate(req["values"] or [{}]):
            key = val.get("key", "")
            if key.removeprefix("min_").removeprefix("max_").removesuffix("_mm").removesuffix(
                "_m"
            ) in {
                "width",
                "tree_count",
                "retained_tree_count",
                "facility_count",
            } and any(rid in f.get("requirement_ids", []) for f in findings):
                continue
            for eid in req["scope_entity_ids"] or [None]:
                e = entities.get(eid)
                actual = spatial_rules.prop(e, design_key(val)) if e else {}
                unit = val.get("unit")
                left = spatial_rules.metric(actual, "m" if unit in {"mm", "m"} else unit)
                right = spatial_rules.metric(val, "m" if unit in {"mm", "m"} else unit)
                compared_unit = "m" if unit in {"mm", "m"} else unit
                op = val.get("operator") or infer_operator(key, req["text"])
                if not key and eid and action(req) in {"유지", "삭제"}:
                    left = (
                        int(e == original.get(eid) and e is not None)
                        if action(req) == "유지"
                        else int(e is None)
                    )
                    right, op, compared_unit = 1, "eq", "count"
                unknown = left is None or right is None
                findings.append(
                    {
                        "finding_id": digest([docs["context"]["review_context_id"], rid, i, eid]),
                        "rule_id": rid,
                        "evaluator_key": "approved_property",
                        "enforcement": "hard",
                        "severity": "blocking",
                        "outcome": "unknown"
                        if unknown
                        else "pass"
                        if spatial_rules.COMPARE[op](left, right)
                        else "fail",
                        "entity_ids": [eid] if e else [],
                        "message": f"승인 요구 · {req['text']}",
                        "geometry": e["geometry"] if e else None,
                        "measured_value": left,
                        "threshold_value": right,
                        "delta": None if unknown else left - right,
                        "unit": compared_unit,
                        "requirement_ids": [rid],
                        "evidence_ids": sorted(
                            spatial_rules.evidence(req) | set(actual.get("evidence_ids", []))
                        ),
                        "missing_inputs": ["요구사항의 적용 객체·정량 판정 근거"]
                        if unknown
                        else [],
                    }
                )


def assess(db, project, branch, actor, body, preview, basis_id, *, branch_version):
    """All artifacts participate in the owning generation worker's fenced transaction."""
    cid, base = preview["candidate_review_context_id"], preview["base_review_context_id"]
    docs = spatial_jobs.inputs(db, project, cid, base)
    current = {k: v for k, v in docs.items() if not k.startswith("baseline_")}
    checks = _spatial(db, project, branch, actor, current, spatial_jobs.CHECK)
    quantity = _spatial(db, project, branch, actor, docs, spatial_jobs.QUANTITY)
    analyses = []
    for key in sorted(docs["analysis_profile"]["enabled_analyzers"]):
        physical = physical_profiles.enrich(db, project, dict(current), key)
        analyses.append(
            _spatial(db, project, branch, actor, physical, spatial_jobs.PHYSICAL, analyzer=key)
        )
    impact_id, impact = None, None
    if basis_id is not None:
        base_docs = spatial_jobs.inputs(db, project, base, None)
        base_quantity = _spatial(db, project, branch, actor, base_docs, spatial_jobs.QUANTITY)
        impact_id, impact = _impact(
            db,
            project,
            actor,
            branch,
            branch_version,
            body,
            preview,
            basis_id,
            docs,
            base_quantity,
            quantity,
            checks,
            analyses,
        )
    features = [f for a in analyses for f in a["features"]]
    findings = list(checks["findings"])
    _hard_properties(docs, findings)
    blocking = [f for f in findings if f["enforcement"] == "hard"]
    environmental = [
        f
        for f in features
        if f["metric"]["key"] in {"effective_width_m", "walk_connected", "effective_soil_depth_m"}
        and f["threshold_value"] is not None
        and not f.get("external_provenance")
    ]
    violated = [f for f in (*blocking, *environmental) if f["outcome"] == "fail"]
    # E07 carries the versioned enforcement level. An advisory soil screening with
    # missing survey data stays unknown in the vector and features; it cannot
    # promote or demote a separately confirmed mandatory width/count decision.
    unknown = [f for f in blocking if f["outcome"] == "unknown"]
    messages = [f.get("message", f.get("label", "")) for f in violated]
    reg = (
        CadRegistration(db, project, docs["context"], docs["scene"])
        if cad_scene(docs["scene"])
        else None
    )
    missing_site = (
        registered_site(docs["scene"]["entities"], preview["changed_entity_ids"], reg) is None
    )
    if missing_site:
        messages.append("같은 좌표계로 검수된 부지 경계가 없어 부지 포함 여부는 미확인입니다.")
        if reg:
            messages.append(REGISTRATION_INPUT)
    if not basis_id:
        messages.append(
            "활성 업무 기준과 검수된 연관 그래프·단가·공정 입력이 없어 경제·공정은 미산정입니다."
        )
    return {
        "constraint_status": "violated"
        if violated
        else "unknown"
        if unknown or missing_site
        else "satisfied",
        "unmet_requirement_ids": sorted(
            {r for f in violated for r in f.get("requirement_ids", [])}
        ),
        "warnings": list(dict.fromkeys(messages)),
        "metrics": _metrics(docs, quantity, features, impact, reg),
        "findings": findings,
        "analyses": features,
        "quantity_rows": quantity["rows"],
        "impact_run_id": impact_id,
        "impact": impact,
    }
