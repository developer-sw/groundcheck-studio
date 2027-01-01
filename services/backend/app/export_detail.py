"""Immutable dependencies for the optional detailed review model.

Only IDs and checksums are pinned under the project lock. The worker derives
the geometry from those same immutable inputs, never from the active branch.
"""

from . import (
    building_details,
    building_lines,
    cad_units,
    facade_review,
    generation_inputs,
    review_snapshot,
    site_review,
    wall_review,
)
from .building_height import resolve_building
from .detail_lines import PLAN_ENCODING
from .store import Problem, connect, digest


def _plan_inputs(db, project, scene):
    ids = [
        e["evidence_ids"][0]
        for e in scene["entities"]
        if e.get("cad_class") == "building" and e["evidence_ids"]
    ]
    anchors = facade_review._anchors(db, project, ids) if ids else {}
    if not anchors:
        raise Problem(422, "NO_PLAN_LINES", "원선과 연결된 건물이 없습니다.")
    cad_units.require_import_scale(db, project, list(anchors))
    sources = {a["sid"]: a["source"]["sha256"] for a in anchors.values()}
    review_snapshot.source_access(db, project, set(sources))
    return {
        "edition": building_lines.EDITION,
        "sources": sources,
        "originals": building_lines.lineage(db, project, list(sources)),
    }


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
    files = {}
    if site:
        from .detail_annex import appearance

        identity["annex_appearance"] = appearance()
        identity["annex"] = site_review.annex_basis(
            db, project, site["drawings"], site["binding_sha256"]
        )
        files.update(
            {
                row["source_version_id"]: row["sha256"]
                for origin in identity["annex"]["origins"]
                for row in origin["originals"]
            }
        )
    if request.get("building_lines"):
        plan = _plan_inputs(db, project, scene)
        identity["building_lines"] = plan
        identity["wall_edition"] = wall_review.EDITION
        identity["plan_encoding"] = PLAN_ENCODING
        files.update(
            {
                v["source_version_id"]: v["sha256"]
                for group in plan["originals"].values()
                for v in group
            }
        )
        files.update(plan["sources"])
        if site:
            ids = [d["source_version_id"] for d in site["drawings"][:2]]
            origins = {
                k: v["originals"]
                for k, v in zip(ids, identity["annex"]["origins"][:2], strict=True)
            }
            identity["exterior"] = {
                "edition": building_details.EDITION,
                "binding_sha256": site["binding_sha256"],
                "originals": [origins.get(i, []) for i in ids],
            }
    if files:
        known = {r["source_version_id"] for r in snap["source_versions"]}
        snap["sources_used"] = sorted(set(snap["sources_used"]) | files.keys())
        snap["source_versions"].extend(
            {"source_version_id": sid, "sha256": sha}
            for sid, sha in sorted(files.items())
            if sid not in known
        )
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
    from .detail_annex import appearance
    from .detail_glb import GENERATOR, glb
    from .site_editions import ANNEX_VIEW

    project = snap["project_id"]
    pin = snap["detail_manifest"]
    if "annex" in pin:
        # A different font in an older saved receipt is independently
        # diagnosable, even if the receipt predates explicit plan editions.
        paint = pin.get("annex_appearance") or {}
        if pin["annex"].get("edition") != ANNEX_VIEW and paint.get(
            "font_sha256"
        ) == appearance().get("font_sha256"):
            raise Problem(
                503,
                "SITE_PLAN_VERSION",
                "원선 판독기와 발급 워커를 동일 버전으로 맞춘 후 다시 시도하세요.",
            )
    if (
        GENERATOR != pin["generator"]
        or pin.get("wall_edition", wall_review.EDITION) != wall_review.EDITION
        or pin.get("plan_encoding", PLAN_ENCODING) != PLAN_ENCODING
        or ("annex" in pin and pin.get("annex_appearance") != appearance())
    ):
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
        lines = None
        if "building_lines" in pin:
            if (
                _plan_inputs(db, project, snap["docs"]["scene"])
                != pin["building_lines"]
            ):
                review_snapshot.mismatch()
            lines = building_lines.review(
                db, project, revision, facades, include_walls="wall_edition" in pin
            )
            if (
                _plan_inputs(db, project, snap["docs"]["scene"])
                != pin["building_lines"]
            ):
                review_snapshot.mismatch()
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
            include_annex="annex" in pin,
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
    options = {"lines": lines} if lines else {}
    if "exterior" in pin:
        proof = pin["exterior"]
        if not site or not lines or proof["edition"] != building_details.EDITION:
            review_snapshot.mismatch()
        exterior = building_details.review(
            project,
            revision,
            actor,
            snap["branch_id"],
            pin["review_context_id"],
            site["binding_sha256"],
        )
        if proof != {
            k: exterior[k] for k in ("edition", "binding_sha256", "originals")
        }:
            review_snapshot.mismatch()
        options["exterior"] = exterior
    data = glb(snap, facades, site, **options)
    omissions = [
        "검토 모형 · 원문 외관의 창호·난간 깊이와 재질, 미확인 하단의 상대 지면 및 가정 층고는 표시용입니다.",
        "보류 구간과 비교도 추가 식재, 임시 편집·일조·주석은 제외됩니다.",
    ]
    if "annex" in pin:
        omissions.append(
            "부대시설 후보는 상대 지면의 원선·해치입니다. 문자 위치·대체 글꼴은 용도나 물량을 확정하지 않습니다. 문자 표시 보류는 metadata_only, 선과 해치는 선·투명 재질 지원 뷰어에서 확인하세요."
        )
    if "exterior" in pin:
        omissions.append(
            "외부 원선·점형 기호는 상대 지면 선입니다. 문자는 메타데이터로 보존하며 개방·기둥·돌기 높이는 미확인입니다."
        )
        if exterior["warnings"]:
            omissions.append(
                "판독 보류 경계가 있습니다. 외부 평면 근거의 warnings에서 확인하세요."
            )
    if lines:
        omissions.append(
            "원선은 건물 기준면의 별도 선 노드입니다. 원문으로 입증되지 않은 수직 형상은 생성하지 않습니다."
        )
        if any(not b["paths"] or b["warnings"] for b in lines["buildings"]):
            omissions.append(
                "판독 보류 원선이 있습니다. 건물별 원선 노드와 보류 사유를 확인하세요."
            )
    if not site:
        omissions.append(
            "조경 도면을 연결하지 않아 채택 CAD 건물과 판독 가능한 외관만 포함했습니다."
        )
    else:
        omissions.append(
            "교목과 시설의 외형은 개념 표현입니다. 수관폭 누락 시 기호 지름을 사용합니다."
        )
    return data, [], omissions
