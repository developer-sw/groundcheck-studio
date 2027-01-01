"""A CAD tree is an insertion path on an immutable source, not a second scene entity."""

import math
from datetime import UTC, datetime
from uuid import uuid4

from . import (
    commands,
    site_editions,
    site_review,
    site_verification,
    sun_study,
    tree_metrics,
)
from .access import mutate
from .store import Problem, checked, connect, digest

ALGORITHM = "planting-position/3"
LEGACY_ALGORITHM = "planting-position/2"


def offset(matrix, delta):
    """CAD metres -> project metres. Calibration absorbs source units once."""
    turn = math.radians(sun_study.rotation(matrix))
    c, s = math.cos(turn), math.sin(turn)
    dx, dy = delta
    if not math.isfinite(math.hypot(dx, dy)) or math.hypot(dx, dy) > 10000:
        raise Problem(422, "MOVE_RANGE", "도면 변위와 미터 단위를 확인하세요.")
    return c * dx + s * dy, -s * dx + c * dy


def _evaluate(project, actor, move):
    ids = move["drawing_ids"]
    rev = move["base_scene_revision_id"]
    proof = site_verification.verify(
        project,
        actor,
        rev,
        tuple(ids[1:]),
        move["branch_id"],
        move["base_review_context_id"],
    )
    data = proof.inputs
    records, cid, matrix, entities = (
        data.records,
        data.calibration,
        data.matrix,
        data.entities,
    )
    with connect() as db:
        if (
            cid != move["calibration_id"]
            or [r["source_version_id"] for r in records] != ids
        ):
            raise Problem(409, "TREE_FRAME", "원본 도면 및 보정 판본이 다릅니다.")
        trail = site_review.history(
            db,
            project,
            rev,
            ids[2],
            cid,
            drawing_ids=ids,
            verified=proof.verified,
            adopted_only=True,
        )
    positions = site_review.positions(trail)
    with site_review.slots:
        layers = site_review.positioned(data.layers(), positions)
        matches = [t for t in layers["trees"] if t["path"] == move["path"]]
        if len(matches) != 1:
            raise Problem(422, "TREE_PATH", "교목 원문 배치 경로가 없거나 중복됩니다.")
        tree = matches[0]
        start = tree["xy"]
        dx, dy = offset(matrix, move["delta_m"])
        target = [start[0] + dx, start[1] + dy]
        if move["inverse_of"] is not None:
            previous = next((d for d in trail if d["id"] == move["inverse_of"]), None)
            if (
                not previous
                or previous["id"] != tree.get("move_id")
                or math.dist(previous["review"]["start_xy"], target) > 1e-8
            ):
                raise Problem(
                    409, "TREE_HISTORY", "직전 이동과 복구 기준을 확인하세요."
                )
            target = previous["review"]["start_xy"]
        comparison = tree_metrics.compare(
            entities, layers, matrix, tree["path"], target, move["light"], move["days"]
        )
        reasons = comparison["after"]["blocked_reasons"]
        if any(
            t["path"] != tree["path"] and math.dist(target, t["xy"]) < 1e-7
            for t in layers["trees"]
        ):
            reasons.append("다른 교목과 기준점이 같습니다.")
        if math.dist(start, target) < 1e-8:
            reasons.append("이동 변위가 없습니다.")
    reader = data.dependencies.get("reader", site_editions.ORIGINAL)
    review = {
        "move": move,
        "source_xy": tree.get("source_xy", start),
        "start_xy": start,
        "target_xy": target,
        "previous_id": tree.get("move_id"),
        "comparison": comparison,
        "basis_sha256": digest(
            [
                ALGORITHM
                if site_editions.READERS[reader] >= site_editions.BOUNDARY
                else LEGACY_ALGORITHM,
                proof.sha,
                sun_study.VERSION,
                project,
                site_review._drawings(records),
                matrix,
                entities,
                positions,
            ]
        ),
    }
    return checked("TreeReview", {**review, "preview_sha256": digest(review)}), data


def review(project, revision, actor, key, etag, body):
    checked("TreeMoveRequest", body)
    move, action = body["move"], body["action"]
    if revision != move["base_scene_revision_id"]:
        raise Problem(409, "TREE_REVISION", "요청 판본이 바뀌었습니다.")
    result, inputs = _evaluate(project, actor, move)
    if action == "preview":
        with connect() as db:
            inputs.recheck(db, actor)
            commands.current_base(db, project, {**move, "origin": "tree_review"})
        return {"review": result, "decision": None, "receipt": None}

    def decide(db):
        change_id = str(uuid4())
        reason = body["reason"].strip()
        if not reason:
            raise Problem(422, "TREE_REASON", "검토 이유를 남겨 주세요.")
        decision = checked(
            "TreeDecision",
            {
                "id": change_id,
                "review": result,
                "reason": reason,
                "action": action,
                "actor": actor,
                "created_at": datetime.now(UTC).isoformat(timespec="microseconds"),
            },
        )
        change = {
            "project_id": project,
            "branch_id": move["branch_id"],
            "change_set_id": change_id,
            "base_scene_revision_id": revision,
            "base_review_context_id": move["base_review_context_id"],
            "origin": "tree_review",
            "tree_move": decision,
            "reason": reason,
            "commands": [],
            "evidence_ids": [],
        }
        branch = commands.current_base(db, project, change)
        inputs.recheck(db, actor)
        if not etag:
            raise Problem(428, "ETAG_REQUIRED", "검토한 브랜치의 판본이 필요합니다.")
        if etag != '"{}"'.format(branch["branch_version"]):
            raise Problem(412, "ETAG_MISMATCH", "최신 판본을 열고 다시 비교하세요.")
        if body["preview_sha256"] != result["preview_sha256"]:
            raise Problem(409, "STALE_PREVIEW", "변위 또는 비교 기준이 바뀌었습니다.")
        commands.store_change(db, project, checked("ChangeSet", change))
        receipt = None
        if action == "apply":
            reasons = result["comparison"]["after"]["blocked_reasons"]
            if reasons:
                raise Problem(422, "TREE_BLOCKED", " ".join(reasons))
            candidate = commands.materialize(db, project, change, {})
            context = {
                "scene_revision_id": candidate["candidate_scene_revision_id"],
                "review_context_id": candidate["candidate_review_context_id"],
            }
            receipt = commands.commit_preview(
                db, project, actor, branch, change_id, context
            )
        return checked(
            "TreeResult", {"review": result, "decision": decision, "receipt": receipt}
        )

    # Parsing, geometry and solar work never run under the project write lock.
    return mutate(
        project,
        actor,
        key,
        "review_tree_move",
        [body, etag],
        decide,
        roles=("owner", "editor"),
    )
