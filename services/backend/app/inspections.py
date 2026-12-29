"""Design receipts stay pinned. A document change creates a context, not a new scene."""

from uuid import uuid4

from fastapi import APIRouter
from psycopg.types.json import Jsonb

from . import review_snapshot, source_spatial
from .access import Actor, Document, Key, authorize, mutate
from .asbuilt_api import Match
from .asbuilt_approvals import REVIEWERS, current_branch
from .foundation_refs import document, now
from .inspection_sources import documents, inspect_items
from .store import (
    Problem,
    branch_document,
    checked,
    connect,
    editable_branch,
    insert_row,
    read_one,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}")


def pack_for(db, p):
    row = db.execute(
        "SELECT document FROM p1_data_packs WHERE project_id=%s", (p,)
    ).fetchone()
    return row and row["document"]


def design(db, p, bid, ctx):
    row = db.execute(
        """SELECT r.response->>'receipt_id' AS id FROM command_receipts r
        JOIN events e ON e.project_id=r.project_id AND e.review_context_id=r.response->>'review_context_id'
        AND e.change_set_id=r.response->>'change_set_id'
        JOIN change_sets c ON c.project_id=e.project_id AND c.change_set_id=e.change_set_id
        WHERE r.project_id=%s AND c.branch_id=%s AND r.response->>'scene_revision_id'=%s
        ORDER BY e.sequence DESC LIMIT 1""",
        (p, bid, ctx["scene_revision_id"]),
    ).fetchone()
    if row:
        return review_snapshot.receipt(db, p, row["id"], bid)


def authorize_history(db, p, history):
    for run in history["runs"]:
        review_snapshot.owned_context(db, p, run["branch_id"], run["review_context_id"])
    if history["documents"]:
        review_snapshot.source_access(
            db, p, [s["source_version_id"] for s in history["documents"].values()]
        )


def binding(db, p, bid, cid):
    return db.execute(
        """SELECT b.*,s.document FROM inspection_bindings b
        JOIN import_inputs i ON i.project_id=b.project_id AND i.job_id=b.import_id
        JOIN source_versions s ON s.project_id=i.project_id AND s.id=i.source_id
        WHERE b.project_id=%s AND b.branch_id=%s AND b.context_id=%s""",
        (p, bid, cid),
    ).fetchone()


def history(db, p, bid, cid):
    branch = read_one(db, "branches", "branch_id", p, bid)
    current = branch["active_review_context_id"] == cid
    pack = pack_for(db, p)
    result = {
        "enabled": bool(pack),
        "pending": False,
        "current": current,
        "branch": branch_document(branch),
        "runs": [],
        "decisions": [],
        "documents": None,
        "design_receipt": None,
    }
    if not pack:
        return result
    ctx = review_snapshot.owned_context(db, p, bid, cid)
    result["design_receipt"] = design(db, p, bid, ctx)
    runs = [
        r["document"]
        for r in db.execute(
            """SELECT document FROM inspection_runs
         WHERE project_id=%s AND branch_id=%s ORDER BY sequence""",
            (p, bid),
        )
    ]
    result["runs"] = runs
    result["decisions"] = [
        r["document"]
        for r in db.execute(
            """SELECT document FROM inspection_decisions
         WHERE project_id=%s AND run_id=ANY(%s) ORDER BY document->>'created_at',id""",
            (p, [r["run_id"] for r in runs]),
        )
    ]
    if runs:
        latest = runs[-1]
        result["documents"] = latest["documents"].copy()
        if latest["review_context_id"] != cid and (b := binding(db, p, bid, cid)):
            result["pending"] = True
            s = b["document"]
            result["documents"][b["role"]] = {
                "source_version_id": s["source_version_id"],
                "sha256": s["sha256"],
                "name": s["name"],
                "import_result_id": b["import_id"],
            }
    authorize_history(db, p, result)
    return result


