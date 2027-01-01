"""Inspect a proposed mapping or attach it to a new immutable review context."""

from uuid import uuid4

from . import site_editions, site_lineage, site_review, site_roles, site_verification
from .access import mutate
from .store import Problem, checked, connect, editable_branch, insert_row, read_one


def _state(scope, status, code, message, **details):
    return checked(
        "SiteConnection",
        {
            **scope.identity(),
            "status": status,
            "code": code,
            "message": message,
            **details,
        },
    )


def _describe(db, scope, proof, *, candidate=False):
    data = proof.inputs
    info = {
        "binding": data.binding,
        "drawings": site_review._drawings(data.records),
        "checks": proof.checks,
        "calibration_id": data.calibration,
        "matrix": list(data.matrix),
        "dependencies": data.dependencies,
    }
    try:
        site_roles.require(proof.checks)
    except Problem as exc:
        status = "conflict" if exc.code == "SITE_ROLE_CONFLICT" else "unverified"
        return _state(scope, status, exc.code, exc.message, **info)
    excluded = []
    site_review.history(
        db,
        scope.project,
        scope.revision,
        data.binding["primary"],
        data.calibration,
        drawing_ids=[f[0] for f in data.files],
        verified=proof.verified,
        adopted_only=True,
        excluded=excluded,
    )
    if excluded:
        info["excluded_tree_moves"] = excluded
    info["proof_sha256"] = proof.sha
    if candidate:
        return _state(
            scope,
            "candidate",
            "SITE_VERIFIED",
            "원본과 역할이 일치합니다. 연결 전까지 저장 장면은 바뀌지 않습니다.",
            **info,
        )
    basis = scope.basis
    if data.dependencies["reader"] != site_editions.LATEST:
        info["available_reader"] = site_editions.LATEST
    return _state(
        scope,
        "linked",
        "SITE_LINKED",
        "이 판본에 연결한 네 도면을 확인했습니다.",
        origin=basis["origin"],
        inherited=basis.get("inherited", False),
        evidence=basis["evidence"],
        **info,
    )


def current(project, revision, actor, branch, context):
    with connect() as db:
        scope = site_lineage.resolve(db, project, actor, revision, branch, context)
        basis = scope.basis
        if scope.choices or basis.get("ambiguous"):
            return _state(
                scope,
                "ambiguous",
                "SITE_AMBIGUOUS",
                "연결 근거가 여러 개입니다. 분기와 검토 판본을 확인하세요.",
                choices=scope.choices,
            )
        if basis.get("detached"):
            return _state(
                scope,
                "detached",
                "SITE_DETACHED",
                "이 판본은 조경 없이 검토하도록 저장했습니다.",
            )
        if not basis:
            # Presence of other DXFs is a recovery hint, never evidence of a role.
            more = db.execute(
                """SELECT 1 FROM source_versions WHERE project_id=%s
                   AND document->>'kind'='dxf' LIMIT 1 OFFSET 1""",
                (project,),
            ).fetchone()
            if more:
                return _state(
                    scope,
                    "unproven",
                    "SITE_NOT_LINKED",
                    "저장된 연결 근거가 없습니다. 도면 네 개의 역할과 판본을 확인해 연결하세요.",
                )
            return _state(
                scope, "none", "SITE_NOT_LINKED", "연결한 조경 도면이 없습니다."
            )
    try:
        with connect() as db:
            inputs = site_verification.capture(
                db,
                project,
                actor,
                revision,
                tuple(basis["ids"][1:]),
                scope.branch,
                scope.context,
            )
        # Show the actual files and conflicting title / schedule in a legacy
        # decision. No capability or proof hash is issued for a failed check.
        proof = inputs.inspect(diagnostics=True)
        with connect() as db:
            inputs.recheck(db, actor)
            return _describe(db, inputs.scope, proof)
    except Problem as exc:
        if exc.status == 403:
            raise
        if exc.status in (404, 503):
            return _state(
                scope,
                "unavailable",
                exc.code,
                "연결 원본을 읽을 수 없습니다. 저장소와 해당 판본의 지문을 확인하세요.",
            )
        status = {
            "SITE_ROLE_CONFLICT": "conflict",
            "SITE_BASIS_CHANGED": "stale",
            "SITE_VERSION_CONFLICT": "stale",
        }.get(exc.code, "unverified")
        return _state(scope, status, exc.code, exc.message)


