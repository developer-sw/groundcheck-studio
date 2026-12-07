"""Pin proposal inputs and run an interpreter without holding a database transaction over HTTP."""

import re
from uuid import uuid4

from psycopg.types.json import Jsonb

from . import ai_accounting, commands, editing
from .access import authorize
from .requirements_extractions import LeaseLost, keep_lease, permitted_sources, renew
from .store import (
    Problem,
    checked,
    connect,
    digest,
    finite,
    insert_row,
    read_one,
    scene,
)

KIND = "scene_proposal"
ROLES = ("owner", "editor")


def active_branch(db, project, branch_id, context_id):
    branch = read_one(db, "branches", "branch_id", project, branch_id)
    if branch["active_review_context_id"] != context_id:
        raise Problem(
            409,
            "CONTEXT_CONFLICT",
            "Reload the current branch before proposing changes.",
        )
    return branch


def require_access(db, project, actor, source_ids, mode):
    sources = permitted_sources(db, project, actor, source_ids, mode)
    authorize(db, project, actor, write=True)
    return sources


def evidence_ids(record, field):
    return set(record["evidence_ids"]).union(
        *(row["evidence_ids"] for row in record[field])
    )


def capture(db, project, body, branch):
    context = read_one(
        db, "contexts", "review_context_id", project, body["review_context_id"]
    )
    all_entities = scene(db, project, branch["head_revision_id"])["entities"]
    selected = set(body["scope_entity_ids"])
    ids = {e["entity_id"] for e in all_entities}
    if selected - ids:
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "Select objects from the current scene."
        )
    entities = [e for e in all_entities if not selected or e["entity_id"] in selected]
    requirement_set = read_one(
        db, "requirement_sets", "id", project, context["requirement_set_version_id"]
    )["document"]
    requirements = [
        r
        for r in requirement_set["requirements"]
        if r["status"] == "accepted"
        and (
            not selected
            or not r["scope_entity_ids"]
            or selected.intersection(r["scope_entity_ids"])
        )
    ]
    # Include the provenance of every source-derived object, property, asset and
    # approved requirement disclosed to the interpreter, including catalog placement.
    refs = set(body["evidence_ids"])
    for entity in entities:
        refs.update(evidence_ids(entity, "properties"))
        asset = entity["canonical_geometry_asset"]
        if asset:
            refs.add(
                read_one(db, "geometry_assets", "id", project, asset["asset_id"])[
                    "evidence_id"
                ]
            )
    for requirement in requirements:
        refs.update(evidence_ids(requirement, "values"))
    item_ids = {e["catalog_item_id"] for e in entities if e["catalog_item_id"]}
    if item_ids:
        catalog = read_one(
            db, "catalogs", "id", project, context["catalog_version_id"]
        )["document"]
        for item in catalog["items"]:
            if item["catalog_item_id"] in item_ids:
                refs.update(evidence_ids(item, "properties"))
    manifest = read_one(
        db, "source_manifests", "id", project, context["source_manifest_version_id"]
    )["document"]
    anchors = [
        row["document"]
        for row in db.execute(
            """SELECT document FROM evidence WHERE project_id=%s AND id=ANY(%s)
           AND source_version_id=ANY(%s) ORDER BY id""",
            (project, sorted(refs), manifest["source_version_ids"]),
        )
    ]
    if refs != {anchor["evidence_id"] for anchor in anchors}:
        raise Problem(
            422,
            "CROSS_PROJECT_REFERENCE",
            "Evidence must belong to the pinned sources.",
        )
    snapshot = {
        "review_context_id": body["review_context_id"],
        "request_text": body["request_text"],
        "scope_entity_ids": body["scope_entity_ids"],
        "entities": entities,
        "entity_index": [
            {k: e[k] for k in ("entity_id", "kind", "label")} for e in all_entities
        ],
        "requirements": requirements,
        "evidence": anchors,
    }
    return snapshot, sorted({a["source_version_id"] for a in anchors})


def enqueue(db, project, actor, body):
    from . import proposal_intent as intent

    checked("CreateProposal", body)
    if not body["request_text"].strip():
        raise Problem(422, "INVALID_INPUT", "Enter a request for this project.")
    mode = body.get("mode", "local_rules")
    request = {**body, "mode": mode}
    branch = active_branch(db, project, "branch_main", body["review_context_id"])
    snapshot, source_ids = capture(db, project, request, branch)
    sources = require_access(db, project, actor, source_ids, mode)
    engine, model = ai_accounting.configured_provider() if mode == "live" else ("openai", None)
    fingerprint = checked(
        "RunFingerprint",
        {
            "engine": ai_accounting.ENGINE[engine] if mode == "live" else "scene_rules",
            "engine_version": intent.ENGINE_VERSION,
            "schema_version": intent.SCHEMA_VERSION,
            "model_id": model,
            "prompt_version": intent.PROMPT_VERSION if mode == "live" else None,
            "input_sha256": digest(
                {
                    "request": request,
                    "snapshot": snapshot,
                    "sources": [[s["source_version_id"], s["sha256"]] for s in sources],
                }
            ),
            "execution_mode": mode,
        },
    )
    jid = str(uuid4())
    insert_row(
        db,
        "jobs",
        {
            "project_id": project,
            "job_id": jid,
            "kind": KIND,
            "status": "queued",
            "review_context_id": body["review_context_id"],
        },
    )
    insert_row(
        db,
        "proposal_runs",
        {
            "project_id": project,
            "id": jid,
            "actor": actor,
            "branch_id": branch["branch_id"],
            "request": Jsonb(request),
            "snapshot": Jsonb(snapshot),
            "source_ids": source_ids,
            "fingerprint": Jsonb(fingerprint),
        },
    )
    return job_view(db, project, jid)


