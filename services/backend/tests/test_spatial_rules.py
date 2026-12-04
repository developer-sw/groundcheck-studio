import json
from copy import deepcopy
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb

from services.backend.app import spatial_rules
from services.backend.app.store import ROOT, Problem, connect, scene
from services.backend.tests.test_scene_flow import BRANCH, CHANGES, EXAMPLE, post


def param(key, value, unit="m", state="known", **kwargs):
    return {
        "key": key,
        "value": value,
        "unit": unit,
        "state": state,
        "evidence_ids": ["ev_demo_brief"],
        **kwargs,
    }


def rule(key, kinds, params=(), scope=()):
    return {
        "rule_id": key,
        "version": "1",
        "evaluator_key": key,
        "evaluator_version": "1.0",
        "scope_kinds": kinds,
        "scope_entity_ids": list(scope),
        "parameters": list(params),
        "required_inputs": [],
        "severity": "warning",
        "enforcement": "advisory",
        "evidence_ids": ["ev_demo_brief"],
        "synthetic": True,
    }


def object_(doc, kind, ident, geometry, props=()):
    template = next(e for e in doc["scene"]["entities"] if e["kind"] == kind)
    return dict(
        deepcopy(template), entity_id=ident, label=ident, geometry=geometry, properties=list(props)
    )


def point(x, y):
    return {"type": "point", "coordinates": [x, y]}


def line(*points):
    return {"type": "polyline", "coordinates": list(points)}


def rect(x0, y0, x1, y1):
    return {"type": "polygon", "rings": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}


@pytest.fixture
def bundle(client):
    return json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))


def calculate(db, bundle, rules, entities=None, requirements=()):
    p = bundle["project"]["project_id"]
    ctx = bundle["review_context"]
    built = (
        dict(bundle["scene"], entities=entities)
        if entities is not None
        else scene(db, p, ctx["scene_revision_id"])
    )
    findings = spatial_rules.evaluate(
        db,
        p,
        ctx,
        built,
        dict(bundle["requirement_set"], requirements=list(requirements)),
        dict(bundle["rule_pack"], rules=rules),
        bundle["catalog"],
    )
    assert len({f["finding_id"] for f in findings}) == len(findings)
    return findings


def match(findings, key, *ids):
    return next(
        f for f in findings if f["evaluator_key"] == key and set(f["entity_ids"]) == set(ids)
    )


def test_postgis_boundary_forbidden_clearance_and_pair_spacing(bundle):
    border = object_(bundle, "site_boundary", "site", rect(0, 0, 10, 10))
    zone = object_(bundle, "zone", "reserved", rect(2, 2, 4, 4))
    facility = object_(bundle, "facility", "seat", rect(7, 2, 9, 4))
    a = object_(bundle, "tree", "A", point(3, 3))
    b = dict(a, entity_id="B", geometry=point(6, 7))
    c = dict(a, entity_id="C", geometry=point(12, 3))
    rules = [
        rule("site_boundary", ["tree"]),
        rule("forbidden_overlap", ["tree"], [param("zone_entity_id", "reserved", None)]),
        rule("object_spacing", ["tree"], [param("min_distance_m", 6000, "mm")], ["A", "B"]),
        rule("facility_clearance", ["tree", "facility"], [param("min_distance_m", 4)]),
    ]
    objects = [a, b, c, zone, border, facility]
    with connect() as db:
        findings = calculate(db, bundle, rules, objects)
        assert calculate(db, bundle, rules, objects) == findings
    outside = match(findings, "site_boundary", "C", "site")
    assert (outside["outcome"], outside["measured_value"], outside["delta"]) == ("fail", 1, 1)
    assert outside["geometry"] == point(12, 3)
    assert match(findings, "site_boundary", "A", "site")["outcome"] == "pass"
    assert match(findings, "forbidden_overlap", "A", "reserved")["outcome"] == "fail"
    assert match(findings, "forbidden_overlap", "B", "reserved")["outcome"] == "pass"
    gap = match(findings, "object_spacing", "A", "B")
    assert (gap["outcome"], gap["measured_value"], gap["threshold_value"], gap["delta"]) == (
        "fail",
        5,
        6,
        -1,
    )
    seat = match(findings, "facility_clearance", "A", "seat")
    assert seat["measured_value"] == 4 and seat["outcome"] == "pass"


