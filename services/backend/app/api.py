import os
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, Header, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from psycopg.types.json import Jsonb
from pydantic import JsonValue, RootModel

from . import commands
from .store import Problem, checked, connect, digest, read_one, scene

app = FastAPI(title="GroundCheck Studio", version="0.1")
api = APIRouter(prefix="/api/v1")


class Document(RootModel[dict[str, JsonValue]]):
    """JSON envelope. The canonical Draft 2020-12 schema validates each domain DTO."""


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


def identity(authorization: Annotated[str | None, Header()] = None):
    # Local fixture identities are accepted only in the explicitly enabled development runtime.
    if (
        os.getenv("APP_ENV") == "development"
        and os.getenv("DEV_AUTH_ENABLED") == "true"
        and authorization in ("Bearer local-editor", "Bearer local-viewer")
    ):
        return authorization.removeprefix("Bearer ")
    raise Problem(401, "UNAUTHENTICATED", "An authorized session is required.")


Actor = Annotated[str, Depends(identity)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=120)]


def authorize(db, project, actor, write=False):
    member = db.execute(
        "SELECT role FROM memberships WHERE project_id=%s AND user_id=%s FOR SHARE",
        (project, actor),
    ).fetchone()
    if not member or (write and member["role"] not in ("editor", "owner")):
        raise Problem(403, "FORBIDDEN", "Insufficient project permissions.")


def mutate(project, actor, key, operation, payload, action):
    with connect() as db:
        authorize(db, project, actor, write=True)
        # Serialize this project's short commands. Both the dedup lookup and the branch CAS
        # see the preceding transaction's commit under PostgreSQL READ COMMITTED.
        db.execute("SELECT project_id FROM projects WHERE project_id=%s FOR UPDATE", (project,))
        fingerprint = digest(payload)
        prior = db.execute(
            """SELECT request_sha256,response FROM command_receipts
                              WHERE project_id=%s AND actor=%s AND operation=%s AND key=%s""",
            (project, actor, operation, key),
        ).fetchone()
        if prior:
            if prior["request_sha256"] != fingerprint:
                raise Problem(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    "This key already identifies a different request.",
                )
            return prior["response"]
        result = action(db)
        db.execute(
            "INSERT INTO command_receipts VALUES (%s,%s,%s,%s,%s,%s)",
            (project, actor, operation, key, fingerprint, Jsonb(result)),
        )
    return result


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
        branch = read_one(db, "branches", "branch_id", project_id, branch_id)
        response.headers["ETag"] = '"{}"'.format(branch["branch_version"])
        response.headers["Cache-Control"] = "no-store"
        return checked("Branch", branch)


@api.get("/projects/{project_id}/contexts/{review_context_id}")
def get_context(project_id: str, review_context_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return checked(
            "ReviewContext",
            read_one(db, "contexts", "review_context_id", project_id, review_context_id),
        )


@api.get("/projects/{project_id}/scenes/{scene_revision_id}")
def get_scene(project_id: str, scene_revision_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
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
        lambda db: commands.preview(db, project_id, change_set_id),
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
    )


app.include_router(api)