def job_view(db, project, jid):
    job = read_one(db, "jobs", "job_id", project, jid)
    run = read_one(db, "proposal_runs", "id", project, jid)
    fingerprint = run["fingerprint"]
    done = job["status"] == "succeeded"
    if done:
        result = read_one(db, "scene_proposals", "id", project, jid)["document"]
        fingerprint = result["fingerprint"]
    return checked(
        "Job",
        {
            "project_id": project,
            "job_id": jid,
            "type": KIND,
            "status": job["status"],
            "review_context_id": job["review_context_id"],
            "attempt": max(1, job["attempt"]),
            "progress_stage": run["request"]["mode"]
            if job["status"] == "running"
            else job["status"],
            "result_type": "proposal" if done else None,
            "result_id": jid if done else None,
            "error_code": job["error_code"],
            "input_sha256": fingerprint["input_sha256"],
            "model_id": fingerprint["model_id"],
        },
    )


def recheck(db, project, run, actor):
    require_access(db, project, actor, run["source_ids"], run["request"]["mode"])
    return active_branch(
        db, project, run["branch_id"], run["request"]["review_context_id"]
    )


def require_latest(db, project, pid):
    if db.execute(
        "SELECT 1 FROM scene_proposals WHERE project_id=%s AND parent_id=%s",
        (project, pid),
    ).fetchone():
        raise Problem(
            409,
            "PROPOSAL_SUPERSEDED",
            "Review the revised proposal and its new preview.",
        )


def check_change(db, project, actor, change):
    if change["origin"] != "ai_proposal":
        return
    stored = read_one(
        db, "scene_proposals", "change_set_id", project, change["change_set_id"]
    )
    require_latest(db, project, stored["id"])
    run = read_one(db, "proposal_runs", "id", project, stored["run_id"])
    recheck(db, project, run, actor)


def revise(db, project, actor, pid, body):
    from . import proposal_intent as intent

    checked("ReviseProposal", body)
    record = read_one(db, "scene_proposals", "id", project, pid)
    previous = record["document"]
    require_latest(db, project, pid)
    if previous["review_context_id"] != body["base_review_context_id"]:
        raise Problem(
            409,
            "CONTEXT_CONFLICT",
            "A revision must use the original proposal context.",
        )
    if previous["outcome"] != "change":
        raise Problem(
            422, "INVALID_PROPOSAL_REVISION", "Only a proposed edit can be revised."
        )
    run = read_one(db, "proposal_runs", "id", project, record["run_id"])
    recheck(db, project, run, actor)
    allowed = {(e["entity_id"], e["property_key"]) for e in previous["edits"]}
    selected = {(e["entity_id"], e["property_key"]): e["value"] for e in body["edits"]}
    if (
        len(selected) != len(body["edits"])
        or selected.keys() - allowed
        or not all(finite(value) for value in selected.values())
    ):
        raise Problem(
            422,
            "INVALID_PROPOSAL_REVISION",
            "Only edit or omit original proposal items.",
        )
    revised = intent.validate_revision(run["snapshot"], body["edits"])
    # An invalid correction must not consume the previous proposal or silently
    # drop an edit that the reviewer intended to approve.
    actual = {(e["entity_id"], e["property_key"]): e["after"] for e in revised["edits"]}
    if revised["outcome"] != "change" or actual != selected:
        reasons = [i["reason"] for i in revised["issues"]] + revised["questions"]
        raise Problem(
            422, "INVALID_PROPOSAL_REVISION", " ".join(reasons) or revised["summary"]
        )
    fingerprint = checked(
        "RunFingerprint",
        {
            **run["fingerprint"],
            "engine": "human_revision",
            "execution_mode": "manual",
            "model_id": None,
            "prompt_version": None,
            "input_sha256": digest({"parent": previous, "revision": body}),
        },
    )
    return persist(db, project, run, actor, revised, fingerprint, pid)


