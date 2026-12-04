"""Human decisions and immutable requirement sets on the main project branch."""

from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Header
from psycopg.types.json import Jsonb

from . import catalogs, source_spatial
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .store import Problem, checked, connect, read_one
from .workspace import page

router = APIRouter(prefix="/api/v1/projects/{project_id}")
REVIEWERS = ("owner", "reviewer")


def latest_review(db, p, cid):
    row = db.execute(
        """SELECT document FROM requirement_decisions WHERE project_id=%s AND candidate_id=%s
           ORDER BY sequence DESC LIMIT 1""",
        (p, cid),
    ).fetchone()
    return row["document"] if row else None


def basis(db, p, context_id):
    branch = read_one(db, "branches", "branch_id", p, "branch_main")
    if branch["active_review_context_id"] != context_id:
        raise Problem(409, "CONTEXT_CONFLICT", "Reload the active review context.")
    return read_one(db, "contexts", "review_context_id", p, context_id), branch


def signature(req):
    return (req.get("target"), req.get("topic"), tuple(sorted(req["scope_entity_ids"])))


def measurements(req):
    result = {}
    for v in req["values"]:
        if v["state"] == "unknown":
            continue
        unit, value = v["unit"], v["value"]
        if unit == "mm" and type(value) in (int, float):
            unit, value = "m", value / 1000
        result[v["key"]] = (value, unit)
    return result


def review(db, p, actor, cid, body):
    checked("ReviewRequirement", body)
    ctx, _ = basis(db, p, body["base_review_context_id"])
    row = read_one(db, "requirement_candidates", "id", p, cid)
    version = read_one(db, "extraction_runs", "id", p, row["run_id"])
    if version["request"]["base_review_context_id"] != ctx["review_context_id"]:
        raise Problem(
            409, "CONTEXT_CONFLICT", "Run extraction again against the current context."
        )
    previous = latest_review(db, p, cid)
    if (previous and previous["review_id"]) != body["previous_review_id"]:
        raise Problem(
            409, "REVIEW_CONFLICT", "Another reviewer saved a decision. Reload it."
        )
    candidate, req = row["document"], dict(body["requirement"])
    original = candidate["requirement"]
    if (
        req["requirement_id"] != original["requirement_id"]
        or req["evidence_ids"] != original["evidence_ids"]
    ):
        raise Problem(
            422, "INVALID_EVIDENCE", "Keep the candidate's verified original evidence."
        )
    keys = {v["key"] for v in req["values"]}
    if len(keys) != len(req["values"]) or any(
        not v["evidence_ids"]
        or not set(v["evidence_ids"]).issubset(original["evidence_ids"])
        or (v["state"] == "unknown") != (v["value"] is None)
        for v in req["values"]
    ):
        raise Problem(
            422,
            "INVALID_REQUIREMENT",
            "Each value needs consistent evidence, units and known state.",
        )
    action, note = body["action"], body["note"].strip()
    edited = any(
        req.get(k) != original.get(k)
        for k in (
            "text",
            "target",
            "topic",
            "strength",
            "values",
            "scope_entity_ids",
            "supersedes_requirement_id",
        )
    )
    if not note and (
        edited
        or action != "approve"
        or candidate["clarification_questions"]
        or candidate.get("conflict_candidate_ids")
    ):
        raise Problem(
            422, "REVIEW_NOTE_REQUIRED", "Record the reason for the reviewer decision."
        )
    prior_id = req["supersedes_requirement_id"]
    revision = 1
    if prior_id:
        current = read_one(
            db, "requirement_sets", "id", p, ctx["requirement_set_version_id"]
        )["document"]
        prior = next(
            (r for r in current["requirements"] if r["requirement_id"] == prior_id),
            None,
        )
        if not prior:
            raise Problem(
                409, "REQUIREMENT_SUPERSEDED", "Choose a requirement in the active set."
            )
        revision = prior["revision"] + 1
    req.update(
        status={"approve": "accepted", "reject": "rejected", "defer": "proposed"}[
            action
        ],
        revision=revision,
        review_note=note or None,
    )
    rid = str(uuid4())
    decision = checked(
        "RequirementDecision",
        {
            "review_id": rid,
            "requirement_candidate_id": cid,
            "base_review_context_id": ctx["review_context_id"],
            "action": action,
            "requirement": req,
            "note": note,
            "reviewer_id": actor,
            "reviewed_at": datetime.now(UTC).isoformat(),
        },
    )
    db.execute(
        "INSERT INTO requirement_decisions(project_id,id,candidate_id,document) VALUES (%s,%s,%s,%s)",
        (p, rid, cid, Jsonb(decision)),
    )
    return decision


