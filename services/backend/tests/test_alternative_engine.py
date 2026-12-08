"""Synthetic generation, business inputs and spatial review in disposable PostGIS schemas."""

from copy import deepcopy

import pytest

from services.backend.app import alternative_engine, alternative_metrics, worker
from services.backend.app.physical_fixture import seed_study
from services.backend.app.store import Problem, connect
from services.backend.tests.test_change_impact_runs import ok
from services.backend.tests.test_projects import write
from services.backend.tests.test_proposal_jobs import publish_revised_width
from services.backend.tests.test_scene_editing import add, commit, draft
from services.backend.tests.test_scene_flow import BRANCH, BUNDLE, P


def generate(client, project, movable, **kwargs):
    branch = client.get(project + "/branches/branch_main")
    body = {
        "review_context_id": ok(branch)["active_review_context_id"],
        "objective_profile_ids": ["minimal_change", "green_shade", "walk_access"],
        "seed": 37,
        "requested_count": 3,
        "time_limit_seconds": 60,
        "movable_entity_ids": movable,
        "locked_entity_ids": [],
        "work_area": [-500, -500, 500, 500],
        "search_radius_m": 2,
        **kwargs,
    }
    job = ok(
        write(client, "POST", project + "/generations", body, etag=branch.headers["etag"]), 202
    )
    for _ in range(8):
        assert worker.run_one()
        if ok(client.get(project + "/jobs/" + job["job_id"]))["status"] == "succeeded":
            break
    completed = ok(client.get(project + "/generations/" + job["job_id"]))
    assert completed["status"] == "succeeded", completed["warnings"]
    assert client.get(project + "/branches/branch_main").headers["etag"] == branch.headers["etag"]
    return completed


def test_same_seed_revised_walk_and_missing_survey(client):
    req, _ = publish_revised_width(client)
    movable = ["route_main", "tree_001", "tree_002", "facility_001"]
    allowed = {"route_main", "tree_001"}
    args = {"locked_entity_ids": ["tree_002"], "weights": {"movement_m": 1}}
    first = generate(client, P, movable, **args)
    again = generate(client, P, movable, **args)
    assert [a["commands"] for a in first["alternatives"]] == [
        a["commands"] for a in again["alternatives"]
    ]
    assert len(first["alternatives"]) == 3
    assert first["solver_status"] == "feasible"
    unique_shapes = set()
    for c in first["alternatives"]:
        assert c["constraint_status"] == "satisfied", c["warnings"]
        assert {cmd["entity_id"] for cmd in c["commands"]} <= allowed
        paving = next(row for row in c["quantity_rows"] if row["category"] == "path_paving")
        assert (paving["baseline_quantity"], paving["quantity"], paving["delta"]) == (
            130 * 1.5,
            130 * 1.8,
            39,
        )
        assert set(req["evidence_ids"]) <= set(paving["evidence_basis"]["width_evidence_ids"])
        vector = {m["key"]: m for m in c["metrics"]}
        assert vector["tree"]["value"] == 8
        assert vector["design_width_m"]["value"] == 1.8
        assert vector["effective_width_m"]["value"] is None
        assert any(
            f["outcome"] == "unknown" and f["metric"]["key"] == "effective_soil_depth_m"
            for f in c["analyses"]
        )
        assert any(
            "vertical" in f["evaluator_key"] and f["outcome"] == "unknown" for f in c["findings"]
        )
        assert c["impact_run_id"] is None and vector["finish_delta_days"]["state"] == "unknown"
        scene = ok(client.get(P + "/scenes/" + c["preview"]["candidate_scene_revision_id"]))
        tree = next(e for e in scene["entities"] if e["entity_id"] == "tree_001")
        unique_shapes.add(tuple(tree["geometry"]["coordinates"]))
    assert len(unique_shapes) == 3
    assert len({c["preview"]["candidate_review_context_id"] for c in first["alternatives"]}) == 3
    assert ok(client.get(BRANCH))["head_revision_id"] == BUNDLE["scene"]["scene_revision_id"]


