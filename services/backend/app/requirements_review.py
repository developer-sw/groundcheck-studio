"""Human decisions and immutable requirement sets on the main project branch."""

from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Header
from psycopg.types.json import Jsonb

from . import catalogs, requirement_conflicts, source_spatial
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .requirement_grounding import check_approval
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
    for value in req["values"]:
        if value["state"] == "unknown":
            continue
        key = value["key"].removeprefix("min_").removeprefix("max_").removesuffix("_m")
        expected = {
            "width": {"m", "mm"},
            "height": {"m", "mm"},
            "pipe_depth": {"m", "mm"},
            "retained_tree_count": {"count"},
        }.get(key)
        if (expected or "operator" in value) and (
            type(value["value"]) not in (int, float)
            or value["unit"] is None
            or expected
            and value["unit"] not in expected
        ):
            raise Problem(
                422,
                "INVALID_REQUIREMENT",
                "Use a numeric value and matching measurement unit.",
            )
    scope = set(req["scope_entity_ids"])
    if scope:
        found = {
            row["entity_id"]
            for row in db.execute(
                "SELECT entity_id FROM scene_entities WHERE project_id=%s AND scene_revision_id=%s AND entity_id=ANY(%s)",
                (p, ctx["scene_revision_id"], list(scope)),
            )
        }
        if found != scope:
            raise Problem(
                422,
                "CROSS_PROJECT_REFERENCE",
                "Scope must refer to objects in the reviewed scene.",
            )
    action, note = body["action"], body["note"].strip()
    if action == "approve":
        if version["request"]["mode"] == "live" and not candidate.get("grounding"):
            raise Problem(409, "REEXTRACTION_REQUIRED", "기존 후보는 최신 원문 검증 후 승인하세요.")
        check_approval(candidate, req)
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
    source_candidates = {}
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
        source = read_one(db, "requirement_candidates", "id", p, cid)
        if not source["document"].get("grounding"):
            run = read_one(db, "extraction_runs", "id", p, source["run_id"])
            if run["request"]["mode"] == "live":
                raise Problem(
                    409,
                    "REEXTRACTION_REQUIRED",
                    "기존 후보는 최신 원문 검증 후 승인하세요.",
                )
        check_approval(source["document"], item)
        source_candidates[item["requirement_id"]] = cid
    return review_ids, source_candidates


def issue(subject, other, comparison, candidate_id=None):
    return {
        "subject_requirement_id": subject["requirement_id"],
        "requirement_id": other["requirement_id"],
        "requirement_candidate_id": candidate_id,
        "against": "candidate" if candidate_id else "active_requirement",
        "kind": comparison.kind,
        "reason": comparison.reason,
    }


def against(subject, others):
    issues = []
    for req, cid in others:
        if comparison := requirement_conflicts.compare(subject, req):
            issues.append(issue(subject, req, comparison, cid))
    return issues


def surviving(old, added):
    replaced = [
        r["supersedes_requirement_id"] for r in added if r["supersedes_requirement_id"]
    ]
    if len(set(replaced)) != len(replaced) or set(replaced) - {
        r["requirement_id"] for r in old
    }:
        raise Problem(
            409,
            "REQUIREMENT_CONFLICT",
            "Choose one replacement for each active requirement.",
        )
    return [r for r in old if r["requirement_id"] not in replaced]


def prepare_set(db, p, ctx, body):
    review_ids, candidate_ids = approved_items(db, p, ctx["review_context_id"], body)
    old = read_one(db, "requirement_sets", "id", p, ctx["requirement_set_version_id"])[
        "document"
    ]
    remaining = surviving(old["requirements"], body["items"])
    others = [(r, None) for r in remaining if r["status"] == "accepted"]
    issues = []
    for req in body["items"]:
        cid = candidate_ids[req["requirement_id"]]
        if comparison := requirement_conflicts.internal(req):
            issues.append(issue(req, req, comparison, cid))
        issues.extend(against(req, others))
        others.append((req, cid))
    return old, review_ids, [*remaining, *body["items"]], issues


def check_candidate(db, p, cid, body):
    checked("CheckRequirementCandidate", body)
    ctx, _ = basis(db, p, body["base_review_context_id"])
    entry = read_one(db, "requirement_candidates", "id", p, cid)
    subject = body["requirement"]
    if subject["requirement_id"] != entry["document"]["requirement"]["requirement_id"]:
        raise Problem(
            422, "INVALID_REQUIREMENT", "The requirement must belong to this candidate."
        )
    old = read_one(db, "requirement_sets", "id", p, ctx["requirement_set_version_id"])[
        "document"
    ]
    others = [
        (r, None)
        for r in surviving(old["requirements"], [subject])
        if r["status"] == "accepted"
    ]
    peers = db.execute(
        """SELECT c.id,c.document,d.document AS decision FROM requirement_candidates c
           LEFT JOIN LATERAL (
                SELECT document FROM requirement_decisions WHERE project_id=c.project_id AND candidate_id=c.id
                ORDER BY sequence DESC LIMIT 1
           ) d ON true WHERE c.project_id=%s AND c.run_id=%s AND c.id<>%s ORDER BY c.id""",
        (p, entry["run_id"], cid),
    )
    for row in peers:
        decision = row["decision"]
        if not decision and row["document"].get("grounding", {}).get("state") in {"held","reference"}:
            continue
        if not decision or decision["action"] == "approve":
            others.append(((decision or row["document"])["requirement"], row["id"]))
    issues = against(subject, others)
    if comparison := requirement_conflicts.internal(subject):
        issues.append(issue(subject, subject, comparison, cid))
    return checked("RequirementConflictCheck", {"issues": issues})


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
    old, review_ids, items, issues = prepare_set(db, p, ctx, body)
    if issues:
        conflict = next((i for i in issues if i["kind"] != "duplicate"), issues[0])
        code = (
            "DUPLICATE_REQUIREMENT"
            if conflict["kind"] == "duplicate"
            else "REQUIREMENT_CONFLICT"
        )
        raise Problem(409, code, conflict["reason"])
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


@router.post("/requirement-candidates/{requirement_candidate_id}/conflicts")
def compare_candidate(
    project_id: str,
    requirement_candidate_id: str,
    doc: Document,
    actor: Actor,
    key: Key,
):
    with connect() as db:
        authorize(db, project_id, actor)
        return check_candidate(db, project_id, requirement_candidate_id, doc.root)


@router.post("/requirement-sets/preview")
def preview_set(project_id: str, doc: Document, actor: Actor, key: Key):
    with connect() as db:
        authorize(db, project_id, actor)
        body = checked("CreateRequirementSet", doc.root)
        ctx, _ = basis(db, project_id, body["base_review_context_id"])
        _, _, _, issues = prepare_set(db, project_id, ctx, body)
        return checked("RequirementConflictCheck", {"issues": issues})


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
