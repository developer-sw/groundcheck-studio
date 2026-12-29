"""Immutable dependencies for the optional detailed review model.

Only IDs and checksums are pinned under the project lock. The worker derives
the geometry from those same immutable inputs, never from the active branch.
"""

from . import facade_review, generation_inputs, review_snapshot, site_review
from .building_height import resolve_building
from .store import Problem, connect, digest


def pin(db, project, actor, snap, request, proof):
    from .detail_glb import GENERATOR

    scene = snap["docs"]["scene"]
    revision = scene["scene_revision_id"]
    if revision != request["scene_revision_id"]:
        review_snapshot.mismatch()
    buildings = [
        e
        for e in scene["entities"]
        if e.get("cad_class") == "building" and e["geometry"]["type"] == "polygon"
    ]
    if not buildings:
        raise Problem(
            422, "DETAIL_BUILDINGS_REQUIRED", "이 판본에 채택한 CAD 건물이 없습니다."
        )
    if any(
        not b.get("height_zones") and not (resolve_building(b)["height_m"] or 0) > 0
        for b in buildings
    ):
        raise Problem(
            422,
            "DETAIL_HEIGHT_REQUIRED",
            "높이가 미확인 또는 상충하는 건물을 먼저 검수하세요.",
        )
    binding = request.get("landscape")
    site = (
        site_review.pins(db, project, revision, actor, binding, proof)
        if binding
        else None
    )
    if site:
        snap["landscape_binding"] = proof.basis()
        ids = {s["source_version_id"] for s in site["drawings"]}
        snap["sources_used"] = sorted(ids.union(snap["sources_used"]))
        review_snapshot.source_access(db, project, ids)
        known = {r["source_version_id"] for r in snap["source_versions"]}
        snap["source_versions"].extend(
            {"source_version_id": s["source_version_id"], "sha256": s["sha256"]}
            for s in site["drawings"]
            if s["source_version_id"] not in known
        )
    # Scene, evidence, calibration and source versions are append-only. The
    # generator version covers both drawing interpreters and display settings.
    identity = {
        "generator": GENERATOR,
        "scene_revision_id": revision,
        "review_context_id": snap["context"]["review_context_id"],
        "scene_sha256": digest(scene),
        "facade_sha256": digest([GENERATOR, buildings, snap["cad"], snap["evidence"]]),
        "site_sha256": digest([GENERATOR, site]) if site else None,
        "source_versions": site["drawings"] if site else [],
        "calibration_id": site["calibration_id"] if site else None,
        "building_count": len(buildings),
        "scope": "campus" if site else "buildings",
    }
    identity["input_sha256"] = digest(identity)
    snap["detail_manifest"] = identity
    # access.mutate serializes requests per project. Coalesce repeated clicks
    # even across different idempotency keys. Never reuse a failed job or
    # another user's pending work.
    row = db.execute(
        """SELECT r.id FROM export_runs r JOIN jobs j
              ON j.project_id=r.project_id AND j.job_id=r.id
            WHERE r.project_id=%s AND r.branch_id=%s AND r.context_id=%s AND r.actor=%s
              AND r.snapshot #>> '{detail_manifest,input_sha256}' = %s
              AND j.status IN ('queued','running','succeeded')
            ORDER BY r.sequence DESC LIMIT 1""",
        (
            project,
            snap["branch_id"],
            identity["review_context_id"],
            actor,
            identity["input_sha256"],
        ),
    ).fetchone()
    return row and row["id"]


def render(snap, actor):
    from .detail_glb import GENERATOR, glb

    project = snap["project_id"]
    pin = snap["detail_manifest"]
    if GENERATOR != pin["generator"]:
        raise Problem(
            409,
            "ENGINE_VERSION_CHANGED",
            "상세 모델 버전이 바뀌었습니다. 다시 요청하세요.",
        )
    revision = pin["scene_revision_id"]
    with connect() as db:
        review_snapshot.access(db, project, actor, snap)
        generation_inputs.authorize_resource(db, project, "scene", revision)
        facades = facade_review.review(db, project, revision)
    sources = pin["source_versions"]
    site = None
    if sources:
        ids = tuple(r["source_version_id"] for r in sources[1:])
        site = site_review.review(
            project,
            revision,
            actor,
            ids,
            branch_id=snap["branch_id"],
            context_id=pin["review_context_id"],
        )
        basis = {k: site[k] for k in ("calibration_id", "matrix", "drawings")}
        if "landscape_binding" in snap:
            basis["binding_sha256"] = site["binding_sha256"]
        edits = site_review.positions(site.get("tree_moves", []))
        if edits:
            basis["positions"] = edits
        if (
            site["scene_revision_id"] != revision
            or digest([GENERATOR, basis]) != pin["site_sha256"]
        ):
            review_snapshot.mismatch()
    if (
        facades["scene_revision_id"] != revision
        or digest(snap["docs"]["scene"]) != pin["scene_sha256"]
    ):
        review_snapshot.mismatch()
    data = glb(snap, facades, site)
    omissions = [
        "검토 모형 · 원문 외관의 창호·난간 깊이와 재질, 미확인 하단의 상대 지면 및 가정 층고는 표시용입니다.",
        "보류 구간과 비교도 추가 식재, 임시 편집·일조·주석은 제외됩니다.",
    ]
    if not site:
        omissions.append(
            "조경 도면을 연결하지 않아 채택 CAD 건물과 판독 가능한 외관만 포함했습니다."
        )
    else:
        omissions.append(
            "교목과 시설의 외형은 개념 표현입니다. 수관폭 누락 시 기호 지름을 사용합니다."
        )
    return data, [], omissions
