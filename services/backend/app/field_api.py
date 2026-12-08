"""Field records have their own optimistic revision clock, separate from the scene branch."""

from typing import Annotated

from fastapi import APIRouter, Header, Response

from . import field_changes, field_decisions
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .store import connect

router = APIRouter(prefix="/api/v1/projects/{project_id}/field-changes")
Match = Annotated[str | None, Header(alias="If-Match")]


def tagged(response, record):
    response.headers["ETag"] = f'"{record["version"]}"'
    return record


@router.get("")
def list_field_changes(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 50,
    cursor: Cursor = None,
):
    with connect() as db:
        authorize(db, project_id, actor)
        return field_changes.list_records(db, project_id, branch_id, cursor, limit)


@router.get("/{field_id}")
def get_field_change(project_id: str, field_id: str, actor: Actor, response: Response):
    with connect() as db:
        authorize(db, project_id, actor)
        return tagged(response, field_changes.detail(db, project_id, field_id))


@router.post("", status_code=201)
def create_field_change(
    project_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    response: Response,
    if_match: Match = None,
):
    result = mutate(
        project_id,
        actor,
        key,
        "create_field_change",
        {"etag": if_match, "body": doc.root},
        lambda db: field_changes.revise(db, project_id, actor, if_match, doc.root),
        roles=field_changes.EDITORS,
    )
    return tagged(response, result)


def command(project_id, field_id, actor, key, if_match, doc, response, operation, roles, fn):
    result = mutate(
        project_id,
        actor,
        key,
        operation,
        {"field_id": field_id, "etag": if_match, "body": doc.root},
        lambda db: fn(db, project_id, actor, field_id, if_match, doc.root),
        roles=roles,
    )
    return tagged(response, result)


@router.post("/{field_id}/revisions")
def revise_field_change(
    project_id: str,
    field_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    response: Response,
    if_match: Match = None,
):
    return command(
        project_id,
        field_id,
        actor,
        key,
        if_match,
        doc,
        response,
        "revise_field_change",
        field_changes.EDITORS,
        lambda db, p, a, f, e, b: field_changes.revise(db, p, a, e, b, f),
    )


@router.post("/{field_id}/decisions")
def decide_field_change(
    project_id: str,
    field_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    response: Response,
    if_match: Match = None,
):
    roles = (
        field_changes.EDITORS
        if doc.root.get("status") in ("submitted", "withdrawn")
        else field_changes.REVIEWERS
    )
    return command(
        project_id,
        field_id,
        actor,
        key,
        if_match,
        doc,
        response,
        "decide_field_change",
        roles,
        field_decisions.decide,
    )


@router.post("/{field_id}/actions")
def report_field_action(
    project_id: str,
    field_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    response: Response,
    if_match: Match = None,
):
    roles = (
        field_changes.REVIEWERS
        if doc.root.get("status") == "verified"
        else field_changes.PARTICIPANTS
    )
    return command(
        project_id,
        field_id,
        actor,
        key,
        if_match,
        doc,
        response,
        "record_field_action",
        roles,
        field_changes.action,
    )


@router.post("/{field_id}/apply")
def apply_field_change(
    project_id: str,
    field_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    response: Response,
    if_match: Match = None,
):
    return command(
        project_id,
        field_id,
        actor,
        key,
        if_match,
        doc,
        response,
        "apply_field_change",
        field_changes.EDITORS,
        field_decisions.apply,
    )
