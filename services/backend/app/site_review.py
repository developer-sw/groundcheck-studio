"""Immutable CAD layers plus reviewed positions for one scene lineage."""

import hashlib
import io
import json
from functools import lru_cache
from threading import BoundedSemaphore
from zipfile import ZIP_STORED, ZipFile

import numpy as np
import shapely as shp

from . import (
    cad_store,
    cad_units,
    facade_review,
    generation_inputs,
    import_jobs,
    source_objects,
)
from .access import authorize
from .site_editions import ANNEX_VIEW, PLAN_VIEW
from .site_lineage import ROLES
from .store import Problem, checked, connect, scene

slots = BoundedSemaphore(2)


def _context(db, project, actor, revision, other, *, include_scene=False):
    authorize(db, project, actor)
    generation_inputs.authorize_resource(db, project, "scene", revision)
    layout = scene(db, project, revision, reuse_validation=True)
    buildings = [
        e
        for e in layout["entities"]
        if e.get("cad_class") == "building" and e["geometry"]["type"] == "polygon"
    ]
    anchors = [e["evidence_ids"][0] for e in buildings if e["evidence_ids"]]
    refs = facade_review._anchors(db, project, anchors) if anchors else {}
    base = {
        (r["sid"], r["result"].get("calibration_version_id")) for r in refs.values()
    }
    if (
        len(base) != 1
        or len(anchors) != len(buildings)
        or any(i not in refs for i in anchors)
        or cad_units.held_anchors(db, project, anchors)
    ):
        raise Problem(
            422, "SITE_FRAME_REQUIRED", "건물의 공통 원본과 검산점을 확인하세요."
        )
    sid, cid = next(iter(base))
    cal = refs[anchors[0]]["calibration"]
    if (
        not cal
        or cal["status"] != "confirmed"
        or cal["frame_version_id"] != layout["frame_version_id"]
        or cal["source_version_id"] != sid
        or cal.get("source_axis") != "y_up"
        or cad_units.check_error(cal) is None
    ):
        raise Problem(
            422,
            "SITE_FRAME_REQUIRED",
            "건물 원본에서 보정점 두 개와 독립 검산점을 확인하세요.",
        )
    records = cad_store.sources(db, project, (sid, *other))
    if len({r["sha256"] for r in records}) != len(ROLES) or any(
        r["kind"] != "dxf" for r in records
    ):
        raise Problem(
            422, "SITE_FILE_SET", "각 역할에 서로 다른 DXF 판본을 선택하세요."
        )
    if sum(r["size_bytes"] for r in records) > 120 * 1024 * 1024:
        raise Problem(422, "DXF_RESOURCE_LIMIT", "도면 묶음이 처리 한도를 초과합니다.")
    return (
        records,
        cid,
        tuple(cal["matrix_row_major"]),
        (layout["entities"] if include_scene else buildings),
    )


@lru_cache(maxsize=2)
def _layers(project, files, matrix, reader_version=1):
    # No client-supplied archive or paths. Only role names enter the isolated parser.
    data = io.BytesIO()
    with ZipFile(data, "w", compression=ZIP_STORED) as bundle:
        bundle.writestr("matrix", json.dumps(matrix))
        bundle.writestr("plan_review", PLAN_VIEW)
        bundle.writestr("annex", ANNEX_VIEW)
        for role, (_, sha, key) in zip(ROLES, files, strict=True):
            raw = source_objects.get_blob(key)
            if hashlib.sha256(raw).hexdigest() != sha:
                raise Problem(503, "STORAGE_INTEGRITY", "저장 원본의 해시가 다릅니다.")
            bundle.writestr(role, raw)
    try:
        result = import_jobs.parse_isolated(
            None, "site_study", data.getvalue(), reader_version
        )
    except ValueError as exc:
        if str(exc) == "SITE_PLANTING_ROLES":
            raise Problem(
                422,
                "SITE_PLANTING_ROLES",
                "교목 수량표가 비교도에서만 발견됐습니다. 교목과 관목·초화 판본을 확인하세요.",
            ) from exc
        raise Problem(
            422, str(exc), "공통 참조와 단위, 도면 종류 및 읽기 한도를 확인하세요."
        ) from exc
    # The isolated reader is a new process. During a code change it can
    # understand a different optional archive member than this process.
    # Reject incomplete replies before lru_cache or export can reuse them.
    annex = result.get("annex")
    from . import route_plan, site_equipment, site_street, site_surfaces

    if (
        not annex
        or annex.get("edition") != ANNEX_VIEW
        or not site_equipment.complete(result)
        or not site_street.complete(result)
        or not site_surfaces.complete(result)
        or not route_plan.complete(result)
    ):
        raise Problem(
            503,
            "SITE_PLAN_VERSION",
            "원선 판독기와 조회 서버의 버전이 다릅니다. 같은 버전으로 맞춘 뒤 다시 조회하세요.",
        )
    return checked("SiteLayers", result)


