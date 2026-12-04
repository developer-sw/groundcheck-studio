"""Project-scoped proposal jobs and immutable human revisions."""

from fastapi import APIRouter

from . import proposal_jobs
from .access import Actor, Document, Key, authorize, mutate
from .store import checked, connect, read_one

router = APIRouter(prefix="/api/v1/projects/{project_id}")


@router.post("/proposals", status_code=202)
def propose(project_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "create_proposal",
        doc.root,
        lambda db: proposal_jobs.enqueue(db, project_id, actor, doc.root),
        roles=proposal_jobs.ROLES,
    )


@router.get("/proposals/{proposal_id}")
def proposal(project_id: str, proposal_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        row = read_one(db, "scene_proposals", "id", project_id, proposal_id)
        return checked("Proposal", row["document"])


@router.post("/proposals/{proposal_id}/revisions", status_code=201)
def revise(project_id: str, proposal_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "revise_proposal",
        {"id": proposal_id, "body": doc.root},
        lambda db: proposal_jobs.revise(db, project_id, actor, proposal_id, doc.root),
        roles=proposal_jobs.ROLES,
    )
