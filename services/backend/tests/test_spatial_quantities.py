from copy import deepcopy

import pytest

from services.backend.app import spatial_quantities as quantities
from services.backend.app.store import checked, connect, read_one, scene
from services.backend.tests.test_scene_editing import add, command, commit, draft, tree


def calculate(context_id, baseline_id=None):
    project = "project_demo"
    with connect() as db:
        ctx = read_one(db, "contexts", "review_context_id", project, context_id)
        baseline = scene(db, project, baseline_id) if baseline_id else None
        catalog = read_one(db, "catalogs", "id", project, ctx["catalog_version_id"])["document"]
        rows, metrics = quantities.compute(
            db, project, ctx, scene(db, project, ctx["scene_revision_id"]), catalog, baseline
        )
        assert all(checked("QuantityRow", r) for r in rows)
        assert all(checked("Metric", r) for r in metrics)
        return {r["category"]: r for r in rows}


def test_pinned_takeoff_identifies_moves_additions_removals_and_design_width(client):
    original = calculate("ctx_demo_v1")
    assert original["tree"]["quantity"] == 8
    assert original["tree"]["moved_entity_ids"] == []
    assert original["tree"]["delta"] is None
    assert original["tree"]["subtotal"] is None
    assert original["path_paving"]["quantity"] == 195
    saved = commit(
        client,
        draft(
            client,
            [
                command("translate_entity", "tree_001", delta_m=[0, 5, 0]),
                command("translate_entity", "tree_002", delta_m=[1, 2, 0]),
                command("delete_entity", "tree_008", reason="시험"),
                add(tree("tree_new")),
                command(
                    "set_property",
                    "route_main",
                    property={
                        "key": "width_m",
                        "unit": "m",
                        "value": 1.8,
                        "state": "known",
                        "evidence_ids": [],
                    },
                ),
            ],
        ),
    )
    result = calculate(saved["review_context_id"], "scene_demo_v1")
    tree_row = result["tree"]
    assert tree_row["quantity"] == 8 and tree_row["delta"] == 0
    assert tree_row["added_entity_ids"] == ["tree_new"] and tree_row["removed_entity_ids"] == [
        "tree_008"
    ]
    assert tree_row["moved_entity_ids"] == ["tree_001", "tree_002"]
    assert result["path_length"]["quantity"] == 130
    assert result["path_paving"]["quantity"] == 234 and result["path_paving"]["delta"] == 39
    assert not result["path_paving"]["moved_entity_ids"]
    assert original == calculate("ctx_demo_v1")


def test_unknown_width_and_price_basis_do_not_make_zero_totals(client):
    saved = commit(
        client,
        draft(
            client,
            [
                command(
                    "set_property",
                    "route_main",
                    property={
                        "key": "width_m",
                        "unit": "m",
                        "value": None,
                        "state": "unknown",
                        "evidence_ids": [],
                    },
                ),
            ],
        ),
    )
    row = calculate(saved["review_context_id"], "scene_demo_v1")["path_paving"]
    assert row["quantity"] is None and row["delta"] is None and row["baseline_quantity"] == 195
    price = {
        "unit_price": 2.5,
        "currency": "USD",
        "unit": "m2",
        "source": "합성 단가표",
        "as_of": "2026-12-04",
        "included_scope": "재료 공급만",
    }
    item = {"price_basis": price}
    assert quantities.price(item, "m2", 10)["subtotal"] == 25
    assert quantities.price(item, "m2", None)["subtotal"] is None
    assert quantities.price(item, "EA", 8)["subtotal"] is None
    assert quantities.price({}, "EA", 8)["price_state"] == "unknown"
    free = deepcopy(item)
    free["price_basis"]["unit_price"] = 0
    assert quantities.price(free, "m2", 10)["subtotal"] == 0


def test_coincident_tree_ids_are_counted_and_flagged(client):
    saved = commit(client, draft(client, [add(tree("tree_copy"))]))
    row = calculate(saved["review_context_id"], "scene_demo_v1")["tree"]
    assert (row["quantity"], row["delta"]) == (9, 1)
    assert row["added_entity_ids"] == ["tree_copy"]
    assert all(any(eid in line for line in row["warnings"]) for eid in ("tree_001", "tree_copy"))


@pytest.mark.parametrize("day", ["2026-02-30", "2026", ""])
def test_invalid_dated_catalog_price_rejected(day):
    from services.backend.app.store import Problem

    with pytest.raises(Problem):
        checked(
            "PriceBasis",
            {
                "unit_price": 100,
                "unit": "EA",
                "currency": "KRW",
                "as_of": day,
                "source": "합성",
                "included_scope": "재료",
            },
        )


def test_changed_takeoff_scope_keeps_object_history_and_unknown_area(client):
    project = "project_demo"
    policy = {
        "path_area_method": "polygon_only",
        "excluded_entity_ids": ["tree_001"],
        "exclusion_reason": "보존수 한 그루는 신규 구매 범위에서 제외",
    }
    with connect() as db:
        ctx = read_one(db, "contexts", "review_context_id", project, "ctx_demo_v1")
        fixed = scene(db, project, ctx["scene_revision_id"])
        catalog = read_one(db, "catalogs", "id", project, ctx["catalog_version_id"])["document"]
        rows, metrics = quantities.compute(db, project, ctx, fixed, catalog, fixed, policy=policy)
    tree_row = next(row for row in rows if row["category"] == "tree")
    area = next(row for row in rows if row["category"] == "path_paving")
    assert (tree_row["baseline_quantity"], tree_row["quantity"], tree_row["delta"]) == (8, 7, -1)
    assert tree_row["removed_entity_ids"] == [] and tree_row["moved_entity_ids"] == []
    assert "tree_001" not in tree_row["entity_ids"]
    assert area["baseline_quantity"] == 195 and area["quantity"] is None
    assert next(m for m in metrics if m["key"] == "path_paving")["missing_inputs"] == [
        "포장 경계 폴리곤"
    ]
