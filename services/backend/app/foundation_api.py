"""Versioned business review resources. All writes share the project command receipt transaction."""

from typing import Annotated

from fastapi import APIRouter, Header, Query, Response
from psycopg import sql

from . import foundation_basis as bases
from . import foundation_graph as graphs
from . import foundation_inputs as inputs
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, version_document
from .store import Problem, checked, connect

router = APIRouter(prefix="/api/v1/projects/{project_id}")
Limit = Annotated[int, Query(ge=1, le=100)]
EDIT = ("owner", "editor")
REVIEW = ("owner", "reviewer")


def list_versions(project, actor, table, schema, limit, cursor):
    with connect() as db:
        authorize(db, project, actor)
        query = sql.SQL(
            "SELECT id,document FROM {} WHERE project_id=%s AND id>%s ORDER BY id LIMIT %s"
        ).format(sql.Identifier(table))
        rows = db.execute(query, (project, cursor or "", limit + 1)).fetchall()
        return checked(
            "Page" + schema,
            {
                "items": [row["document"] for row in rows[:limit]],
                "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
            },
        )


def create(project, actor, key, operation, data, action):
    return mutate(
        project,
        actor,
        key,
        operation,
        data,
        lambda db: action(db, project, actor, data),
        roles=EDIT,
    )


def decide(project, actor, key, operation, parent, data, action):
    return mutate(
        project,
        actor,
        key,
        operation,
        {"parent": parent, "body": data},
        lambda db: action(db, project, actor, parent, data),
        roles=REVIEW,
    )


@router.post("/dependency-graphs", status_code=201)
def create_graph(project_id: str, doc: Document, actor: Actor, key: Key):
    return create(project_id, actor, key, "create_dependency_graph", doc.root, graphs.create)


@router.get("/dependency-graphs")
def list_graphs(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    return list_versions(
        project_id, actor, "dependency_graph_versions", "DependencyGraphVersion", limit, cursor
    )


@router.get("/dependency-graphs/{graph_id}")
def graph(project_id: str, graph_id: str, actor: Actor):
    return version_document(
        project_id, actor, "dependency_graph_versions", graph_id, "DependencyGraphVersion"
    )


@router.post("/dependency-graphs/{graph_id}/reviews", status_code=201)
def review_graph(project_id: str, graph_id: str, doc: Document, actor: Actor, key: Key):
    return decide(
        project_id, actor, key, "review_dependency_graph", graph_id, doc.root, graphs.review
    )


@router.post("/dependency-graphs/{graph_id}/publish", status_code=201)
def publish_graph(project_id: str, graph_id: str, doc: Document, actor: Actor, key: Key):
    return decide(
        project_id, actor, key, "publish_dependency_graph", graph_id, doc.root, graphs.publish
    )


@router.post("/provenance", status_code=201)
def create_provenance(project_id: str, doc: Document, actor: Actor, key: Key):
    return create(project_id, actor, key, "create_provenance", doc.root, inputs.create_provenance)


@router.get("/provenance")
def list_provenance(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    return list_versions(
        project_id, actor, "data_provenance_versions", "DataProvenance", limit, cursor
    )


@router.get("/provenance/{provenance_id}")
def provenance(project_id: str, provenance_id: str, actor: Actor):
    return version_document(
        project_id, actor, "data_provenance_versions", provenance_id, "DataProvenance"
    )


@router.post("/provenance/{provenance_id}/reviews", status_code=201)
def review_provenance(project_id: str, provenance_id: str, doc: Document, actor: Actor, key: Key):
    return decide(
        project_id,
        actor,
        key,
        "review_provenance",
        provenance_id,
        doc.root,
        inputs.review_provenance,
    )


@router.post("/landscape-records", status_code=201)
def create_landscape(project_id: str, doc: Document, actor: Actor, key: Key):
    return create(
        project_id, actor, key, "create_landscape_record", doc.root, inputs.create_material
    )


@router.get("/landscape-records")
def list_landscape(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    return list_versions(project_id, actor, "landscape_records", "LandscapeRecord", limit, cursor)


@router.get("/landscape-records/{record_id}")
def landscape(project_id: str, record_id: str, actor: Actor):
    return version_document(project_id, actor, "landscape_records", record_id, "LandscapeRecord")


@router.post("/economic-inputs", status_code=201)
def create_economic(project_id: str, doc: Document, actor: Actor, key: Key):
    return create(project_id, actor, key, "create_economic_input", doc.root, inputs.create_economic)


@router.get("/economic-inputs")
def list_economic(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    return list_versions(
        project_id, actor, "economic_input_versions", "EconomicInputVersion", limit, cursor
    )


@router.get("/economic-inputs/{input_id}")
def economic(project_id: str, input_id: str, actor: Actor):
    return version_document(
        project_id, actor, "economic_input_versions", input_id, "EconomicInputVersion"
    )


@router.post("/impact-bases", status_code=201)
def create_basis(project_id: str, doc: Document, actor: Actor, key: Key):
    return create(project_id, actor, key, "create_impact_basis", doc.root, bases.create)


@router.get("/impact-bases")
def list_bases(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    return list_versions(
        project_id, actor, "impact_basis_versions", "ImpactBasisVersion", limit, cursor
    )


@router.get("/impact-bases/{basis_id}")
def impact_basis(project_id: str, basis_id: str, actor: Actor):
    return version_document(
        project_id, actor, "impact_basis_versions", basis_id, "ImpactBasisVersion"
    )


@router.get("/branches/{branch_id}/impact-basis")
def active_basis(project_id: str, branch_id: str, actor: Actor, response: Response):
    with connect() as db:
        authorize(db, project_id, actor)
        view = bases.active(db, project_id, branch_id)
        response.headers["ETag"] = f'"{view["branch_version"]}"'
        response.headers["Cache-Control"] = "no-store"
        return view


@router.put("/branches/{branch_id}/impact-basis")
def activate_basis(
    project_id: str,
    branch_id: str,
    doc: Document,
    actor: Actor,
    key: Key,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
):
    receipt = mutate(
        project_id,
        actor,
        key,
        "activate_impact_basis",
        {"branch_id": branch_id, "body": doc.root, "if_match": if_match},
        lambda db: bases.activate(db, project_id, actor, branch_id, if_match, doc.root),
        roles=REVIEW,
    )
    response.headers["ETag"] = f'"{receipt["branch_version"]}"'
    return receipt


@router.get("/branches/{branch_id}/impact-basis/history")
def basis_history(
    project_id: str, branch_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None
):
    with connect() as db:
        authorize(db, project_id, actor)
        bases.active(db, project_id, branch_id)
        if cursor and (not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 18):
            raise Problem(
                422, "INVALID_CURSOR", "Use the branch version returned by the previous page."
            )
        rows = db.execute(
            """SELECT document FROM impact_basis_activations WHERE project_id=%s AND branch_id=%s
               AND (%s::bigint IS NULL OR branch_version<%s) ORDER BY branch_version DESC LIMIT %s""",
            (project_id, branch_id, cursor, cursor, limit + 1),
        ).fetchall()
        return checked(
            "PageImpactBasisReceipt",
            {
                "items": [r["document"] for r in rows[:limit]],
                "next_cursor": str(rows[limit - 1]["document"]["branch_version"])
                if len(rows) > limit
                else None,
            },
        )
