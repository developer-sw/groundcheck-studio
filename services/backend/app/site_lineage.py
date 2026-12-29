"""Resolve branch membership and immutable evidence, without consulting upload order."""

from dataclasses import dataclass

from psycopg.types.json import Jsonb

from . import generation_inputs, review_snapshot, study_branches
from .access import authorize
from .store import Problem, insert_row, read_one

ROLES = ("base", "green", "primary", "planting", "facility")


def _legacy(db, project, branch, context):
    """Only completed publications or an acknowledged application prove a link.

    A reviewer's draft, hold, failure, filename or a neighbouring branch is
    never a source of authority. Conflicting witnesses must remain ambiguous.
    """
    issued = db.execute(
        """SELECT x.id,
                  COALESCE(x.snapshot#>'{detail_manifest,source_versions}',
                           x.snapshot#>'{tree_report,drawings}') AS drawings,
                  COALESCE(x.snapshot#>>'{detail_manifest,calibration_id}',
                           x.snapshot#>>'{tree_report,calibration_id}') AS calibration
             FROM export_runs x
             JOIN jobs j ON (j.project_id,j.job_id)=(x.project_id,x.id)
             JOIN export_artifacts a ON (a.project_id,a.id)=(x.project_id,x.id)
             JOIN contexts c ON (c.project_id,c.review_context_id)=(x.project_id,x.context_id)
            WHERE x.project_id=%s AND x.branch_id=%s AND x.context_id=%s
              AND j.status='succeeded' AND j.review_context_id=x.context_id
              AND (x.snapshot ? 'detail_manifest' OR x.snapshot ? 'tree_report')
              AND x.snapshot->>'project_id'=x.project_id
              AND x.snapshot->>'branch_id'=x.branch_id
              AND x.snapshot#>>'{context,review_context_id}'=x.context_id
              AND x.snapshot#>>'{context,scene_revision_id}'=c.scene_revision_id
              AND COALESCE(x.snapshot#>>'{detail_manifest,scene_revision_id}',
                           x.snapshot#>>'{tree_report,scene_revision_id}')=c.scene_revision_id
              AND COALESCE(x.snapshot#>>'{detail_manifest,review_context_id}',
                           x.snapshot#>>'{tree_report,review_context_id}')=x.context_id
            ORDER BY x.id""",
        (project, branch, context),
    )
    claims = {}
    evidence = []
    for row in issued:
        sheets = row["drawings"]
        if not sheets:
            continue  # An explicitly building-only export says nothing about landscaping.
        if (
            not row["calibration"]
            or not isinstance(sheets, list)
            or not all(
                isinstance(d, dict) and d.get("source_version_id") and d.get("sha256")
                for d in sheets
            )
            or [d.get("role") for d in sheets] != list(ROLES)
        ):
            return {"ambiguous": True}
        key = (row["calibration"], tuple(d["source_version_id"] for d in sheets))
        hashes = [d["sha256"] for d in sheets]
        if claims.setdefault(key, hashes) != hashes:
            return {"ambiguous": True}
        evidence.append("export:" + row["id"])
    receipts = db.execute(
        """SELECT r.response#>>'{receipt,receipt_id}' AS receipt,
                  c.document#>'{tree_move,review,move}' AS move
             FROM change_sets c JOIN events e USING(project_id,change_set_id)
             JOIN contexts k ON (k.project_id,k.review_context_id)=(e.project_id,e.review_context_id)
             JOIN command_receipts r ON r.project_id=c.project_id
              AND r.operation='review_tree_move'
              AND r.response#>>'{receipt,change_set_id}'=c.change_set_id
              AND r.response#>>'{receipt,review_context_id}'=e.review_context_id
              AND r.response#>>'{receipt,scene_revision_id}'=k.scene_revision_id
              AND r.response#>>'{receipt,event_sequence}'=e.sequence::text
              AND r.response->'decision'=c.document->'tree_move'
            WHERE c.project_id=%s AND c.branch_id=%s
              AND (c.base_review_context_id=%s OR e.review_context_id=%s)
              AND c.document->>'origin'='tree_review'
              AND c.document#>>'{tree_move,action}'='apply'
              AND c.document#>>'{tree_move,review,move,branch_id}'=c.branch_id
              AND c.document#>>'{tree_move,review,move,base_review_context_id}'=c.base_review_context_id
              AND c.document#>>'{tree_move,review,move,base_scene_revision_id}'=c.base_scene_revision_id
            ORDER BY c.change_set_id""",
        (project, branch, context, context),
    )
    for row in receipts:
        move = row["move"]
        if (
            not move.get("calibration_id")
            or not isinstance(move.get("drawing_ids"), list)
            or len(move["drawing_ids"]) != len(ROLES)
            or not all(move["drawing_ids"])
        ):
            return {"ambiguous": True}
        claims.setdefault((move["calibration_id"], tuple(move["drawing_ids"])), None)
        evidence.append("receipt:" + row["receipt"])
    if not claims:
        return {}
    if len(claims) != 1:
        return {"ambiguous": True, "evidence": evidence}
    (calibration, ids), hashes = next(iter(claims.items()))
    return {
        "origin": "export" if hashes else "receipt",
        "ids": list(ids),
        "hashes": hashes,
        "calibration": calibration,
        "evidence": evidence,
    }


