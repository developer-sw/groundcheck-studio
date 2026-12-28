from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, FastAPI, Header, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import OperationalError

from . import commands, generation_inputs, study_branches, undo
from .ai_usage_api import router as ai_usage_router
from .activity import router as activity_router
from .cad_api import router as cad_router
from .generation_api import router as generation_router
from .impact_runs_api import router as impact_runs_router
from .inspections import router as inspections_router
from .field_api import router as field_router
from .asbuilt_api import router as asbuilt_router
from .access import Actor, Document, Key, authorize, mutate
from .landscape_pack_api import router as landscape_pack_router
from .foundation_api import router as foundation_router
from .physical_api import router as physical_router
from .projects_api import router as projects_router
from .proposals_api import router as proposals_router
from .requirements_extraction_api import router as extractions_router
from .requirements_review import router as requirements_review_router
from .sources_api import router as sources_router
from .spatial_api import router as spatial_router
from .store import Problem, branch_document, checked, connect, read_one, scene

app = FastAPI(title="GroundCheck Studio", version="0.1")
api = APIRouter(prefix="/api/v1")


def error_response(problem):
    return JSONResponse(
        status_code=problem.status,
        content=checked(
            "Error",
            {
                "code": problem.code,
                "message": problem.message,
                "request_id": str(uuid4()),
                "retryable": problem.status == 503,
                "details": [],
            },
        ),
    )


@app.exception_handler(Problem)
async def domain_error(request, exc):
    return error_response(exc)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return error_response(Problem(422, "INVALID_INPUT", "Invalid request body or header."))


@app.exception_handler(OperationalError)
async def unavailable(request, exc):
    return error_response(
        Problem(503, "STORAGE_UNAVAILABLE", "The project database is unavailable.")
    )


@api.get("/health")
def health():
    with connect() as db:
        db.execute("SELECT 1 FROM migration_log LIMIT 1")
    return checked("Health", {"status": "ok", "version": "0.1"})


@api.get("/projects/{project_id}")
def get_project(project_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        project = db.execute(
            "SELECT document FROM projects WHERE project_id=%s", (project_id,)
        ).fetchone()
        return checked("Project", project["document"])


@api.get("/projects/{project_id}/branches/{branch_id}")
def get_branch(project_id: str, branch_id: str, response: Response, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        # A member uses the original main pointer and ETag to recover after
        # import policy changes. The source, preview and solver routes enforce
        # their own permissions before reading geometry or producing a result.
        if branch_id == "branch_main":
            branch = read_one(db, "branches", "branch_id", project_id, branch_id)
        else:
            branch = study_branches.visible_branch(db, project_id, branch_id)
        if branch.get("is_evaluated") is False:
            branch.pop("is_evaluated")
        response.headers["ETag"] = '"{}"'.format(branch["branch_version"])
        response.headers["Cache-Control"] = "no-store"
        return branch_document(branch)


@api.get("/projects/{project_id}/contexts/{review_context_id}")
def get_context(project_id: str, review_context_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        generation_inputs.authorize_resource(db, project_id, "context", review_context_id)
        return checked(
            "ReviewContext",
            read_one(db, "contexts", "review_context_id", project_id, review_context_id),
        )


@api.get("/projects/{project_id}/scenes/{scene_revision_id}")
def get_scene(project_id: str, scene_revision_id: str, response: Response, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        generation_inputs.authorize_resource(db, project_id, "scene", scene_revision_id)
        lineage = db.execute(
            """SELECT p.candidate_context_id, c.base_review_context_id
                 FROM previews p JOIN change_sets c USING (project_id, change_set_id)
                WHERE p.project_id=%s AND p.candidate_scene_id=%s""",
            (project_id, scene_revision_id),
        ).fetchone()
        if lineage:
            response.headers["X-Scene-Review-Context"] = lineage["candidate_context_id"]
            response.headers["X-Parent-Review-Context"] = lineage["base_review_context_id"]
        return scene(db, project_id, scene_revision_id)


@api.post("/projects/{project_id}/change-sets", status_code=201)
def create_change(project_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "create_change_set",
        doc.root,
        lambda db: commands.create(db, project_id, doc.root),
    )


@api.get("/projects/{project_id}/change-sets/{change_set_id}")
def get_change(project_id: str, change_set_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        generation_inputs.authorize_resource(db, project_id, "change", change_set_id)
        return checked(
            "ChangeSet",
            read_one(db, "change_sets", "change_set_id", project_id, change_set_id)["document"],
        )


@api.post("/projects/{project_id}/change-sets/{change_set_id}/preview")
def preview_change(project_id: str, change_set_id: str, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "preview_change_set",
        {"change_set_id": change_set_id},
        lambda db: commands.preview(db, project_id, change_set_id, actor),
        authorize_replay=lambda db, saved: generation_inputs.authorize_resource(db, project_id, "change", change_set_id),
    )


@api.post("/projects/{project_id}/branches/{branch_id}/change-sets/{change_set_id}/apply")
def apply_change(
    project_id: str,
    branch_id: str,
    change_set_id: str,
    doc: Document,
    actor: Actor,
    key: Key,
    if_match: Annotated[str | None, Header()] = None,
):
    return mutate(
        project_id,
        actor,
        key,
        "apply_change_set",
        {
            "branch_id": branch_id,
            "change_set_id": change_set_id,
            "body": doc.root,
            "if_match": if_match,
        },
        lambda db: commands.apply(
            db, project_id, actor, branch_id, change_set_id, if_match, doc.root
        ),
        authorize_replay=lambda db, saved: generation_inputs.authorize_resource(db, project_id, "change", change_set_id),
    )


@api.get("/projects/{project_id}/branches/{branch_id}/receipts/latest")
def latest_receipt(project_id: str, branch_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return checked("LatestReceipt", undo.latest(db, project_id, branch_id, actor))


@api.post("/projects/{project_id}/branches/{branch_id}/undo-proposals", status_code=201)
def propose_undo(project_id: str, branch_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id, actor, key, "propose_undo", {"branch_id": branch_id, "body": doc.root},
        lambda db: undo.propose(db, project_id, branch_id, actor, checked("UndoRequest", doc.root)),
    )


from .collaboration_api import router as collaboration_router
from .benchmark_api import router as benchmark_router

app.include_router(api)
app.include_router(collaboration_router)
app.include_router(benchmark_router)
app.include_router(ai_usage_router)
app.include_router(activity_router)
app.include_router(cad_router)
app.include_router(generation_router)
app.include_router(impact_runs_router)
app.include_router(field_router)
app.include_router(asbuilt_router)
app.include_router(foundation_router)
app.include_router(projects_router)
app.include_router(landscape_pack_router)
app.include_router(proposals_router)
app.include_router(physical_router)
app.include_router(sources_router)
app.include_router(spatial_router)
app.include_router(extractions_router)
app.include_router(requirements_review_router)
app.include_router(inspections_router)