def outline_checks(trees, buildings):
    """Check only source symbol disks. Never infer clearance from a drawing symbol."""
    if not trees or not buildings:
        return []
    # One vector of points per survey and one GEOS boundary per footprint.
    # Keep O(tree count) temporary space, even for large building sets. Gather
    # sparse hits by source index to retain the original tree/building ordering.
    centers = shp.points([tree["xy"] for tree in trees])
    radii = np.array([(tree["symbol_m"] or 0) / 2 for tree in trees])
    hits = [[] for _ in trees]
    for building in buildings:
        rings = building["geometry"]["rings"]
        shape = shp.Polygon(rings[0], rings[1:])
        inside = shp.contains(shape, centers)
        overlaps = np.maximum(0.0, radii - shp.distance(centers, shape.boundary))
        for i in np.flatnonzero(inside | (overlaps > 1e-8)):
            hits[i].append(
                {
                    "entity_id": building["entity_id"],
                    "path": trees[i]["path"],
                    "center_inside": bool(inside[i]),
                    "symbol_overlap_m": float(overlaps[i]),
                }
            )
    return [row for group in hits for row in group]


def _drawings(records):
    return [
        {"role": role, **{k: r[k] for k in ("source_version_id", "sha256", "name")}}
        for role, r in zip(ROLES, records, strict=True)
    ]


def decisions(
    db,
    project,
    revision,
    primary,
    calibration,
    *,
    adopted_only=False,
    branch_id=None,
):
    # Published moves travel with scene ancestry. Holds and discards belong
    # only to the reviewing branch. Old revision-only links cannot distinguish
    # two branches sharing that scene, so expose only adopted moves in that case.
    rows = db.execute(
        """WITH RECURSIVE lineage AS (
            SELECT scene_revision_id,parent_revision_id FROM scenes
              WHERE project_id=%s AND scene_revision_id=%s
            UNION ALL
            SELECT s.scene_revision_id,s.parent_revision_id FROM scenes s
              JOIN lineage l ON s.scene_revision_id=l.parent_revision_id
              WHERE s.project_id=%s
        )
        SELECT c.document->'tree_move' AS decision FROM change_sets c
        LEFT JOIN events e USING(project_id,change_set_id)
        LEFT JOIN contexts k USING(project_id,review_context_id)
        JOIN lineage l ON l.scene_revision_id=CASE
            WHEN c.document->'tree_move'->>'action'='apply' THEN k.scene_revision_id
            ELSE c.base_scene_revision_id END
        WHERE c.project_id=%s AND c.document->>'origin'='tree_review'
          AND c.document#>>'{tree_move,review,move,drawing_ids,2}'=%s
          AND c.document#>>'{tree_move,review,move,calibration_id}'=%s
          AND (e.change_set_id IS NOT NULL OR (NOT %s AND c.branch_id=(
              SELECT min(h.branch_id)
              FROM branch_review_contexts h
              JOIN contexts ctx ON ctx.project_id=h.project_id
                AND ctx.review_context_id=h.context_id
              WHERE h.project_id=%s AND ctx.scene_revision_id=%s
                AND (%s::text IS NULL OR h.branch_id=%s)
              HAVING count(DISTINCT h.branch_id)=1
          )))
        ORDER BY c.document#>>'{tree_move,created_at}', c.change_set_id""",
        (
            project,
            revision,
            project,
            project,
            primary,
            calibration,
            adopted_only,
            project,
            revision,
            branch_id,
            branch_id,
        ),
    )
    return [row["decision"] for row in rows]


def history(
    db,
    project,
    revision,
    primary,
    calibration,
    *,
    drawing_ids,
    verified=(),
    adopted_only=False,
    branch_id=None,
    context_id=None,
    excluded=None,
):
    """Keep only independently verified role sets and an unbroken chain per insertion.

    Before role verification a receipt could contain a wrong *other* sheet
    while having the correct tree drawing and calibration. Never revive such
    a move (or a later one based on it) by simply reconnecting valid sheets.
    """
    trail = []
    previous = {}
    accepted = {tuple(drawing_ids), *map(tuple, verified)}
    for decision in decisions(
        db,
        project,
        revision,
        primary,
        calibration,
        branch_id=branch_id,
        adopted_only=adopted_only,
    ):
        move = decision["review"]["move"]
        path = move["path"]
        if tuple(move["drawing_ids"]) not in accepted or decision["review"][
            "previous_id"
        ] != previous.get(path):
            if excluded is not None and decision["action"] == "apply":
                excluded.append(decision["id"])
            continue
        if decision["action"] == "apply":
            previous[path] = decision["id"]
        else:
            if move["drawing_ids"] != drawing_ids:
                continue
            if (
                context_id
                and move["base_scene_revision_id"] == revision
                and move["base_review_context_id"] != context_id
            ):
                continue
        trail.append(decision)
    return trail