def replace(db, p, bid, ctx, actor, body, latest):
    from .site_lineage import inherit

    role = body["role"]
    src = document(db, p, "source_versions", body["source_version_id"])
    found, parsed = documents(
        db, p, [src], {i["entity_id"] for i in latest["items"]}, role=role
    )
    if src["sha256"] == latest["documents"][role]["sha256"]:
        raise Problem(
            409,
            "UNCHANGED_DOCUMENT",
            "현재 자료와 같은 내용입니다. 검사 판본을 유지했습니다.",
        )
    for item in latest["items"]:
        prior = item[role]["row_key"]
        entry = parsed[role][1].get(item["entity_id"])
        if prior and entry and prior != entry["key"]:
            raise Problem(
                422,
                "DOCUMENT_KEY_CHANGED",
                "같은 대상의 원문 행 키가 다릅니다. 대응 관계를 먼저 검토하세요.",
            )
    # The P1 graph still cites the original row, so retain the design manifest as provenance.
    base = document(db, p, "source_manifests", ctx["source_manifest_version_id"])
    mid, cid = str(uuid4()), str(uuid4())
    ids = list(dict.fromkeys([*base["source_version_ids"], body["source_version_id"]]))
    source_spatial.manifest(
        db, p, {**base, "source_manifest_version_id": mid, "source_version_ids": ids}
    )
    insert_row(
        db,
        "contexts",
        checked(
            "ReviewContext",
            {**ctx, "source_manifest_version_id": mid, "review_context_id": cid},
        ),
    )
    if not db.execute(
        """UPDATE branches SET active_review_context_id=%s,branch_version=branch_version+1
           WHERE project_id=%s AND branch_id=%s AND active_review_context_id=%s RETURNING branch_id""",
        (cid, p, bid, ctx["review_context_id"]),
    ).fetchone():
        review_snapshot.mismatch()
    inherit(db, p, (bid, ctx["review_context_id"]), (bid, cid))
    insert_row(
        db,
        "inspection_bindings",
        {
            "project_id": p,
            "branch_id": bid,
            "context_id": cid,
            "prior_id": latest["run_id"],
            "role": role,
            "import_id": found[role]["import_result_id"],
            "actor": actor,
        },
    )
    return cid


def inspect(db, p, bid, ctx, actor, pack, h):
    receipt = h["design_receipt"]
    if not receipt:
        raise Problem(
            409, "DESIGN_REQUIRED", "현재 분기에서 설계 변경을 먼저 적용하세요."
        )
    manifest = document(db, p, "source_manifests", ctx["source_manifest_version_id"])
    targets = {
        document(db, p, "landscape_records", i)["target"]["id"]
        for i in pack["record_ids"]
    }
    if h["documents"]:
        files = [
            document(db, p, "source_versions", v["source_version_id"])
            for v in h["documents"].values()
        ]
        imports = [v["import_result_id"] for v in h["documents"].values()]
    else:
        files, imports = pack["files"], None
    docs, parsed = documents(db, p, files, targets, imports=imports)
    if not {f["source_version_id"] for f in docs.values()}.issubset(
        manifest["source_version_ids"]
    ):
        review_snapshot.mismatch()
    items = inspect_items(db, p, pack, ctx, parsed)
    impact = db.execute(
        """SELECT r.id FROM change_impact_runs r JOIN change_impact_results v
        ON (v.project_id,v.run_id)=(r.project_id,r.id) WHERE r.project_id=%s AND r.branch_id=%s
        AND r.candidate_context_id=%s AND r.basis_id=%s ORDER BY r.sequence DESC LIMIT 1""",
        (
            p,
            bid,
            receipt["review_context_id"],
            read_one(db, "branches", "branch_id", p, bid)[
                "active_impact_basis_version_id"
            ],
        ),
    ).fetchone()
    prior = h["runs"][-1]["run_id"] if h["runs"] else None
    rid = str(uuid4())
    cid = ctx["review_context_id"]
    run = checked(
        "InspectionRun",
        {
            "project_id": p,
            "branch_id": bid,
            "review_context_id": cid,
            "run_id": rid,
            "scene_revision_id": ctx["scene_revision_id"],
            "design_receipt": receipt,
            "actor": actor,
            "created_at": now(),
            "documents": docs,
            "items": items,
            "impact_run_id": impact and impact["id"],
            "prior_run_id": prior,
        },
    )
    insert_row(
        db,
        "inspection_runs",
        {
            "project_id": p,
            "id": rid,
            "branch_id": bid,
            "context_id": cid,
            "prior_id": prior,
            "document": Jsonb(run),
        },
    )