def _commit(db, project, actor, revision, body, etag, proof):
    branch, context = body["branch_id"], body["base_review_context_id"]
    editable_branch(db, project, branch)
    scope = site_lineage.resolve(db, project, actor, revision, branch, context)
    before = read_one(db, "branches", "branch_id", project, branch)
    if (before["head_revision_id"], before["active_review_context_id"]) != (
        revision,
        context,
    ):
        raise Problem(
            409,
            "CONTEXT_CONFLICT",
            "검토 판본이 변경됐습니다. 최신 장면에서 다시 확인하세요.",
        )
    if not etag:
        raise Problem(428, "ETAG_REQUIRED", "검토한 분기 판본이 필요합니다.")
    if etag != f'"{before["branch_version"]}"':
        raise Problem(
            412, "ETAG_MISMATCH", "분기가 변경됐습니다. 새로고침 후 확인하세요."
        )
    reason = body.get("reason", "").strip()
    if not reason:
        raise Problem(422, "SITE_REASON", "연결 변경 사유를 남겨 주세요.")
    if proof:
        site_roles.require(proof.checks)
        if body.get("proof_sha256") != proof.sha:
            raise Problem(
                409,
                "SITE_STALE_PROOF",
                "확인한 도면과 다릅니다. 원본과 역할을 다시 대조하세요.",
            )
        proof.inputs.recheck(db, actor)
        basis = proof.basis()
    else:
        basis = {
            "detached": True,
            "origin": "manual",
            "evidence": ["review:" + context],
        }
    previous = read_one(db, "contexts", "review_context_id", project, context)
    cid = str(uuid4())
    insert_row(
        db, "contexts", checked("ReviewContext", {**previous, "review_context_id": cid})
    )
    updated = db.execute(
        """UPDATE branches SET active_review_context_id=%s,branch_version=branch_version+1
             WHERE project_id=%s AND branch_id=%s AND branch_version=%s
               AND active_review_context_id=%s AND head_revision_id=%s RETURNING branch_version""",
        (cid, project, branch, before["branch_version"], scope.context, revision),
    ).fetchone()
    if not updated:
        raise Problem(412, "ETAG_MISMATCH", "최신 분기 판본에서 다시 확인하세요.")
    site_lineage.record(
        db,
        project,
        (branch, context),
        (branch, cid),
        basis,
        body["action"],
        actor,
        reason,
    )
    return checked(
        "SiteLinkReceipt",
        {
            "project_id": project,
            "branch_id": branch,
            "branch_version": updated["branch_version"],
            "scene_revision_id": revision,
            "review_context_id": cid,
            "prior_context_id": context,
            "action": body["action"],
            "receipt_id": str(uuid4()),
            **({"proof_sha256": proof.fingerprint(cid)} if proof else {}),
        },
    )


def review_link(project, revision, actor, key, etag, body):
    checked("SiteLinkRequest", body)
    check = body["action"] == "check"
    remove = body["action"] == "disconnect"
    if remove == ("binding" in body) or (remove and "proof_sha256" in body):
        raise Problem(422, "INVALID_INPUT", "연결 시에만 네 도면의 역할을 지정하세요.")
    proof = None
    if not remove:
        other = tuple(body["binding"][role] for role in site_lineage.ROLES[1:])
        with connect() as db:
            inputs = site_verification.capture(
                db,
                project,
                actor,
                revision,
                other,
                body["branch_id"],
                body["base_review_context_id"],
                candidate=True,
            )
        proof = inputs.inspect()
        if check:
            with connect() as db:
                inputs.recheck(db, actor)
                return _describe(db, inputs.scope, proof, candidate=True)
    return mutate(
        project,
        actor,
        key,
        "set_landscape_binding",
        [revision, etag, body],
        lambda db: _commit(db, project, actor, revision, body, etag, proof),
        roles=("owner", "editor"),
    )