def test_registration_and_final_scope_guards():
    scene = deepcopy(BUNDLE["scene"])
    tree = next(e for e in scene["entities"] if e["kind"] == "tree")
    eid = tree["entity_id"]
    proposal = deepcopy(scene)
    proposed = next(e for e in proposal["entities"] if e["entity_id"] == eid)
    proposed["geometry"]["coordinates"][0] += 0.5
    body = {
        "movable_entity_ids": [eid],
        "locked_entity_ids": [],
        "work_area": [0, 0, 120, 80],
        "search_radius_m": 1,
    }
    alternative_engine.validate_scope(None, None, body, scene, proposal)
    for settings in (
        {"locked_entity_ids": [eid]},
        {"work_area": [0, 0, 1, 1]},
        {"search_radius_m": 0.1},
    ):
        with pytest.raises(Problem):
            alternative_engine.validate_scope(None, None, {**body, **settings}, scene, proposal)
    req = {
        "requirements": [
            {
                "status": "accepted",
                "strength": "hard",
                "text": "수목 유지",
                "scope_entity_ids": [eid],
            }
        ]
    }
    with pytest.raises(Problem):
        alternative_engine.validate_scope(None, None, body, scene, proposal, requirement_set=req)

    class Unregistered:
        def needs_controls(self, ids):
            return eid in ids and "site_001" in ids

    assert alternative_engine.registered_site(scene["entities"], [eid], Unregistered()) is None


def test_pinned_polygon_scopes_search_and_revisions_including_holes(client):
    zone = deepcopy(next(e for e in BUNDLE["scene"]["entities"] if e["kind"] == "zone"))
    zone.update(
        entity_id="review-region",
        geometry={
            "type": "polygon",
            "rings": [
                [[20, 20], [65, 20], [65, 33], [50, 33], [50, 48], [20, 48], [20, 20]],
                [[42, 26], [42, 33], [48, 33], [48, 26], [42, 26]],
            ],
        },
    )
    receipt = commit(client, draft(client, [add(zone)]))
    run = generate(
        client,
        P,
        ["tree_001", "tree_002", "tree_003"],
        work_area_entity_id=zone["entity_id"],
        search_radius_m=30,
        objective_profile_ids=["minimal_change"],
        requested_count=2,
    )
    assert len(run["alternatives"]) == 2
    for alt in run["alternatives"]:
        assert {c["entity_id"] for c in alt["commands"]} == {"tree_001"}
        scene = ok(client.get(P + "/scenes/" + alt["preview"]["candidate_scene_revision_id"]))
        tree = next(e for e in scene["entities"] if e["entity_id"] == "tree_001")
        assert alternative_engine.geometry(zone).covers(alternative_engine.footprint(tree))
    selected = run["alternatives"][0]
    path = (
        P
        + "/generations/"
        + run["generation_run_id"]
        + "/alternatives/"
        + selected["alternative_id"]
        + "/revisions"
    )
    etag = client.get(BRANCH).headers["etag"]
    for x, y in ((45, 30), (55, 40)):  # a hole and the missing corner of the L-shaped zone
        cmd = {
            "type": "translate_entity",
            "entity_id": "tree_001",
            "delta_m": [x - 30, y - 30, 0],
            "requirement_ids": [],
        }
        refused = write(client, "POST", path, {"commands": [cmd]}, etag=etag)
        assert refused.status_code == 422 and refused.json()["code"] == "GENERATION_SCOPE", (
            refused.text
        )
    assert ok(client.get(BRANCH))["head_revision_id"] == receipt["scene_revision_id"]
    for region, code in (
        ("foreign-region", "CROSS_PROJECT_REFERENCE"),
        ("tree_001", "INVALID_WORK_AREA"),
    ):
        invalid = write(
            client,
            "POST",
            P + "/generations",
            {**run["request"], "work_area_entity_id": region},
            etag=etag,
        )
        assert invalid.status_code == 422 and invalid.json()["code"] == code
    disjoint = write(
        client,
        "POST",
        P + "/generations",
        {**run["request"], "work_area": [51, 36, 64, 47]},
        etag=etag,
    )
    assert disjoint.status_code == 422 and disjoint.json()["code"] == "INVALID_WORK_AREA"


