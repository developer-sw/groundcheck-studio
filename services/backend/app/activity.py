"""Replayable project events and a permission-filtered cross-workflow job list."""

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse

from . import (
    fixed_exports,
    generation_inputs,
    import_jobs,
    project_clones,
    review_snapshot,
)
from .access import Actor, Document, Key, authorize, mutate
from .auth import identity
from .projects_api import Limit
from .store import Problem, checked, connect, read_one

router = APIRouter(prefix="/api/v1/projects/{project_id}")


def sequence(value):
    if value is None:
        return 0
    if (
        not value.isascii()
        or not value.isdigit()
        or len(value) > 19
        or int(value) > 2**63 - 1
    ):
        raise Problem(422, "INVALID_CURSOR", "올바른 이벤트 순번을 사용하세요.")
    return int(value)


def readable(db, p, actor, j):
    cid = j["review_context_id"]
    if cid:
        review_snapshot.context_access(db, p, cid)
    kind, jid = j["kind"], j["job_id"]
    if kind == "fixed_export":
        fixed_exports.run_access(db, p, actor, jid)
    elif kind == "alternative_generation":
        generation_inputs.authorize_read(db, p, jid)
    elif kind == "source_import":
        review_snapshot.source_access(
            db, p, [read_one(db, "import_inputs", "job_id", p, jid)["source_id"]]
        )
    elif kind == "requirement_extraction":
        review_snapshot.source_access(
            db,
            p,
            read_one(db, "extraction_runs", "id", p, jid)["request"][
                "source_version_ids"
            ],
        )
    elif kind == "scene_proposal":
        review_snapshot.source_access(
            db, p, read_one(db, "proposal_runs", "id", p, jid)["source_ids"]
        )
    elif kind == "as_built_review":
        from .asbuilt_registry import source_policy

        source_policy(
            db, p, read_one(db, "as_built_runs", "id", p, jid)["pins"]["mapping_id"]
        )
    elif kind == "change_impact":
        from .impact_pins import authorize_business_manifest

        rec = read_one(db, "change_impact_runs", "id", p, jid)
        basis = read_one(
            db, "impact_basis_versions", "impact_basis_version_id", p, rec["basis_id"]
        )
        authorize_business_manifest(db, p, basis["manifest_id"])


def visible(action, *args):
    try:
        action(*args)
    except Problem as exc:
        if exc.status == 403:
            return False
        raise
    return True


def list_jobs(db, p, actor, cursor, limit):
    before = sequence(cursor)
    rows = db.execute(
        """SELECT j.*,a.seq FROM jobs j JOIN (
        SELECT resource_id,min(sequence) seq FROM activity_events
        WHERE project_id=%s AND event_type LIKE 'job.%%' GROUP BY resource_id
        ) a ON a.resource_id=j.job_id WHERE j.project_id=%s AND (%s=0 OR a.seq<%s)
        ORDER BY a.seq DESC""",
        (p, p, before, before),
    )
    items = []
    for j in rows:
        if visible(readable, db, p, actor, j):
            if len(items) == limit:
                return {"items": items, "next_cursor": str(last)}
            items.append(import_jobs.job_view(db, p, j["job_id"]))
            last = j["seq"]
    return {"items": items, "next_cursor": None}


def events(db, p, actor, after, limit):
    authorize(db, p, actor)
    rows = db.execute(
        "SELECT * FROM activity_events WHERE project_id=%s AND sequence>%s ORDER BY sequence",
        (p, after),
    )
    items = []
    last = after
    for r in rows:
        if r["event_type"].startswith("job."):
            job = read_one(db, "jobs", "job_id", p, r["resource_id"])
            allowed = visible(readable, db, p, actor, job)
        else:
            allowed = visible(review_snapshot.context_access, db, p, r["context_id"])
        if allowed and len(items) == limit:
            return items, last, True
        last = r["sequence"]
        if allowed:
            items.append(
                checked(
                    "Event",
                    dict(
                        project_id=p,
                        sequence=last,
                        type=r["event_type"],
                        resource_id=r["resource_id"],
                        review_context_id=r["context_id"],
                        created_at=r["created_at"].isoformat(),
                    ),
                )
            )
    return items, last, False


@router.get("/events")
def get_events(
    project_id: str, actor: Actor, limit: Limit = 50, cursor: str | None = None
):
    with connect() as db:
        items, last, more = events(db, project_id, actor, sequence(cursor), limit)
        return {"items": items, "next_cursor": str(last) if more else None}


@router.get("/events/stream")
def stream(
    project_id: str,
    actor: Actor,
    request: Request,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
):
    with connect() as db:
        authorize(db, project_id, actor)
        head = db.execute(
            "SELECT last_sequence FROM activity_heads WHERE project_id=%s",
            (project_id,),
        ).fetchone()
        latest = head["last_sequence"] if head else 0
        after = sequence(last_event_id) if last_event_id is not None else latest
        if after > latest:
            raise Problem(
                409, "EVENT_CURSOR_AHEAD", "프로젝트 기록을 처음부터 다시 조회하세요."
            )

    def batch(pos):
        identity(request.headers.get("authorization"))
        with connect() as db:
            return events(db, project_id, actor, pos, 50)

    async def output():
        pos = after
        yield f"id: {pos}\nevent: ready\ndata: {{}}\n\n"
        idle = 0
        while not await request.is_disconnected():
            try:
                items, pos, more = await asyncio.to_thread(batch, pos)
            except Problem:
                return
            for item in items:
                yield f"id: {item['sequence']}\nevent: {item['type']}\ndata: {json.dumps(item)}\n\n"
            if more:
                continue
            idle = 0 if items else idle + 1
            if idle >= 10:
                yield ": heartbeat\n\n"
                idle = 0
            await asyncio.sleep(1.5)

    return StreamingResponse(
        output(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/clones", status_code=202)
def clone(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "clone_project",
        doc.root,
        lambda db: project_clones.enqueue(db, project_id, actor, doc.root),
        manage=True,
    )