def persist(db, project, run, actor, draft, fingerprint, parent_id=None):
    branch = recheck(db, project, run, actor)
    snapshot = run["snapshot"]
    entities = {e["entity_id"]: e for e in snapshot["entities"]}
    refs = {a["evidence_id"] for a in snapshot["evidence"]}
    reqs = {r["requirement_id"] for r in snapshot["requirements"]}
    scope = set(draft["scope_entity_ids"])
    status = {
        "change": "ready",
        "blocked": "rejected",
        "clarification": "needs_clarification",
        "explanation": "proposed",
    }[draft["outcome"]]
    pid = str(uuid4()) if parent_id else run["id"]
    proposal = checked(
        "Proposal",
        {
            **{
                k: draft[k]
                for k in (
                    "outcome",
                    "summary",
                    "evidence_ids",
                    "requirement_ids",
                    "scope_entity_ids",
                    "edits",
                    "issues",
                )
            },
            "proposal_id": pid,
            "review_context_id": snapshot["review_context_id"],
            "request_text": snapshot["request_text"],
            "status": status,
            "parent_proposal_id": parent_id,
            "clarification_questions": draft["questions"],
            "candidate_change_set_ids": [],
            "requirement_candidate_ids": [],
            "fingerprint": fingerprint,
        },
    )
    if (
        scope - entities.keys()
        or set(proposal["evidence_ids"]) - refs
        or set(proposal["requirement_ids"]) - reqs
        or any(
            (i["entity_id"] is not None and i["entity_id"] not in entities)
            or set(i["requirement_ids"]) - reqs
            for i in proposal["issues"]
        )
        or bool(proposal["edits"]) != (proposal["outcome"] == "change")
    ):
        raise Problem(
            422, "INVALID_PROPOSAL", "The proposal exceeds its approved input context."
        )
    operations = []
    seen = set()
    for edit in proposal["edits"]:
        eid, key = edit["entity_id"], edit["property_key"]
        if (
            (eid, key) in seen
            or eid not in scope
            or set(edit["evidence_ids"]) - set(proposal["evidence_ids"])
            or set(edit["requirement_ids"]) - set(proposal["requirement_ids"])
        ):
            raise Problem(
                422,
                "INVALID_PROPOSAL",
                "The proposed edit contains an invalid reference.",
            )
        seen.add((eid, key))
        old = next((p for p in entities[eid]["properties"] if p["key"] == key), None)
        if (old["value"] if old else None) != edit["before"]:
            raise Problem(
                422,
                "INVALID_PROPOSAL",
                "The proposed original value differs from the snapshot.",
            )
        operations.append(
            {
                "type": "set_property",
                "entity_id": eid,
                "requirement_ids": edit["requirement_ids"],
                "property": {
                    "key": key,
                    "value": edit["after"],
                    "unit": edit["unit"],
                    "state": "known",
                    "evidence_ids": edit["evidence_ids"],
                },
            }
        )
    change_id = None
    if operations:
        change_id = str(uuid4())
        change = checked(
            "ChangeSet",
            {
                "change_set_id": change_id,
                "project_id": project,
                "branch_id": branch["branch_id"],
                "origin": "ai_proposal",
                "base_scene_revision_id": branch["head_revision_id"],
                "base_review_context_id": snapshot["review_context_id"],
                "commands": operations,
                "reason": proposal["summary"],
                "evidence_ids": proposal["evidence_ids"],
            },
        )
        editing.edit(db, project, change)
        commands.store_change(db, project, change)
        proposal["candidate_change_set_ids"] = [change_id]
    insert_row(
        db,
        "scene_proposals",
        {
            "project_id": project,
            "id": pid,
            "run_id": run["id"],
            "parent_id": parent_id,
            "change_set_id": change_id,
            "actor": actor,
            "document": Jsonb(proposal),
        },
    )
    return proposal


def run_job(job):
    from . import proposal_intent as intent
    from .worker import finish

    project, jid = job["project_id"], job["job_id"]
    try:
        with keep_lease(job):
            with connect() as db:
                run = read_one(db, "proposal_runs", "id", project, jid)
                renew(job)
                recheck(db, project, run, run["actor"])
            # Provider latency cannot hold a lock on the branch, project or membership.
            with ai_accounting.job_dispatch(job, run["fingerprint"], lambda db: recheck(db, project, run, run["actor"])):
                draft, actual_model = intent.interpret(
                    run["snapshot"], run["request"]["mode"], run["fingerprint"]["model_id"]
                )
            with connect() as db:
                persist(
                    db,
                    project,
                    run,
                    run["actor"],
                    draft,
                    {**run["fingerprint"], "model_id": actual_model},
                )
                if not finish(db, job, "succeeded"):
                    raise LeaseLost()
    except LeaseLost:
        return
    except Exception as exc:  # noqa: BLE001 -- provider exceptions can contain private source text.
        code = exc.code if isinstance(exc, (Problem, intent.ProviderError)) else ""
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,64}", code):
            code = "PROPOSAL_FAILED"
        with connect() as db:
            finish(db, job, "failed", code)