def test_planar_pipe_and_independent_vertical_inputs(bundle):
    a = object_(bundle, "tree", "A", point(5, 1))
    pipe = object_(bundle, "utility", "U", line([0, 0], [10, 0]))
    r = rule(
        "planar_utility_clearance",
        ["tree", "utility"],
        [param("buffer_m", 1500, "mm"), param("vertical_clearance_m", 0.5)],
    )
    with connect() as db:
        f = calculate(db, bundle, [r], [a, pipe])
        plane = match(f, "planar_utility_clearance", "A", "U")
        assert (plane["outcome"], plane["measured_value"], plane["delta"]) == ("fail", 1, -0.5)
        vertical = match(f, "utility_vertical_clearance", "A", "U")
        assert vertical["outcome"] == "unknown" and vertical["measured_value"] is None
        assert {"높이 기준면", "확인된 관경", "확인된 관로 깊이"} <= set(vertical["missing_inputs"])
        frame = deepcopy(bundle["frame"])
        frame["vertical_datum"] = "합성 로컬 고도 기준"
        db.execute(
            "UPDATE frames SET document=%s WHERE project_id=%s AND id=%s",
            (Jsonb(frame), bundle["project"]["project_id"], frame["frame_version_id"]),
        )
        pipe["properties"] = [param("diameter_m", 400, "mm"), param("depth_m", 3)]
        pipe["vertical"] = {"status": "known", "z_min_m": -3, "z_max_m": -3, "note": "관 중심 고도"}
        a["vertical"] = {"status": "known", "z_min_m": 0, "z_max_m": 2, "note": None}
        f = calculate(db, bundle, [r], [a, pipe])
        v = match(f, "utility_vertical_clearance", "A", "U")
        assert v["outcome"] == "pass" and v["measured_value"] == pytest.approx(2.8)
        assert match(f, "planar_utility_clearance", "A", "U")["outcome"] == "fail"
        pipe["properties"][0]["value"] = 0
        v = match(calculate(db, bundle, [r], [a, pipe]), "utility_vertical_clearance", "A", "U")
        assert v["outcome"] == "unknown" and "확인된 관경" in v["missing_inputs"]


def test_verified_bounded_absence_and_missing_utility_source_differ(bundle):
    zone = object_(bundle, "zone", "surveyed", rect(0, 0, 10, 10))
    a = object_(bundle, "tree", "A", point(5, 5))
    b = dict(a, entity_id="B", geometry=point(15, 5))
    r = rule("planar_utility_clearance", ["tree", "utility"], [param("buffer_m", 1.5)])
    with connect() as db:
        assert all(f["outcome"] == "unknown" for f in calculate(db, bundle, [r], [a, b, zone]))
        r["parameters"] += [
            param("absence_zone_id", "surveyed", None),
            param("absence_confirmed", True, None),
        ]
        f = calculate(db, bundle, [r], [a, b, zone])
        assert match(f, "planar_utility_clearance", "A", "surveyed")["outcome"] == "not_applicable"
        assert match(f, "planar_utility_clearance", "B", "surveyed")["outcome"] == "unknown"
        db.execute(
            """UPDATE evidence SET document=jsonb_set(document,'{verification}','"needs_review"')
                      WHERE project_id=%s AND id='ev_demo_brief'""",
            (bundle["project"]["project_id"],),
        )
        assert all(f["outcome"] == "unknown" for f in calculate(db, bundle, [r], [a, b, zone]))