def approved_items(db, p, context_id, body):
    items, review_ids = body["items"], body.get("review_ids")
    if not items:
        raise Problem(
            422, "NO_APPROVED_ITEMS", "Choose at least one approved decision."
        )
    # Original CreateRequirementSet clients may supply just the approved items.
    if review_ids is None:
        review_ids = []
        for req in items:
            row = db.execute(
                """SELECT id FROM requirement_decisions WHERE project_id=%s
                AND document->>'base_review_context_id'=%s AND document->'requirement'=%s
                AND document->>'action'='approve' ORDER BY sequence DESC LIMIT 1""",
                (p, context_id, Jsonb(req)),
            ).fetchone()
            if not row:
                raise Problem(
                    422,
                    "APPROVAL_REQUIRED",
                    "An item has no matching reviewer approval.",
                )
            review_ids.append(row["id"])
    if len(review_ids) != len(items):
        raise Problem(
            422, "APPROVAL_REQUIRED", "Each submitted item must have its own approval."
        )
    selected_candidates = set()
    conflicts = set()
    for rid, item in zip(review_ids, items, strict=True):
        decision = read_one(db, "requirement_decisions", "id", p, rid)["document"]
        if (
            decision["action"] != "approve"
            or decision["base_review_context_id"] != context_id
            or latest_review(db, p, decision["requirement_candidate_id"])["review_id"]
            != rid
            or decision["requirement"] != item
        ):
            raise Problem(
                409,
                "APPROVAL_REQUIRED",
                "Review the current candidate and submit the approved content.",
            )
        cid = decision["requirement_candidate_id"]
        candidate = read_one(db, "requirement_candidates", "id", p, cid)["document"]
        selected_candidates.add(cid)
        conflicts.update(candidate.get("conflict_candidate_ids", []))
    if selected_candidates & conflicts:
        raise Problem(
            409,
            "REQUIREMENT_CONFLICT",
            "Select one resolution for competing proposals.",
        )
    return review_ids


def reconcile(old, added):
    replaced = [
        r["supersedes_requirement_id"] for r in added if r["supersedes_requirement_id"]
    ]
    if len(set(replaced)) != len(replaced) or set(replaced) - {
        r["requirement_id"] for r in old
    }:
        raise Problem(
            409,
            "REQUIREMENT_CONFLICT",
            "Choose a single replacement for each active requirement.",
        )
    combined = [r for r in old if r["requirement_id"] not in replaced]
    for req in added:
        for prev in combined:
            if req["requirement_id"] == prev["requirement_id"]:
                raise Problem(
                    409, "REQUIREMENT_CONFLICT", "This requirement is already included."
                )
            if (
                req.get("target")
                and req.get("topic")
                and signature(req) == signature(prev)
            ):
                a, b = measurements(req), measurements(prev)
                if a and a == b and req["strength"] == prev["strength"]:
                    raise Problem(
                        409,
                        "DUPLICATE_REQUIREMENT",
                        "The same reviewed condition is already represented.",
                    )
                if any(a[k] != b[k] for k in a.keys() & b.keys()):
                    raise Problem(
                        409,
                        "REQUIREMENT_CONFLICT",
                        "Resolve competing values or explicitly replace the prior requirement.",
                    )
        combined.append(req)
    return combined


