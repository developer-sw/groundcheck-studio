"""Project-scoped requirement extraction and evidence-linked candidate reads."""

from fastapi import APIRouter

from . import requirements_extractions as extractions
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .store import Problem, checked, connect, read_one

router = APIRouter(prefix="/api/v1/projects/{project_id}")


@router.post("/requirement-extractions", status_code=202)
def enqueue(project_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "extract_requirements",
        doc.root,
        lambda db: extractions.enqueue(db, project_id, actor, doc.root),
        roles=extractions.ROLES,
    )


@router.get("/requirement-extractions")
def history(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    with connect() as db:
        authorize(db, project_id, actor)
        after = (
            read_one(db, "extraction_runs", "id", project_id, cursor)["created_at"]
            if cursor
            else None
        )
        rows = db.execute(
            """SELECT id FROM extraction_runs WHERE project_id=%s
               AND (%s::timestamptz IS NULL OR (created_at,id)<(%s,%s))
               ORDER BY created_at DESC,id DESC LIMIT %s""",
            (project_id, after, after, cursor, limit + 1),
        ).fetchall()
        return {
            "items": [
                extractions.job_view(db, project_id, row["id"]) for row in rows[:limit]
            ],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
        }


@router.get("/requirement-extractions/{extraction_run_id}")
def result(project_id: str, extraction_run_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        run = read_one(db, "extraction_runs", "id", project_id, extraction_run_id)
        if run["result"] is None:
            raise Problem(
                409,
                "EXTRACTION_NOT_READY",
                "Check the run status for pending or failed extraction.",
            )
        return checked("RequirementExtractionResult", run["result"])


@router.get("/requirement-candidates/{requirement_candidate_id}")
def candidate(project_id: str, requirement_candidate_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        record = read_one(
            db, "requirement_candidates", "id", project_id, requirement_candidate_id
        )
        history = [
            row["document"]
            for row in db.execute(
                """SELECT document FROM requirement_decisions WHERE project_id=%s AND candidate_id=%s
               ORDER BY sequence DESC""",
                (project_id, requirement_candidate_id),
            )
        ]
        return checked(
            "RequirementCandidate",
            {**record["document"], "review": history[0], "review_history": history}
            if history
            else record["document"],
        )