def test_path_endpoint_network_and_species_soil_thresholds(bundle):
    a = object_(bundle, "path", "A", line([0, 0], [1, 0]))
    b = object_(bundle, "path", "B", line([1.1, 0], [2, 0]))
    tree = object_(bundle, "tree", "T", point(3, 3))
    zone = object_(bundle, "zone", "Z", rect(2, 2, 4, 4), [param("soil_depth_m", 700, "mm")])
    soil = rule("soil_depth", ["tree", "zone"])
    connected = rule("path_connectivity", ["path"], [param("max_gap_m", 125, "mm")])
    with connect() as db:
        f = calculate(db, bundle, [soil, connected], [a, b, tree, zone])
        assert match(f, "path_connectivity", "A", "B")["measured_value"] == 1
        assert (
            match(f, "soil_depth", "T", "Z")["outcome"] == "unknown"
        )  # catalog's rootball is assumed
        bundle["catalog"]["items"][0]["properties"][0]["state"] = "known"
        b["geometry"] = line([1.25, 0], [2, 0])
        f = calculate(db, bundle, [soil, connected], [a, b, tree, zone])
        net = match(f, "path_connectivity", "A", "B")
        assert net["outcome"] == "fail" and net["measured_value"] == 2
        depth = match(f, "soil_depth", "T", "Z")
        assert (
            depth["outcome"],
            depth["measured_value"],
            depth["threshold_value"],
            depth["delta"],
        ) == ("fail", 0.7, 0.8, -0.1)
        b["geometry"] = rect(1.2, 0, 2, 1)
        assert (
            match(calculate(db, bundle, [connected], [a, b]), "path_connectivity", "A", "B")[
                "outcome"
            ]
            == "unknown"
        )


@pytest.mark.parametrize(
    ("soil_mm", "expected", "delta"), [(1000, "pass", 0.2), (600, "fail", -0.2)]
)
def test_soil_surveys_ignore_overlapping_non_soil_zones_and_unrelated_evidence(
    bundle, soil_mm, expected, delta
):
    tree = object_(bundle, "tree", "tree_test", point(3, 3))
    survey = object_(
        bundle,
        "zone",
        "soil_survey",
        rect(0, 0, 6, 6),
        [
            param("soil_depth_m", soil_mm, "mm", evidence_ids=["ev_soil_measurement"]),
            param("height_m", 2, evidence_ids=["ev_unrelated_height"]),
        ],
    )
    survey["evidence_ids"] = ["ev_survey_extent"]
    playground = object_(bundle, "zone", "playground", rect(1, 1, 5, 5))
    playground["evidence_ids"] = ["ev_playground"]
    catalog = bundle["catalog"]["items"][0]
    catalog["evidence_ids"] = ["ev_species"]
    catalog["properties"][0].update(state="known", value=0.8, evidence_ids=["ev_rootball"])
    catalog["properties"][1]["evidence_ids"] = ["ev_irrelevant_price"]
    soil = rule("soil_depth", ["tree", "zone"])
    with connect() as db:
        [f] = calculate(db, bundle, [soil], [tree, survey, playground])
        assert (f["outcome"], f["measured_value"], f["threshold_value"], f["delta"]) == (
            expected,
            soil_mm / 1000,
            0.8,
            delta,
        )
        assert f["entity_ids"] == ["soil_survey", "tree_test"]
        assert {"ev_survey_extent", "ev_soil_measurement", "ev_rootball"} <= set(f["evidence_ids"])
        assert not {"ev_playground", "ev_unrelated_height", "ev_irrelevant_price"}.intersection(
            f["evidence_ids"]
        )
        # An explicit survey of unknown depth cannot contradict a confirmed observation.
        pending = dict(
            deepcopy(survey),
            entity_id="pending_survey",
            properties=[
                param("soil_depth_m", None, state="unknown", evidence_ids=["ev_pending_depth"])
            ],
        )
        [with_pending] = calculate(db, bundle, [soil], [tree, survey, pending, playground])
        assert with_pending == f
        [no_data] = calculate(db, bundle, [soil], [tree, playground])
        assert no_data["outcome"] == "unknown" and no_data["entity_ids"] == ["tree_test"]
        assert "ev_playground" not in no_data["evidence_ids"]
        [only_pending] = calculate(db, bundle, [soil], [tree, pending, playground])
        assert (
            only_pending["outcome"] == "unknown"
            and "ev_pending_depth" in only_pending["evidence_ids"]
        )
        conflicting = dict(
            deepcopy(survey),
            entity_id="other_survey",
            label="추가 조사",
            properties=[param("soil_depth_m", 0.7, evidence_ids=["ev_conflicting_survey"])],
        )
        [disagreement] = calculate(db, bundle, [soil], [tree, survey, conflicting, playground])
        assert disagreement["outcome"] == "unknown" and disagreement["measured_value"] is None
        assert "상충" in " ".join(disagreement["missing_inputs"])
        assert {"ev_soil_measurement", "ev_conflicting_survey"} <= set(disagreement["evidence_ids"])
        assert "ev_playground" not in disagreement["evidence_ids"]