def test_unregistered_source_cannot_be_moved_in_another_drawings_region(client):
    from services.backend.app import spatial_jobs

    base_id = client.get(BRANCH).json()["active_review_context_id"]
    with connect() as db:
        docs = spatial_jobs.inputs(db, "project_demo", base_id, None)
        base = docs["scene"]
        tree = next(e for e in base["entities"] if e["entity_id"] == "tree_001")
        tree["cad_class"] = "tree"
        proposal = deepcopy(base)
        next(e for e in proposal["entities"] if e["entity_id"] == "tree_001")["geometry"][
            "coordinates"
        ][0] += 0.1
        body = {
            "review_context_id": base_id,
            "work_area_entity_id": "site_001",
            "work_area": [0, 0, 120, 80],
            "movable_entity_ids": ["tree_001"],
            "locked_entity_ids": [],
            "search_radius_m": 1,
            "requested_count": 1,
            "time_limit_seconds": 30,
            "seed": 3,
            "objective_profile_ids": ["minimal_change"],
        }
        plans, notes = alternative_engine.plans(db, "project_demo", body, docs)
        assert plans == [] and any("정합 미확인" in n for n in notes)
        with pytest.raises(Problem) as blocked:
            alternative_engine.validate_scope(db, "project_demo", body, base, proposal)
        assert blocked.value.code == "GENERATION_SCOPE"


def test_walk_objective_clears_registered_obstruction_and_keeps_other_inputs(client):
    project = "p5-physical"
    with connect() as db:
        assert seed_study(db, project)
    result = generate(
        client,
        "/api/v1/projects/" + project,
        ["obstacle_edge"],
        objective_profile_ids=["walk_access"],
        requested_count=2,
    )
    assert len(result["alternatives"]) == 2
    for alt in result["alternatives"]:
        assert alt["constraint_status"] == "satisfied", alt["warnings"]
        assert {cmd["entity_id"] for cmd in alt["commands"]} == {"obstacle_edge"}
        metrics = {m["key"]: m["value"] for m in alt["metrics"]}
        assert metrics["effective_width_m"] == pytest.approx(1.8)
        assert metrics["design_width_m"] == 1.8 and metrics["walk_connected"] == 1
        assert (
            metrics["walk_detour_m"] == pytest.approx(0)
            and metrics["facility_access_distance_m"] > 0
        )
        assert metrics["canopy_area_m2"] == pytest.approx(3.14159 * 1.5**2, rel=0.002)
        detailed = {f["metric"]["key"]: f["metric"]["value"] for f in alt["analyses"]}
        assert detailed["slope_pct"] == pytest.approx(2)
        assert detailed["effective_soil_depth_m"] == pytest.approx(0.9)
        assert "shadow_area_m2" in detailed


def test_p3_independent_candidate_change_and_schedule(client):
    pack = ok(
        write(
            client,
            "POST",
            "/api/v1/data-packs/landscape-support-v1/imports",
            {"name": "공통 기준 합성 비교", "initial_scene": "draft"},
        ),
        201,
    )
    project = "/api/v1/projects/" + pack["project_id"]
    basis = ok(client.get(project + "/impact-bases/" + pack["impact_basis_version_id"]))
    econ = ok(client.get(project + "/economic-inputs/" + basis["input_version_id"]))
    scenario = {
        "early_scope": econ["scope"],
        "late_scope": econ["scope"],
        "early_goal": "candidate",
        "late_goal": "candidate",
        "procurement_ref": econ["procurement"][0]["item_ref"],
        "before_line_ids": ["plan-before"],
        "after_line_ids": ["plan-after"],
        "extra_line_ids": ["wrong", "refund", "rebuild", "early"],
        "cost_components": {},
        "task_delay_days": {"A": "3"},
        "rounding_places": 0,
    }
    result = generate(
        client,
        project,
        ["T-A"],
        requested_count=2,
        economic_scenarios=[
            {
                "entity_id": "T-A",
                "property_key": "root_collar_diameter_m",
                "property_value": 0.08,
                "scenario": scenario,
            }
        ],
    )
    specific, mixed = result["alternatives"]
    report = ok(client.get(project + "/change-impact-runs/" + specific["impact_run_id"]))
    assert specific["impact"]["graph"] == report["graph"]
    costs = report["economics"]
    assert costs["normal_change"] == "-20000"
    metric = {m["key"]: m for m in specific["metrics"]}
    assert (
        metric["normal_change_cost"]["value"] == -20000
        and metric["normal_change_cost"]["unit"] == "KRW"
    )
    assert metric["potential_avoidance"]["value"] == 1300000
    assert (costs["early"]["total"], costs["late"]["total"], costs["potential_avoidance"]) == (
        "100000",
        "1400000",
        "1300000",
    )
    assert (
        report["schedule"]["added_task_days"] == "3"
        and report["schedule"]["finish_delta_days"] == "1"
    )
    assert any(cmd["type"] == "translate_entity" for cmd in mixed["commands"])
    assert mixed["impact"]["economics"]["potential_avoidance"] is None
    assert mixed["impact"]["schedule"]["finish_delta_days"] is None
    assert specific["impact_run_id"] != mixed["impact_run_id"]
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) AS n FROM change_impact_results WHERE project_id=%s",
                (pack["project_id"],),
            ).fetchone()["n"]
            == 2
        )