def positions(decisions):
    return {
        d["review"]["move"]["path"]: {
            "target_xy": d["review"]["target_xy"],
            "id": d["id"],
        }
        for d in decisions
        if d["action"] == "apply"
    }


def positioned(layers, moves):
    if not moves:
        return layers
    trees = []
    for tree in layers["trees"]:
        edit = moves.get(tree["path"])
        if edit:
            tree = {
                **tree,
                "source_xy": tree["xy"],
                "move_id": edit["id"],
                "xy": edit["target_xy"],
            }
        trees.append(tree)
    return {**layers, "trees": trees}


def pins(db, project, revision, actor, binding, proof):
    """Validate the immutable drawing set without running a parser under a write lock."""
    if not proof or proof.inputs.candidate or proof.inputs.binding != binding:
        raise Problem(409, "SITE_NOT_LINKED", "확인한 조경 도면 판본을 선택하세요.")
    inputs = proof.inputs
    inputs.recheck(db, actor)
    edits = positions(
        history(
            db,
            project,
            revision,
            binding["primary"],
            inputs.calibration,
            drawing_ids=[f[0] for f in inputs.files],
            verified=proof.verified,
            adopted_only=True,
        )
    )
    return {
        **({"positions": edits} if edits else {}),
        "calibration_id": inputs.calibration,
        "matrix": list(inputs.matrix),
        "drawings": _drawings(inputs.records),
        "binding_sha256": proof.sha,
    }


def annex_basis(db, project, drawings, binding):
    """Order originals by the authenticated role set, never by filename."""
    from .building_lines import lineage

    origins = lineage(db, project, [r["source_version_id"] for r in drawings])
    return {
        "edition": ANNEX_VIEW,
        "binding_sha256": binding,
        "origins": [
            {"drawing": d["role"], "originals": origins.get(d["source_version_id"], [])}
            for d in drawings
        ],
    }


def review(
    project,
    revision,
    actor,
    other,
    *,
    branch_id=None,
    context_id=None,
    include_receipts=False,
    include_plan=False,
    include_annex=False,
    comparison=False,
):
    from .site_regions import strip_curves
    from .site_verification import verify

    proof = verify(
        project, actor, revision, other, branch_id, context_id, candidate=comparison
    )
    data = proof.inputs
    records, cid, matrix = data.records, data.calibration, data.matrix
    buildings = [
        e
        for e in data.entities
        if e.get("cad_class") == "building" and e["geometry"]["type"] == "polygon"
    ]
    with slots:
        layers = data.layers()
    # Re-authorize after the potentially long parse without holding a DB connection.
    with connect() as db:
        data.recheck(db, actor)
        if (include_plan or include_annex) and "annex" in layers:
            annex = annex_basis(db, project, _drawings(records), proof.sha)
        else:
            annex = None
        excluded = []
        trail = (
            []
            if comparison
            else history(
                db,
                project,
                revision,
                other[1],
                cid,
                branch_id=branch_id,
                context_id=data.scope.context,
                drawing_ids=[f[0] for f in data.files],
                verified=proof.verified,
                excluded=excluded,
            )
        )
        # Show the original acknowledgements for this visible ancestry. These
        # are separate from the current user's undo-eligible command receipts.
        applied = [d["id"] for d in trail if d["action"] == "apply"]
        receipts = []
        if include_receipts and applied:
            rows = db.execute(
                """SELECT response->'receipt' AS receipt FROM command_receipts
                   WHERE project_id=%s AND operation='review_tree_move'
                     AND response#>>'{receipt,change_set_id}'=ANY(%s)
                   ORDER BY (response#>>'{receipt,event_sequence}')::bigint""",
                (project, applied),
            )
            receipts = [row["receipt"] for row in rows]
    layers = positioned(strip_curves(layers), positions(trail))
    # Read-only cursor evidence is not part of approved geometry or
    # historic reports and exports. strip_curves returns a fresh mapping.
    if not include_plan:
        layers.pop("plan_review", None)
    if annex:
        # The shared parser cache contains no actor-specific lineage.
        layers["annex"] = {**layers["annex"], "origins": annex["origins"]}
    else:
        layers.pop("annex", None)
    return {
        **({"excluded_tree_moves": excluded} if excluded else {}),
        **({"tree_moves": trail} if trail else {}),
        **({"tree_receipts": receipts} if receipts else {}),
        **({"branch_id": data.scope.branch} if data.scope.branch else {}),
        **({"review_context_id": data.scope.context} if data.scope.context else {}),
        "binding_sha256": proof.sha,
        "comparison_only": comparison,
        "scene_revision_id": revision,
        "calibration_id": cid,
        "matrix": list(matrix),
        "drawings": _drawings(records),
        "layers": layers,
        "checks": outline_checks(layers["trees"], buildings),
    }
