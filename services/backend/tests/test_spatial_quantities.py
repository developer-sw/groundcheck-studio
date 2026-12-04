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


def test_formula_evidence_from_reviewed_dxf_through_preview_apply_and_undo(client):
    from services.backend.app import worker
    from services.backend.tests.test_proposal_jobs import (
        enqueue,
        preview_request,
        publish_revised_width,
    )
    from services.backend.tests.test_proposal_jobs import (
        result as proposal_result,
    )
    from services.backend.tests.test_scene_editing import propose
    from services.backend.tests.test_scene_flow import BRANCH, CHANGES, P, post
    from services.backend.tests.test_spatial_runs import request, result

    requirement, _ = publish_revised_width(client)
    [revised_anchor] = requirement["evidence_ids"]
    anchor = client.get(P + "/evidence/" + revised_anchor).json()
    assert anchor["locator_type"] == "dxf_entity" and "1.8" in anchor["quote"]

    def paving(context_id):
        jid = request(client, "quantities", context_id)
        for _ in range(3):
            assert worker.run_one()
            if client.get(P + "/jobs/" + jid).json()["status"] == "succeeded":
                break
        doc = result(client, P, "quantities", jid)
        assert doc["fingerprint"]["engine_version"].startswith("1.1+postgis.")
        rows = {r["category"]: r for r in doc["rows"]}
        assert not rows["path_length"]["evidence_basis"]["width_evidence_ids"]
        assert rows["tree"]["evidence_basis"]["catalog_evidence_ids"]
        row = rows["path_paving"]
        with connect() as db:
            stored = db.execute(
                "SELECT document FROM spatial_results WHERE project_id='project_demo' AND run_id=%s",
                (jid,),
            ).fetchone()["document"]
        assert row == next(r for r in stored["rows"] if r["category"] == "path_paving")
        return jid, row

    base = client.get(BRANCH).json()["active_review_context_id"]
    initial_id, initial = paving(base)
    assert initial["quantity"] == 195
    assert initial["evidence_basis"]["width_evidence_ids"] == ["ev_demo_scene"]
    proposal = proposal_result(
        client, enqueue(client, "선택한 보행로를 방금 승인한 1.8m 기준에 맞춰 줘")
    )
    [change_id] = proposal["candidate_change_set_ids"]
    path, body, preview = preview_request(client, change_id)
    _, candidate = paving(preview["candidate_review_context_id"])
    assert candidate["quantity"] == 234
    change = client.get(CHANGES + "/" + change_id).json()
    [operation] = change["commands"]
    refs = operation["property"]["evidence_ids"]
    assert revised_anchor in refs
    assert candidate["evidence_basis"] == {
        "geometry_evidence_ids": ["ev_demo_scene"],
        "width_evidence_ids": sorted(refs),
        "catalog_evidence_ids": [],
    }
    assert set(candidate["evidence_ids"]) == set(refs) | {"ev_demo_scene"}
    approved = post(client, path, body, **{"If-Match": client.get(BRANCH).headers["etag"]})
    assert approved.status_code == 200, approved.text
    _, saved = paving(approved.json()["review_context_id"])
    assert saved == candidate
    undo = commit(client, propose(client, approved.json()))
    _, restored = paving(undo["review_context_id"])
    assert restored == initial and revised_anchor not in restored["evidence_ids"]
    assert (
        next(
            r
            for r in client.get(P + "/quantities/" + initial_id).json()["rows"]
            if r["category"] == "path_paving"
        )
        == initial
    )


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
    assert area["evidence_basis"]["width_evidence_ids"] == []
    assert next(m for m in metrics if m["key"] == "path_paving")["missing_inputs"] == [
        "포장 경계 폴리곤"
    ]
