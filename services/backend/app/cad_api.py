"""Authorized registration and retrieval of archived CAD provenance and display assets."""

from typing import Annotated

from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import JSONResponse

from . import cad_bundles, cad_store
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .sources_api import doc_page
from .store import connect, read_one

router = APIRouter(prefix="/api/v1/projects/{project_id}")

DrawingID = Annotated[str, Query(min_length=1, max_length=120)]


@router.post("/scenes/{revision_id}/tree-moves", operation_id="review_tree_move")
def review_tree_move(
    project_id: str,
    revision_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
):
    from .tree_moves import review

    response.headers["Cache-Control"] = "private, no-store"
    return review(project_id, revision_id, actor, key, if_match, doc.root)


@router.post("/scenes/{revision_id}/sunlight", operation_id="analyze_scene_sunlight")
def analyze_scene_sunlight(
    project_id: str,
    revision_id: str,
    actor: Actor,
    response: Response,
    doc: Document,
    _key: Key,
):
    # Pure query. Repeated POSTs share immutable inputs, never an edit receipt.
    from .sun_study import review

    response.headers["Cache-Control"] = "private, no-store"
    return review(project_id, revision_id, actor, doc.root)


@router.get("/scenes/{revision_id}/landscape", operation_id="get_scene_landscape")
def get_scene_landscape(
    project_id: str,
    revision_id: str,
    actor: Actor,
    green: DrawingID,
    primary: DrawingID,
    planting: DrawingID,
    facility: DrawingID,
    branch_id: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
):
    from .site_review import review

    # Layers are already JSON from the isolated parser. Encode in the
    # endpoint thread; do not walk every vertex on the ASGI event loop.
    return JSONResponse(
        review(
            project_id,
            revision_id,
            actor,
            (green, primary, planting, facility),
            branch_id=branch_id,
            include_receipts=True,
        ),
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/scenes/{revision_id}/facades", operation_id="get_scene_facades")
def get_scene_facades(
    project_id: str, revision_id: str, actor: Actor, response: Response
):
    from . import facade_review, generation_inputs

    with connect() as db:
        authorize(db, project_id, actor)
        generation_inputs.authorize_resource(db, project_id, "scene", revision_id)
        response.headers["Cache-Control"] = "private, no-store"
        return facade_review.review(db, project_id, revision_id)


@router.post("/cad/conversions", status_code=201)
def register_conversion(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "register_cad_conversion",
        doc.root,
        lambda db: cad_store.conversion(db, project_id, actor, doc.root),
        roles=("owner", "editor"),
    )


@router.get("/cad/conversions")
def list_conversions(
    project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None
):
    with connect() as db:
        authorize(db, project_id, actor)
        return doc_page(
            db, project_id, "cad_conversions", limit, cursor, "conversion_id"
        )


@router.get("/cad/conversions/{conversion_id}")
def get_conversion(project_id: str, conversion_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return read_one(db, "cad_conversions", "id", project_id, conversion_id)[
            "document"
        ]


@router.post("/cad/bundles", status_code=201)
def register_bundle(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "register_cad_bundle",
        doc.root,
        lambda db: cad_bundles.register_bundle(db, project_id, actor, doc.root),
        roles=("owner", "editor"),
    )


@router.get("/cad/bundles")
def list_bundles(
    project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None
):
    with connect() as db:
        authorize(db, project_id, actor)
        return doc_page(db, project_id, "cad_bundles", limit, cursor, "bundle_id")


@router.get("/cad/bundles/{bundle_id}")
def get_bundle(project_id: str, bundle_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return read_one(db, "cad_bundles", "id", project_id, bundle_id)["document"]


@router.get("/sources/{source_id}/cad-definitions")
def get_definitions(
    project_id: str,
    source_id: str,
    actor: Actor,
    reader_version: Annotated[int, Query(ge=3)] = 3,
):
    with connect() as db:
        authorize(db, project_id, actor)
        data, sha = cad_store.load_definitions(
            db, project_id, source_id, reader_version
        )
    return Response(
        data,
        media_type="application/json",
        headers={"ETag": f'"{sha}"', "Cache-Control": "private, no-store"},
    )