def test_no_cross_goal_or_missing_metric_substitution():
    def entity(value):
        return {
            "entity_id": "t",
            "geometry": {},
            "properties": [{"key": "diam", "value": value, "state": "known"}],
        }

    docs = {"scene": {"entities": [entity(9)]}, "baseline_scene": {"entities": [entity(6)]}}
    rule = {"entity_id": "t", "property_key": "diam", "property_value": 9}
    for early, late, expected in [
        ("candidate", "candidate", ("candidate-context", "candidate-context")),
        ("old", "candidate", ("old", "candidate-context")),
        ("old", "old", ("old", "old")),
    ]:
        scenario = {"early_goal": early, "late_goal": late}
        bound = alternative_metrics._scenario(
            {"economic_scenarios": [{**rule, "scenario": scenario}]}, docs, "candidate-context"
        )
        assert (bound["early_goal"], bound["late_goal"]) == expected

    def row(a, value):
        return {
            "alternative_id": a,
            "constraint_status": "satisfied",
            "metrics": [
                {
                    "key": "movement_m",
                    "unit": "m",
                    "state": "unknown" if value is None else "computed",
                    "value": value,
                }
            ],
        }

    scores = alternative_metrics.compare(
        [row("a", 1), row("b", 2), row("c", None)], {"movement_m": 1}
    )
    assert scores[0]["score"] > scores[1]["score"] and scores[2]["score"] is None
    assert all(s["pareto"] is None for s in scores)
    scores = alternative_metrics.compare([row("a", 1), row("b", 2)], {"movement_m": 1})
    assert [r["pareto"] for r in scores] == [True, False]


def test_unknown_inventory_and_measured_zero_remain_distinct():
    assert (
        alternative_engine.design_key({"key": "min_root_collar_diameter_mm", "unit": "mm"})
        == "root_collar_diameter_m"
    )
    assert alternative_engine.design_bound(1.8, "gt") == 1.801
    assert alternative_engine.design_bound(1.8, "lt") == 1.799

    def check(rows):
        return alternative_metrics._area_metric(
            "planting_area_m2", rows, "quantity", "등록 식재 범위"
        )

    measured = {"quantity": 0, "unit": "m2", "warnings": []}
    assert check([measured])["value"] == 0
    for group in (
        [],
        [{**measured, "unit": "m"}],
        [{**measured, "quantity": None, "warnings": ["정합 미확인"]}],
    ):
        result = check(group)
        assert result["value"] is None and result["state"] == "unknown" and result["missing_inputs"]


def test_money_weights_require_same_price_date_currency_and_scope():
    def alternative(
        key, value, date="2026-10-01", currency="KRW", scope="registered", included="supply"
    ):
        econ = {
            "currency": currency,
            "scope": scope,
            "rounding_rule": "whole",
            "lines": [
                {
                    "role": "normal_after",
                    "as_of": date,
                    "included_scope": included,
                }
            ],
            "quantity_changes": [],
        }
        return {
            "alternative_id": key,
            "constraint_status": "satisfied",
            "impact": {"economics": econ},
            "metrics": [
                {
                    "key": "normal_change_cost",
                    "value": value,
                    "unit": currency,
                    "state": "computed" if value is not None else "unknown",
                }
            ],
        }

    a, b = alternative("a", -20000), alternative("b", 1000)
    weights = {"normal_change_cost": 1}
    scores = alternative_metrics.compare([a, b], weights)
    assert scores[0]["score"] > scores[1]["score"] and scores[0]["pareto"]
    for change in (
        {"currency": "USD"},
        {"date": "2026-10-02"},
        {"scope": "other"},
        {"included": "labor"},
    ):
        rows = [a, alternative("b", 0, **change)]
        assert all(r["score"] is None for r in alternative_metrics.compare(rows, weights))
    assert alternative_metrics.compare([alternative("a", None)], weights)[0]["score"] is None
