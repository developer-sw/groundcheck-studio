import json
from copy import deepcopy
from math import hypot

import pytest

from services.backend.app.physical_soil import soil
from services.backend.app.physical_walk import walk
from services.backend.app.store import ROOT, connect
from services.backend.tests.test_spatial_rules import (
    line,
    object_,
    param,
    point,
    rect,
    rule,
)


@pytest.fixture
def bundle(client):
    return json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))


def docs_for(bundle, objects, profile):
    return {
        **bundle,
        "context": bundle["review_context"],
        "scene": dict(bundle["scene"], entities=objects),
        "analysis_profile": profile,
        "requirement_set": dict(bundle["requirement_set"], requirements=[]),
        "rule_pack": dict(bundle["rule_pack"], rules=[]),
    }


def walkway(bundle, obstacles):
    path = object_(bundle, "path", "path_walk", line([0, 0], [10, 0]), [param("width_m", 1.8)])
    area = object_(bundle, "zone", "surface_walk", rect(0, -0.9, 10, 0.9))
    start = dict(object_(bundle, "tree", "enter", point(0, 0)), kind="reference_proxy")
    end = dict(start, entity_id="exit", geometry=point(10, 0))
    objects = [
        path,
        area,
        start,
        end,
        *[object_(bundle, "facility", k, g) for k, g in obstacles.items()],
    ]
    config = {
        "path_entity_id": "path_walk",
        "surface_entity_ids": ["surface_walk"],
        "obstacle_entity_ids": list(obstacles),
        "start_entity_id": "enter",
        "end_entity_id": "exit",
        "minimum_width_m": 1.8,
        "evidence_ids": ["ev_demo_brief"],
    }
    return docs_for(bundle, objects, {"walk_routes": [config]})


def only(results, key):
    [result] = [f for f in results if f["metric"]["key"] == key]
    return result


def widths(results):
    return [f for f in results if f["metric"]["key"] == "effective_width_m"]


def test_edge_intrusion_is_distinct_from_design_width_and_links_exact_section(bundle):
    d = walkway(bundle, {"obstacle_edge": rect(4, 0.5, 6, 0.9)})
    original = deepcopy(d)
    with connect() as db:
        rows = walk(db, d["context"]["project_id"], d)
        assert rows == walk(db, d["context"]["project_id"], d)
    assert d == original
    assert [(f["outcome"], round(f["metric"]["value"], 8)) for f in widths(rows)] == [
        ("pass", 1.8),
        ("fail", 1.4),
        ("pass", 1.8),
    ]
    bad = widths(rows)[1]
    assert bad["geometry"] == line([4, 0], [6, 0]) and bad["threshold_value"] == 1.8
    assert {"path_walk", "surface_walk", "obstacle_edge"} == set(bad["entity_ids"])
    assert bad["overlays"][0]["coordinates"][0] == pytest.approx([5, -0.9])
    assert bad["overlays"][0]["coordinates"][1] == pytest.approx([5, 0.5])
    assert "0.4 m" in " ".join(bad["assumptions"])
    assert any("설계 폭 1.8 m" in s and "충족" in s for s in bad["assumptions"])
    assert only(rows, "walk_connected")["metric"]["value"] == 1
    assert only(rows, "walk_route_length_m")["metric"]["value"] == 10
    assert only(rows, "walk_detour_m")["metric"]["value"] == 0


def test_disjoint_strips_not_added_and_visibility_detours_around_inner_obstacle(bundle):
    d = walkway(bundle, {"island": rect(4, -0.2, 6, 0.2)})
    with connect() as db:
        rows = walk(db, d["context"]["project_id"], d)
    assert min(f["metric"]["value"] for f in widths(rows)) == pytest.approx(0.7)
    expected = 2 * hypot(4, 0.2) + 2
    assert only(rows, "walk_route_length_m")["metric"]["value"] == pytest.approx(expected)
    assert only(rows, "walk_detour_m")["metric"]["value"] == pytest.approx(expected - 10)
    assert only(rows, "walk_detour_m")["geometry"]["type"] == "polyline"
    assert len(only(rows, "walk_detour_m")["geometry"]["coordinates"]) == 4


def test_rotated_oblique_island_has_interior_minimum_of_contiguous_strips(bundle):
    # The lower clear strip grows from 0.25 to 1.25 m as the upper shrinks
    # from 1.35 to 0.35 m. Their maximum is smallest at x=5.1, 0.8 m.
    island = {
        "type": "polygon",
        "rings": [[[4, -0.65], [6, 0.35], [6, 0.55], [4, -0.45], [4, -0.65]]],
    }
    d = walkway(bundle, {"island": island})

    def rotated(p):
        return [round(10 + 0.8 * p[0] - 0.6 * p[1], 12), round(12 + 0.6 * p[0] + 0.8 * p[1], 12)]

    for e in d["scene"]["entities"]:
        g = e["geometry"]
        if g["type"] == "polygon":
            g["rings"] = [[rotated(p) for p in ring] for ring in g["rings"]]
        elif g["type"] == "polyline":
            g["coordinates"] = [rotated(p) for p in g["coordinates"]]
        else:
            g["coordinates"] = rotated(g["coordinates"])
    with connect() as db:
        rows = walk(db, d["context"]["project_id"], d)
    tight = min(widths(rows), key=lambda f: f["metric"]["value"])
    assert tight["metric"]["value"] == pytest.approx(0.8)
    assert "island" in tight["entity_ids"]