def test_accepted_width_count_historical_context_and_missing_facility(bundle):
    reqs = deepcopy(bundle["requirement_set"]["requirements"])
    reqs[0].update(target="주 출입구에서 놀이터까지 보행로", scope_entity_ids=[])
    reqs[0]["values"] = [param("min_width", 1800, "mm", operator="gte")]
    reqs[1]["values"] = [param("retained_tree_count", 8, "count")]
    missing = rule("required_facility", ["facility"], [param("required_count", 2, "count")])
    with connect() as db:
        f = calculate(db, bundle, [missing], requirements=reqs)
        width = match(f, "path_width", "route_main")
        assert (
            width["outcome"],
            width["measured_value"],
            width["threshold_value"],
            width["delta"],
        ) == ("fail", 1.5, 1.8, -0.3)
        assert width["requirement_ids"] == ["req_width"] and width["enforcement"] == "hard"
        assert "ev_demo_brief" in width["evidence_ids"]
        trees = next(v for v in f if v["evaluator_key"] == "entity_count")
        assert trees["outcome"] == "pass" and trees["measured_value"] == 8
        assert "개체별 존치는 별도 확인" in trees["message"]
        facility = match(f, "required_facility", "facility_001")
        assert (
            facility["outcome"] == "fail"
            and facility["measured_value"] == 1
            and facility["enforcement"] == "advisory"
        )
        candidate = deepcopy(bundle["scene"]["entities"])
        next(e for e in candidate if e["entity_id"] == "route_main")["properties"][0]["value"] = 1.8
        assert (
            match(calculate(db, bundle, [], candidate, reqs), "path_width", "route_main")["outcome"]
            == "pass"
        )
        assert (
            match(calculate(db, bundle, [], requirements=reqs), "path_width", "route_main") == width
        )
        wrong = dict(bundle["review_context"], scene_revision_id="foreign")
        with pytest.raises(Problem, match="pinned"):
            spatial_rules.evaluate(
                db,
                bundle["project"]["project_id"],
                wrong,
                bundle["scene"],
                reqs,
                bundle["rule_pack"],
                bundle["catalog"],
            )


@pytest.mark.parametrize(
    "r",
    [
        rule("unknown", ["tree"]),
        dict(rule("site_boundary", ["tree"]), evaluator_version="2.0"),
        rule("path_width", ["path"], [param("min_width_m", 1.5, "count")]),
        rule("entity_count", ["tree"], [param("required_count", 1.5, "count")]),
        rule("object_spacing", ["tree"], [param("min_distance_m", -1)]),
        rule("site_boundary", ["tree"], [param("bogus", 12)]),
        dict(rule("soil_depth", ["tree"]), required_inputs=["undefined_input"]),
    ],
)
def test_rejects_unregistered_keys_versions_units_and_inputs(r):
    with pytest.raises(Problem) as err:
        spatial_rules.validate_rule_pack({"rules": [r]})
    assert err.value.code == "INVALID_RULE"


