from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from . import catalogs, study_branches, workspace
from .access import Actor, Document, Key, authorize, mutate
from .store import Problem, checked, connect, read_one

router = APIRouter(prefix="/api/v1")
Limit = Annotated[int, Query(ge=1, le=200)]
Cursor = Annotated[str | None, Query(min_length=1)]


@router.get("/projects/{project_id}/branches")
def list_branches(
    project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None
):
    with connect() as db:
        authorize(db, project_id, actor)
        return study_branches.list_branches(db, project_id, cursor, limit)


@router.post("/projects/{project_id}/branches", status_code=201)
def create_branch(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "create_study_branch",
        doc.root,
        lambda db: study_branches.create(db, project_id, actor, doc.root),
        roles=("owner", "editor"),
        authorize_replay=lambda db, saved: study_branches.authorize_replay(
            db, project_id, actor, saved
        ),
    )


@router.get("/projects")
def list_projects(actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    with connect() as db:
        workspace.register_account(db, actor)
        rows = db.execute(
            """SELECT p.document FROM projects p JOIN memberships m USING(project_id)
               WHERE m.user_id=%s AND p.project_id>%s ORDER BY p.project_id LIMIT %s""",
            (actor, cursor or "", limit + 1),
        )
        return workspace.page(
            [checked("Project", r["document"]) for r in rows], limit, "project_id"
        )


@router.post("/projects", status_code=201)
def create_project(doc: Document, actor: Actor, key: Key):
    with connect() as db:
        return workspace.create_project(db, actor, key, doc.root)


@router.patch("/projects/{project_id}")
def update_project(project_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "update_project",
        doc.root,
        lambda db: workspace.update_project(db, project_id, doc.root),
        manage=True,
    )


@router.get("/projects/{project_id}/membership")
def membership(project_id: str, actor: Actor):
    with connect() as db:
        role = authorize(db, project_id, actor)
        return checked("Member", {"user_id": actor, "role": role})


@router.get("/projects/{project_id}/members")
def members(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    with connect() as db:
        authorize(db, project_id, actor)
        rows = db.execute(
            """SELECT user_id,role FROM memberships WHERE project_id=%s AND user_id>%s
               ORDER BY user_id LIMIT %s""",
            (project_id, cursor or "", limit + 1),
        )
        return workspace.page(
            [checked("Member", row) for row in rows], limit, "user_id"
        )


@router.put("/projects/{project_id}/members/{user_id}")
def set_member(project_id: str, user_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "set_member",
        {"user_id": user_id, "body": doc.root},
        lambda db: workspace.set_member(db, project_id, user_id, doc.root),
        manage=True,
    )


def version_document(project, actor, table, version, schema):
    with connect() as db:
        authorize(db, project, actor)
        return checked(schema, read_one(db, table, "id", project, version)["document"])


@router.get("/projects/{project_id}/catalogs/{catalog_version_id}")
def get_catalog(project_id: str, catalog_version_id: str, actor: Actor):
    return version_document(
        project_id, actor, "catalogs", catalog_version_id, "CatalogVersion"
    )


@router.get("/projects/{project_id}/evidence/{evidence_id}")
def get_evidence(project_id: str, evidence_id: str, actor: Actor):
    return version_document(
        project_id, actor, "evidence", evidence_id, "EvidenceAnchor"
    )


@router.get("/projects/{project_id}/sources/{source_version_id}")
def get_source(project_id: str, source_version_id: str, actor: Actor):
    return version_document(
        project_id, actor, "source_versions", source_version_id, "SourceVersion"
    )


@router.post("/projects/{project_id}/catalogs", status_code=201)
def create_catalog(project_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "create_catalog",
        doc.root,
        lambda db: catalogs.create_catalog(db, project_id, doc.root),
    )


@router.put("/projects/{project_id}/branches/{branch_id}/context")
def activate_context(
    project_id: str,
    branch_id: str,
    doc: Document,
    actor: Actor,
    key: Key,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
):
    def activate(db):
        role = authorize(db, project_id, actor)
        current = read_one(db, "branches", "branch_id", project_id, branch_id)
        ctx = read_one(
            db,
            "contexts",
            "review_context_id",
            project_id,
            current["active_review_context_id"],
        )
        changes_requirements = (
            doc.root.get("requirement_set_version_id")
            != ctx["requirement_set_version_id"]
        )
        # Legacy verified input bundles could be selected together with their
        # rule pack by an editor. Entering or leaving a human-published set
        # changes an E05 decision and needs the project review capability.
        if (
            changes_requirements
            and role == "editor"
            and db.execute(
                """SELECT 1 FROM requirement_sets WHERE project_id=%s AND id=ANY(%s)
               AND document ? 'review_ids' LIMIT 1""",
                (
                    project_id,
                    [
                        ctx["requirement_set_version_id"],
                        doc.root.get("requirement_set_version_id"),
                    ],
                ),
            ).fetchone()
        ):
            raise Problem(
                403,
                "FORBIDDEN",
                "A reviewer must activate a different requirement set.",
            )
        if role == "reviewer" and any(
            doc.root.get(k) != ctx[k]
            for k in (
                "source_manifest_version_id",
                "analysis_profile_version_id",
                "rule_pack_version_id",
                "catalog_version_id",
                "scene_revision_id",
            )
        ):
            raise Problem(
                403, "FORBIDDEN", "Changing design inputs requires an editor."
            )
        return catalogs.activate(db, project_id, branch_id, if_match, doc.root)

    branch = mutate(
        project_id,
        actor,
        key,
        "activate_context",
        {"branch_id": branch_id, "body": doc.root, "if_match": if_match},
        activate,
        roles=("owner", "editor", "reviewer"),
    )
    response.headers["ETag"] = '"{}"'.format(branch["branch_version"])
    return branch
