"""Reviewed fixture decisions and pinned inputs for a new landscape support study."""

from . import foundation_basis as basis
from . import foundation_graph as graphs
from . import foundation_inputs as records

QUANTITIES = "planting-quantities.csv"
ORDER = "purchase-order.csv"
COST = "cost-assumptions.csv"
SCHEDULE = "schedule.csv"
FIXTURE_REVIEWER = "fixture:landscape-support-v1"


def inputs(db, project, actor, manifest, sources, ctx):
    scope = manifest["scope"]
    opened = {}
    classes = {f["name"]: f["data_class"] for f in manifest["files"]}
    source_manifest = ctx["source_manifest_version_id"]
    cid = ctx["review_context_id"]

    def provenance(name, key, *, public=None):
        entry = (name, key)
        if entry in opened:
            return opened[entry]
        slug = name.partition(".")[0] + "-" + key
        published = public or {}
        body = {
            "provenance_id": slug + "-input",
            "data_class": classes[name],
            "source": sources.pin(name, key),
            "edition": published.get("edition", manifest["edition"]),
            "issued_on": published.get("published_on"),
            "valid_from": None,
            "valid_until": None,
            "license": published.get("license", "자체 제작 합성 시험 자료"),
            "scope": published.get("scope", scope),
            "external_transfer": "denied",
            "origin_url": published.get("url"),
            "uncertainty": ["해당 판본 서지정보만 확인"] if public else [],
            "missing_inputs": ["원문 재배포 권리"] if public else [],
        }
        records.create_provenance(db, project, actor, body)
        records.review_provenance(
            db,
            project,
            FIXTURE_REVIEWER,
            body["provenance_id"],
            {"provenance_id": slug, "review_status": "verified"},
        )
        opened[entry] = slug
        return slug

    for i, row in enumerate(sources.csv["public-references.csv"], 2):
        provenance("public-references.csv", f"R{i}", public=row)

    def ref(kind, key, version):
        return {"kind": kind, "id": key, "version_id": version}

    def scene_ref(eid):
        return ref("scene_entity", eid, ctx["scene_revision_id"])

    def row_ref(name, key, kind="document_row"):
        pin = sources.pin(name, key)
        return ref(kind, pin["evidence_id"], pin["source_version_id"])

    record_ids = []

    def material(eid, evidence, attrs):
        record_id = "spec-" + eid
        records.create_material(
            db,
            project,
            actor,
            {
                "record_id": record_id,
                "review_context_id": cid,
                "target": scene_ref(eid),
                "provenance_ids": [provenance(name, key) for name, key in evidence],
                "attributes": attrs,
            },
        )
        record_ids.append(record_id)

    for i, row in enumerate(sources.csv[QUANTITIES], 2):
        eid = row["entity_id"]
        source = [(QUANTITIES, f"R{i}")]
        if eid.startswith("T-"):
            attrs = {
                key: float(row[key]) if row[key] else None
                for key in [
                    "height_m",
                    "root_collar_diameter_cm",
                    "dbh_cm",
                    "canopy_radius_m",
                    "rootball_depth_m",
                ]
            }
            attrs.update(kind="tree", species=row["species"] or None)
        else:
            suffix = eid[-1]
            key = {"A": "p1-native_text-4", "B": "p1-native_text-5", "X": "p1-native_text-6"}[
                suffix
            ]
            source.append(("support-spec.pdf", key))
            attrs = {
                "kind": "support",
                "support_type": "삼각 지주대" if suffix != "X" else None,
                "height_m": {"A": 1.2, "B": 1.8, "X": None}[suffix],
                "specification": "SD-01" if suffix == "A" else None,
                "linked_tree_entity_id": "T-" + suffix if suffix != "X" else None,
                "criterion_requirement_id": "criterion-support" if suffix == "A" else None,
            }
        attrs["quantity_source_ref"] = row_ref(QUANTITIES, f"R{i}")
        material(eid, source, attrs)
    for eid, handle, attrs in [
        (
            "F-1",
            "42",
            {
                "kind": "facility",
                "facility_type": None,
                "specification": None,
                "installation_scope": "도면 F-1 기준점",
            },
        ),
        ("PAVE-1", "45", {"kind": "paving", "material_type": None, "quantity_unit": "m2"}),
        (
            "PIPE-1",
            "46",
            {
                "kind": "utility",
                "pipe_type": None,
                "diameter_mm": None,
                "depth_m": None,
                "protection_width_m": None,
            },
        ),
        (
            "BED-1",
            "44",
            {"kind": "planting_space", "soil_depth_m": None, "slab_depth_limit_m": None},
        ),
    ]:
        material(eid, [("planting-plan.dxf", handle)], attrs)

    edges = []

    def edge(eid, start, end, relation, prop, name, key, requirements=()):
        edges.append(
            {
                "edge_id": eid,
                "from_ref": start,
                "to_ref": end,
                "relation_type": relation,
                "trigger_fields": [prop],
                "scope": scope,
                "requirement_ids": list(requirements),
                "rule_ids": [],
                "evidence": [sources.pin(name, key)],
            }
        )

    edge(
        "tree-support",
        scene_ref("T-A"),
        scene_ref("S-A"),
        "requires_review",
        "root_collar_diameter_m",
        "support-spec.pdf",
        "p1-native_text-4",
        ["criterion-collar", "criterion-support"],
    )
    edge(
        "support-tree",
        scene_ref("S-A"),
        scene_ref("T-A"),
        "requires_review",
        "height_m",
        "support-spec.pdf",
        "p1-native_text-4",
    )
    edge(
        "support-spec",
        scene_ref("S-A"),
        ref("catalog_item", "support-triad", ctx["catalog_version_id"]),
        "paired_spec",
        "height_m",
        "support-detail.dxf",
        "37",
        ["criterion-support"],
    )
    edge(
        "tree-quantity",
        scene_ref("T-A"),
        row_ref(QUANTITIES, "R2"),
        "quantity_link",
        "quantity",
        QUANTITIES,
        "R2",
    )
    edge(
        "support-order",
        scene_ref("S-A"),
        row_ref(ORDER, "R2", "procurement_item"),
        "procurement_link",
        "height_m",
        ORDER,
        "R2",
    )
    edge(
        "normal-order",
        scene_ref("S-B"),
        row_ref(ORDER, "R3", "procurement_item"),
        "procurement_link",
        "height_m",
        ORDER,
        "R3",
    )
    edge(
        "tree-location",
        scene_ref("T-A"),
        scene_ref("BED-1"),
        "located_in",
        "geometry",
        "planting-plan.dxf",
        "44",
    )
    edge(
        "ambiguous-support",
        scene_ref("T-X"),
        scene_ref("S-X"),
        "requires_review",
        "species",
        "support-spec.pdf",
        "p1-native_text-6",
    )
    graphs.create(
        db,
        project,
        actor,
        {
            "graph_version_id": "graph-draft",
            "review_context_id": cid,
            "source_manifest_version_id": source_manifest,
            "edges": edges,
        },
    )
    graphs.review(
        db,
        project,
        FIXTURE_REVIEWER,
        "graph-draft",
        {
            "graph_version_id": "graph-reviewed",
            "decisions": [
                {"edge_id": e["edge_id"], "review_status": "verified"}
                for e in edges
                if e["edge_id"] != "ambiguous-support"
            ],
        },
    )
    graphs.publish(
        db, project, FIXTURE_REVIEWER, "graph-reviewed", {"graph_version_id": "graph-r2"}
    )

    lines = []
    for i, row in enumerate(sources.csv[COST], 2):
        lines.append(
            {
                "line_id": row["line_id"],
                "category": row["category"],
                "inclusion_key": row["inclusion_key"],
                "scope": scope,
                "included_scope": row["scope"],
                "quantity": row["quantity"],
                "unit": row["unit"],
                "unit_price": row["unit_price"] or None,
                "price_unit": row["unit"],
                "currency": row["currency"],
                "as_of": row["as_of"],
                "state": "assumed" if row["unit_price"] else "unknown",
                "provenance_id": provenance(COST, f"R{i}"),
                "recovers_line_id": row["recovers_line_id"] or None,
            }
        )
    tasks = [
        {
            "task_id": r["task_id"],
            "duration_days": r["duration_days"],
            "predecessor_ids": r["predecessors"].split("+") if r["predecessors"] else [],
            "provenance_id": provenance(SCHEDULE, f"R{i}"),
        }
        for i, r in enumerate(sources.csv[SCHEDULE], 2)
    ]
    procurement = [
        {
            "item_ref": row_ref(ORDER, f"R{i}", "procurement_item"),
            "stage": r["stage"],
            "provenance_id": provenance(ORDER, f"R{i}"),
        }
        for i, r in enumerate(sources.csv[ORDER], 2)
    ]
    records.create_economic(
        db,
        project,
        actor,
        {
            "input_version_id": "costs-r2",
            "source_manifest_version_id": source_manifest,
            "cost_policy": "초안·개정 계획 비용, 늦은 발견 추가비, 조기 검토 비용을 별도 시나리오로 구분",
            "scope": scope,
            "assumptions": [
                "합성 비용·공정 입력. 공개 포장 단가는 해당 공종의 서지 참고에만 사용."
            ],
            "cost_lines": lines,
            "procurement": procurement,
            "schedule": {"state": "known", "tasks": tasks, "missing_inputs": []},
        },
    )
    basis.create(
        db,
        project,
        actor,
        {
            "impact_basis_version_id": "basis-r2",
            "graph_version_id": "graph-r2",
            "input_version_id": "costs-r2",
            "source_manifest_version_id": source_manifest,
            "scope": scope,
            "assumptions": ["공정·비용 시나리오의 시험 기준"],
        },
    )
    return {
        "graph_version_id": "graph-r2",
        "input_version_id": "costs-r2",
        "impact_basis_version_id": "basis-r2",
        "provenance_ids": list(opened.values()),
        "record_ids": record_ids,
    }