def claim(db, project, branch, context):
    saved = db.execute(
        """SELECT basis, operation FROM landscape_links
            WHERE project_id=%s AND branch_id=%s AND context_id=%s""",
        (project, branch, context),
    ).fetchone()
    if saved:
        return {**saved["basis"], "inherited": saved["operation"] == "inherit"}
    return _legacy(db, project, branch, context)


def record(db, project, parent, child, basis, operation, actor=None, reason=None):
    insert_row(
        db,
        "landscape_links",
        {
            "project_id": project,
            "branch_id": child[0],
            "context_id": child[1],
            "from_branch_id": parent[0],
            "from_context_id": parent[1],
            "operation": operation,
            "basis": Jsonb(basis),
            "actor": actor,
            "reason": reason,
        },
    )


def inherit(db, project, parent, child):
    """Called within the branch CAS. Never parse or perform network I/O here."""
    # Historical command replay before fixed publications and tree approvals
    # has no landscape basis to inherit. Scope catalog lookups to this schema
    # so we never borrow tables from public while replaying an old snapshot.
    # Once publications exist a missing links table is a migration error.
    if db.execute(
        """SELECT to_regclass(format('%I.landscape_links',current_schema())) IS NULL
              AND to_regclass(format('%I.export_runs',current_schema())) IS NULL AS historical"""
    ).fetchone()["historical"]:
        return
    basis = claim(db, project, *parent)
    if basis and not basis.get("ambiguous"):
        record(db, project, parent, child, basis, "inherit")


@dataclass(frozen=True)
class Scope:
    project: str
    revision: str
    branch: str | None
    context: str | None
    basis: dict
    choices: list

    def identity(self):
        return {
            "project_id": self.project,
            "scene_revision_id": self.revision,
            **({"branch_id": self.branch} if self.branch else {}),
            **({"review_context_id": self.context} if self.context else {}),
        }


def resolve(db, project, actor, revision, branch=None, context=None):
    authorize(db, project, actor)
    generation_inputs.authorize_resource(db, project, "scene", revision)
    read_one(db, "scenes", "scene_revision_id", project, revision)
    if branch:
        study_branches.visible_branch(db, project, branch)
    rows = db.execute(
        """SELECT h.branch_id,h.context_id,b.name
             FROM branch_review_contexts h JOIN contexts c
               ON (c.project_id,c.review_context_id)=(h.project_id,h.context_id)
             JOIN branches b ON (b.project_id,b.branch_id)=(h.project_id,h.branch_id)
            WHERE h.project_id=%s AND c.scene_revision_id=%s
              AND (%s::text IS NULL OR h.branch_id=%s)
              AND (%s::text IS NULL OR h.context_id=%s)
            ORDER BY h.branch_id,h.context_id""",
        (project, revision, branch, branch, context, context),
    ).fetchall()
    if not rows:
        raise Problem(
            409,
            "SITE_CONTEXT_MISMATCH",
            "저장된 분기·장면·검토 판본을 함께 확인하세요.",
        )
    choices = []
    candidates = []
    for row in rows:
        bid, cid = row["branch_id"], row["context_id"]
        try:
            if not branch:
                study_branches.visible_branch(db, project, bid)
            review_snapshot.context_access(db, project, cid)
        except Problem as exc:
            if len(rows) == 1 or exc.status != 403:
                raise
            continue
        choices.append(
            {"branch_id": bid, "review_context_id": cid, "name": row["name"]}
        )
        candidates.append(claim(db, project, bid, cid))
    if not choices:
        raise Problem(
            403, "SOURCE_POLICY_DENIED", "이 장면의 원본 조회 권한이 필요합니다."
        )
    if len(choices) == 1:
        only = choices[0]
        return Scope(
            project,
            revision,
            only["branch_id"],
            only["review_context_id"],
            candidates[0],
            [],
        )
    # A legacy URL may omit the branch. Only the same context with a common
    # witnessed tuple can be read this way. No sibling hold or discard leaks.
    keys = {
        (c["review_context_id"], tuple(b.get("ids", [])), b.get("calibration"))
        for c, b in zip(choices, candidates, strict=True)
    }
    if (
        len(keys) == 1
        and candidates[0].get("ids")
        and all(
            (b.get("hashes"), b.get("signature"))
            == (candidates[0].get("hashes"), candidates[0].get("signature"))
            for b in candidates
        )
    ):
        return Scope(
            project, revision, None, choices[0]["review_context_id"], candidates[0], []
        )
    return Scope(project, revision, branch, context, {"ambiguous": True}, choices)