def publish(db, p, actor, etag, body):
    checked("CreateRequirementSet", body)
    if not body["reason"].strip():
        raise Problem(
            422, "REVIEW_NOTE_REQUIRED", "Give a reason for publishing this version."
        )
    ctx, branch = basis(db, p, body["base_review_context_id"])
    if not etag or etag != f'"{branch["branch_version"]}"':
        raise Problem(
            412 if etag else 428,
            "ETAG_MISMATCH" if etag else "ETAG_REQUIRED",
            "Reload the branch before publishing.",
        )
    review_ids = approved_items(db, p, ctx["review_context_id"], body)
    old = read_one(db, "requirement_sets", "id", p, ctx["requirement_set_version_id"])[
        "document"
    ]
    items = reconcile(old["requirements"], body["items"])
    version = checked(
        "RequirementSet",
        {
            "requirement_set_version_id": str(uuid4()),
            "previous_set_version_id": old["requirement_set_version_id"],
            "project_id": p,
            "requirements": items,
            "review_ids": review_ids,
            "reviewer_id": actor,
            "reason": body["reason"],
        },
    )
    db.execute(
        "INSERT INTO requirement_sets VALUES (%s,%s,%s)",
        (p, version["requirement_set_version_id"], Jsonb(version)),
    )
    manifest = read_one(
        db, "source_manifests", "id", p, ctx["source_manifest_version_id"]
    )["document"]
    evidence = set(catalogs.evidence_ids(items))
    sources = {
        r["source_version_id"]
        for r in db.execute(
            "SELECT source_version_id FROM evidence WHERE project_id=%s AND id=ANY(%s)",
            (p, list(evidence)),
        )
    }
    missing = sources - set(manifest["source_version_ids"])
    if missing:
        manifest = source_spatial.manifest(
            db,
            p,
            {
                **manifest,
                "source_manifest_version_id": str(uuid4()),
                "source_version_ids": [
                    *manifest["source_version_ids"],
                    *sorted(missing),
                ],
            },
        )
    inputs = {
        k: v
        for k, v in ctx.items()
        if k.endswith("_version_id") or k == "scene_revision_id"
    }
    inputs.update(
        base_review_context_id=ctx["review_context_id"],
        requirement_set_version_id=version["requirement_set_version_id"],
        source_manifest_version_id=manifest["source_manifest_version_id"],
    )
    catalogs.activate(db, p, branch["branch_id"], etag, inputs)
    return version


@router.put("/requirement-candidates/{requirement_candidate_id}/review")
def review_candidate(
    project_id: str,
    requirement_candidate_id: str,
    doc: Document,
    actor: Actor,
    key: Key,
):
    cid = requirement_candidate_id
    return mutate(
        project_id,
        actor,
        key,
        "review_requirement",
        {"candidate": cid, "body": doc.root},
        lambda db: review(db, project_id, actor, cid, doc.root),
        roles=REVIEWERS,
    )


@router.post("/requirement-sets", status_code=201)
def create_set(
    project_id: str,
    doc: Document,
    actor: Actor,
    key: Key,
    if_match: str | None = Header(default=None),
):
    return mutate(
        project_id,
        actor,
        key,
        "publish_requirement_set",
        {"body": doc.root, "etag": if_match},
        lambda db: publish(db, project_id, actor, if_match, doc.root),
        roles=REVIEWERS,
    )


@router.get("/requirement-sets")
def list_sets(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    with connect() as db:
        authorize(db, project_id, actor)
        rows = db.execute(
            "SELECT document FROM requirement_sets WHERE project_id=%s AND id>%s ORDER BY id LIMIT %s",
            (project_id, cursor or "", limit + 1),
        )
        return page([r["document"] for r in rows], limit, "requirement_set_version_id")


@router.get("/requirement-sets/{requirement_set_version_id}")
def get_set(project_id: str, requirement_set_version_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return read_one(
            db, "requirement_sets", "id", project_id, requirement_set_version_id
        )["document"]


@router.get("/requirement-decisions/{review_id}")
def get_decision(project_id: str, review_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return read_one(db, "requirement_decisions", "id", project_id, review_id)[
            "document"
        ]
