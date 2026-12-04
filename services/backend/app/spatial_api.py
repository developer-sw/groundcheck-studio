"""Project-bound rules, reproducible spatial runs, and separately recorded review decisions."""

from fastapi import APIRouter

from . import spatial_issues as issues
from . import spatial_jobs as jobs
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit, version_document
from .store import connect

router = APIRouter(prefix="/api/v1/projects/{project_id}")


@router.get("/rule-packs/{rule_pack_version_id}")
def rule_pack(project_id: str, rule_pack_version_id: str, actor: Actor):
    return version_document(
        project_id, actor, "rule_packs", rule_pack_version_id, "RulePack"
    )


@router.post("/rule-packs", status_code=201)
def register(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "create_rule_pack",
        doc.root,
        lambda db: jobs.register_pack(db, project_id, doc.root),
        roles=("owner", "editor"),
    )


def start(project, actor, key, doc, kind):
    return mutate(
        project,
        actor,
        key,
        "run_" + kind,
        doc.root,
        lambda db: jobs.enqueue(db, project, actor, doc.root, kind),
        roles=jobs.ROLES,
    )


@router.post("/checks", status_code=202)
def check(project_id: str, actor: Actor, key: Key, doc: Document):
    return start(project_id, actor, key, doc, jobs.CHECK)


@router.post("/quantities", status_code=202)
def quantities(project_id: str, actor: Actor, key: Key, doc: Document):
    return start(project_id, actor, key, doc, jobs.QUANTITY)


def result(project, actor, identifier, kind):
    with connect() as db:
        authorize(db, project, actor)
        return jobs.result_view(db, project, kind, identifier)


@router.get("/checks/{check_run_id}")
def check_result(project_id: str, check_run_id: str, actor: Actor):
    return result(project_id, actor, check_run_id, jobs.CHECK)


@router.get("/quantities/{quantity_run_id}")
def quantities_result(project_id: str, quantity_run_id: str, actor: Actor):
    return result(project_id, actor, quantity_run_id, jobs.QUANTITY)


def history(project, actor, kind, branch, cursor, limit):
    with connect() as db:
        authorize(db, project, actor)
        return jobs.history(db, project, kind, branch, cursor, limit)


@router.get("/checks")
def checks(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 50,
    cursor: Cursor = None,
):
    return history(project_id, actor, jobs.CHECK, branch_id, cursor, limit)


@router.get("/quantities")
def quantity_history(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 50,
    cursor: Cursor = None,
):
    return history(project_id, actor, jobs.QUANTITY, branch_id, cursor, limit)


@router.get("/issues")
def issue_list(
    project_id: str,
    actor: Actor,
    branch_id: str = "branch_main",
    limit: Limit = 50,
    cursor: Cursor = None,
):
    with connect() as db:
        authorize(db, project_id, actor)
        return issues.history(db, project_id, branch_id, cursor, limit)


@router.post("/issues", status_code=201)
def issue_create(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "create_issue",
        doc.root,
        lambda db: issues.create(db, project_id, actor, doc.root),
        roles=jobs.ROLES,
    )


@router.patch("/issues/{issue_id}")
def issue_update(project_id: str, issue_id: str, actor: Actor, key: Key, doc: Document):
    roles = issues.REVIEWERS if doc.root.get("status") in issues.FINAL else jobs.ROLES
    return mutate(
        project_id,
        actor,
        key,
        "update_issue",
        {"id": issue_id, "body": doc.root},
        lambda db: issues.update(db, project_id, actor, issue_id, doc.root),
        roles=roles,
    )