def test_missing_endpoint_or_threshold_preserves_independent_section_measurements(bundle):
    d = walkway(bundle, {})
    config = d["analysis_profile"]["walk_routes"][0]
    config.update(end_entity_id="archived", minimum_width_m=None)
    with connect() as db:
        rows = walk(db, d["context"]["project_id"], d)
        [full] = widths(rows)
        assert full["metric"]["value"] == 1.8 and full["outcome"] == "unknown"
        assert full["threshold_value"] is None and full["metric"]["missing_inputs"]
        assert only(rows, "walk_connected")["metric"]["value"] is None
        assert only(rows, "walk_detour_m")["metric"]["missing_inputs"]
        bound = param("min_width_m", 1800, "mm", operator="gt", evidence_ids=["strict-source"])
        d["rule_pack"]["rules"] = [dict(rule("path_width", ["path"], [bound]), enforcement="hard")]
        [full] = widths(walk(db, d["context"]["project_id"], d))
    assert full["threshold_value"] == 1.8 and full["outcome"] == "fail"
    assert any("설계 폭 1.8 m" in s and "> 1.8 m" in s and "미달" in s for s in full["assumptions"])
    assert "strict-source" in full["evidence_ids"]


def test_narrow_obstacles_both_edges_and_a_completely_blocked_route(bundle):
    d = walkway(
        bundle, {"north": rect(4.0001, 0.5, 4.0002, 1.2), "south": rect(4.0001, -2, 4.0002, -0.3)}
    )
    with connect() as db:
        rows = walk(db, d["context"]["project_id"], d)
        bad = min(widths(rows), key=lambda f: f["metric"]["value"])
        assert bad["metric"]["value"] == pytest.approx(0.8)
        assert {"north", "south"} <= set(bad["entity_ids"])
        next(e for e in d["scene"]["entities"] if e["entity_id"] == "south")["geometry"] = rect(
            4.0001, -2, 4.0002, 1
        )
        rows = walk(db, d["context"]["project_id"], d)
        assert min(f["metric"]["value"] for f in widths(rows)) == 0
        assert only(rows, "walk_connected")["outcome"] == "fail"
        assert only(rows, "walk_route_length_m")["metric"]["value"] is None
        assert only(rows, "walk_detour_m")["metric"]["missing_inputs"]


def test_known_gap_vs_missing_surface_and_missing_scope(bundle):
    d = walkway(bundle, {})
    area = d["scene"]["entities"][1]
    area["geometry"] = rect(0, -0.9, 4, 0.9)
    d["scene"]["entities"].append(dict(area, entity_id="second", geometry=rect(6, -0.9, 10, 0.9)))
    config = d["analysis_profile"]["walk_routes"][0]
    config["surface_entity_ids"].append("second")
    with connect() as db:
        rows = walk(db, d["context"]["project_id"], d)
        assert only(rows, "walk_connected")["metric"]["value"] == 0
        assert min(f["metric"]["value"] for f in widths(rows)) == 0
        config["surface_entity_ids"] = []
        assert all(
            f["outcome"] == "unknown" and f["metric"]["value"] is None
            for f in walk(db, d["context"]["project_id"], d)
        )
        d["analysis_profile"] = {}
        assert all(f["metric"]["missing_inputs"] for f in walk(db, d["context"]["project_id"], d))


@pytest.mark.parametrize("survey_kind", ["zone", "planting_area", "lawn"])
def test_soil_only_caps_verified_survey_where_slab_applies(bundle, survey_kind):
    survey = object_(bundle, "zone", "survey", rect(0, 0, 10, 10), [param("soil_depth_m", 1)])
    survey["kind"] = survey_kind
    slab = object_(bundle, "zone", "slab", rect(2, 2, 5, 5))
    a = object_(
        bundle, "tree", "in", point(3, 3), [param("rootball_depth_m", 0.8, evidence_ids=["root"])]
    )
    b = dict(a, entity_id="out", geometry=point(8, 8))
    c = dict(a, entity_id="outside_survey", geometry=point(15, 15))
    d = docs_for(
        bundle,
        [survey, slab, a, b, c],
        {
            "slab_limits": [
                {"zone_entity_id": "slab", "max_soil_depth_m": 0.7, "evidence_ids": ["slab_survey"]}
            ]
        },
    )
    with connect() as db:
        rows = {f["entity_ids"][0]: f for f in soil(db, d["context"]["project_id"], d)}
        assert (
            rows["in"]["metric"]["value"],
            rows["in"]["threshold_value"],
            rows["in"]["outcome"],
        ) == (0.7, 0.8, "fail")
        assert "slab" in rows["in"]["entity_ids"] and "slab_survey" in rows["in"]["evidence_ids"]
        assert rows["out"]["metric"]["value"] == 1 and rows["out"]["outcome"] == "pass"
        assert (
            "slab" not in rows["out"]["entity_ids"]
            and "slab_survey" not in rows["out"]["evidence_ids"]
        )
        assert rows["outside_survey"]["outcome"] == "unknown"
        d["analysis_profile"]["slab_limits"][0]["max_soil_depth_m"] = None
        unknown = next(
            f for f in soil(db, d["context"]["project_id"], d) if f["entity_ids"][0] == "in"
        )
        assert unknown["metric"]["value"] is None and unknown["metric"]["missing_inputs"]