def test_fast_width_uses_complete_candidate_for_scope_but_only_changed_paths_for_findings(bundle):
    candidate = deepcopy(bundle["scene"])
    original = next(e for e in candidate["entities"] if e["entity_id"] == "route_main")
    twin = dict(deepcopy(original), entity_id="route_twin")
    twin["properties"] = []
    candidate["entities"].append(twin)
    pid = bundle["project"]["project_id"]
    ctx = bundle["review_context"]
    with connect() as db:
        normal = spatial_rules.quick_findings(db, pid, ctx, candidate, ["route_main"])
        assert len(normal) == 2 and all(
            f["outcome"] == "pass" and f["entity_ids"] == ["route_main"] for f in normal
        )
        absent = spatial_rules.quick_findings(db, pid, ctx, candidate, ["route_twin"])
        assert (
            len(absent) == 1
            and absent[0]["outcome"] == "unknown"
            and absent[0]["measured_value"] is None
        )
        assert not spatial_rules.quick_findings(db, pid, ctx, candidate, ["tree_001"])
        reqs = deepcopy(bundle["requirement_set"])
        reqs["requirements"][0].update(
            scope_entity_ids=[], target="주 출입구에서 놀이터까지 보행로"
        )
        db.execute(
            "UPDATE requirement_sets SET document=%s WHERE project_id=%s AND id=%s",
            (Jsonb(reqs), pid, ctx["requirement_set_version_id"]),
        )
        unknown = next(
            f
            for f in spatial_rules.quick_findings(db, pid, ctx, candidate, ["route_main"])
            if f["requirement_ids"]
        )
        assert unknown["outcome"] == "unknown" and unknown["entity_ids"] == ["route_main"]


def test_facilities_can_be_subjects_and_threshold_equality_honors_strict_operator(bundle):
    a = object_(bundle, "facility", "A", rect(0, 0, 1, 1))
    b = object_(bundle, "facility", "B", rect(3, 0, 4, 1))
    r = rule("facility_clearance", ["facility"], [param("min_distance_m", 2, operator="gt")], ["B"])
    with connect() as db:
        [result] = calculate(db, bundle, [r], [a, b])
        assert result["entity_ids"] == ["A", "B"] and result["outcome"] == "fail"
        assert result["measured_value"] == 2 and result["delta"] == 0
        a["geometry"] = point(0.5, 0.5)
        [result] = calculate(db, bundle, [r], [a, b])
        assert result["outcome"] == "unknown" and result["measured_value"] is None
        assert result["missing_inputs"] == ["확인된 시설 평면 윤곽"]


@pytest.mark.parametrize(("value", "status"), [(None, "unknown"), (1.2, "fail"), (1.8, "pass")])
def test_preview_reports_candidate_width_without_blocking_design_save(client, value, status):
    state = "unknown" if value is None else "known"
    change = {
        **EXAMPLE,
        "change_set_id": str(uuid4()),
        "commands": [
            {
                "type": "set_property",
                "entity_id": "route_main",
                "requirement_ids": ["req_width"],
                "property": param("width_m", value, state=state),
            }
        ],
    }
    before = client.get(BRANCH)
    assert post(client, CHANGES, change).status_code == 201
    cid = change["change_set_id"]
    requested = post(client, f"{CHANGES}/{cid}/preview")
    assert requested.status_code == 200, requested.text
    preview = requested.json()
    assert preview["blocking_errors"] == [] and preview["preview_check_run_id"] is None
    assert {
        (f["evaluator_key"], f["outcome"], f["measured_value"], tuple(f["entity_ids"]))
        for f in preview["local_findings"]
    } == {("path_width", status, value, ("route_main",))}
    assert (
        len(preview["local_findings"]) == 2
    )  # registered rule and independently accepted requirement
    assert client.get(BRANCH).json() == before.json()
    body = {
        k: preview[k]
        for k in ("preview_id", "payload_sha256", "candidate_sha256", "base_review_context_id")
    }
    persisted = post(
        client,
        f"{BRANCH}/change-sets/{cid}/apply",
        dict(body, acknowledged_finding_ids=[]),
        **{"If-Match": before.headers["etag"]},
    )
    assert persisted.status_code == 200, persisted.text
    assert client.get(BRANCH).json()["head_revision_id"] == preview["candidate_scene_revision_id"]