def decide(db, p, actor, body, run, previous):
    scope, eid = body["scope"], body["entity_id"]
    item = next((i for i in run["items"] if i["entity_id"] == eid), None)
    if not item:
        review_snapshot.mismatch()
    if any(
        d["scope"] == scope and d["entity_id"] == eid and d["run_id"] == run["run_id"]
        for d in previous
    ):
        raise Problem(
            409, "ALREADY_DECIDED", "먼저 저장된 판단이 있습니다. 이력을 다시 여세요."
        )
    action = body["decision"]
    reason = body["reason"].strip()
    state = item["order_state" if scope == "order" else "ab_state"]
    if action == "approve" and state != "match":
        raise Problem(
            409, "NOT_VERIFIED", "불일치 또는 근거 부족 항목을 승인할 수 없습니다."
        )
    if action != "approve" and not reason:
        raise Problem(422, "REASON_REQUIRED", "보류 또는 반려 사유를 남기세요.")
    decision = checked(
        "InspectionDecision",
        {
            "decision_id": str(uuid4()),
            "run_id": run["run_id"],
            "entity_id": eid,
            "scope": scope,
            "action": action,
            "actor": actor,
            "reason": reason or "원문 일치 확인",
            "created_at": now(),
        },
    )
    insert_row(
        db,
        "inspection_decisions",
        {
            "project_id": p,
            "id": decision["decision_id"],
            "run_id": run["run_id"],
            "entity_id": eid,
            "scope": scope,
            "document": Jsonb(decision),
        },
    )


def apply(db, p, actor, body, etag):
    bid, cid = body["branch_id"], body["review_context_id"]
    editable_branch(db, p, bid)
    current_branch(db, p, bid, cid, etag)
    ctx = review_snapshot.owned_context(db, p, bid, cid)
    h = history(db, p, bid, cid)
    latest = h["runs"][-1] if h["runs"] else None
    if (
        body["action"] == "inspect"
        and latest
        and latest["review_context_id"] == cid
        and body["run_id"] is None
    ):
        raise Problem(
            409, "ALREADY_INSPECTED", "이미 검사한 판본입니다. 결과를 다시 여세요."
        )
    if not h["enabled"] or body["run_id"] != (latest and latest["run_id"]):
        review_snapshot.mismatch()
    if body["action"] == "inspect":
        if latest and latest["review_context_id"] == cid:
            raise Problem(
                409, "ALREADY_INSPECTED", "이미 검사한 판본입니다. 결과를 다시 여세요."
            )
        inspect(db, p, bid, ctx, actor, pack_for(db, p), h)
    elif not latest or latest["review_context_id"] != cid:
        review_snapshot.mismatch()
    elif body["action"] == "replace":
        cid = replace(db, p, bid, ctx, actor, body, latest)
    else:
        decide(db, p, actor, body, latest, h["decisions"])
    return checked("InspectionHistory", history(db, p, bid, cid))


def snapshot(db, p, bid, cid, selection):
    run = document(db, p, "inspection_runs", selection["run_id"])
    if (run["branch_id"], run["review_context_id"]) != (bid, cid):
        review_snapshot.mismatch()
    review_snapshot.owned_context(db, p, bid, cid)
    if (
        review_snapshot.receipt(db, p, run["design_receipt"]["receipt_id"], bid)
        != run["design_receipt"]
    ):
        review_snapshot.mismatch()
    decisions = [
        r["document"]
        for r in db.execute(
            """SELECT document FROM inspection_decisions
               WHERE project_id=%s AND run_id=%s ORDER BY id""",
            (p, run["run_id"]),
        )
    ]
    if sorted(selection["decision_ids"]) != [d["decision_id"] for d in decisions]:
        review_snapshot.mismatch()
    return {"run": run, "decisions": decisions}


@router.get("/inspections")
def inspection_history(
    project_id: str, branch_id: str, review_context_id: str, actor: Actor
):
    with connect() as db:
        authorize(db, project_id, actor)
        db.execute(
            "SELECT branch_id FROM branches WHERE project_id=%s AND branch_id=%s FOR SHARE",
            (project_id, branch_id),
        )
        return checked(
            "InspectionHistory", history(db, project_id, branch_id, review_context_id)
        )


@router.post("/inspections")
def record_inspection(
    project_id: str, actor: Actor, key: Key, doc: Document, if_match: Match = None
):
    body = checked("InspectionRequest", doc.root)
    return mutate(
        project_id,
        actor,
        key,
        "record_inspection",
        {"body": body, "etag": if_match},
        lambda db: apply(db, project_id, actor, body, if_match),
        roles=REVIEWERS if body["action"] == "decide" else ("owner", "editor"),
        authorize_replay=lambda db, response: authorize_history(
            db, project_id, response
        ),
    )
