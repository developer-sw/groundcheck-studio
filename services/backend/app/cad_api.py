"""Authorized registration and retrieval of archived CAD provenance and display assets."""

from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from . import cad_bundles, cad_store
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit
from .sources_api import doc_page
from .store import Problem, connect, read_one

router = APIRouter(prefix="/api/v1/projects/{project_id}")

DrawingID = Annotated[str, Query(min_length=1, max_length=120)]


def _unique_selection(request: Request):
    from .site_lineage import ROLES

    for key in (*ROLES[1:], "branch_id", "review_context_id", "comparison"):
        if len(request.query_params.getlist(key)) > 1:
            raise Problem(
                422,
                "SITE_DUPLICATE_PARAMETER",
                "분기·검토 판본과 도면 역할을 한 번씩만 지정하세요.",
            )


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


@router.get(
    "/scenes/{revision_id}/landscape-binding", operation_id="get_landscape_binding"
)
def get_landscape_binding(
    request: Request,
    project_id: str,
    revision_id: str,
    actor: Actor,
    response: Response,
    branch_id: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
    review_context_id: Annotated[
        str | None, Query(min_length=1, max_length=120)
    ] = None,
):
    from .site_binding import current

    _unique_selection(request)
    response.headers["Cache-Control"] = "private, no-store"
    return current(project_id, revision_id, actor, branch_id, review_context_id)


@router.post(
    "/scenes/{revision_id}/landscape-binding", operation_id="review_landscape_binding"
)
def review_landscape_binding(
    project_id: str,
    revision_id: str,
    actor: Actor,
    key: Key,
    doc: Document,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
):
    from .site_binding import review_link

    response.headers["Cache-Control"] = "private, no-store"
    return review_link(project_id, revision_id, actor, key, if_match, doc.root)


@router.get("/scenes/{revision_id}/landscape", operation_id="get_scene_landscape")
def get_scene_landscape(
    request: Request,
    project_id: str,
    revision_id: str,
    actor: Actor,
    green: DrawingID,
    primary: DrawingID,
    planting: DrawingID,
    facility: DrawingID,
    branch_id: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
    review_context_id: Annotated[
        str | None, Query(min_length=1, max_length=120)
    ] = None,
    comparison: bool = False,
):
    from .site_review import review

    _unique_selection(request)
    # Layers are already JSON from the isolated parser. Encode in the
    # endpoint thread; do not walk every vertex on the ASGI event loop.
    return JSONResponse(
        review(
            project_id,
            revision_id,
            actor,
            (green, primary, planting, facility),
            branch_id=branch_id,
            context_id=review_context_id,
            comparison=comparison,
            include_receipts=True,
            include_plan=True,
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


@router.get(
    "/scenes/{revision_id}/building-lines", operation_id="get_scene_building_lines"
)
def get_scene_building_lines(
    project_id: str, revision_id: str, actor: Actor, wall_review: bool = False
):
    from . import building_lines, generation_inputs

    with connect() as db:
        authorize(db, project_id, actor)
        generation_inputs.authorize_resource(db, project_id, "scene", revision_id)
        data = building_lines.review(
            db, project_id, revision_id, include_walls=wall_review
        )
        return JSONResponse(data, headers={"Cache-Control": "private, no-store"})


@router.get(
    "/scenes/{revision_id}/building-details", operation_id="get_scene_building_details"
)
def get_scene_building_details(
    request: Request,
    project_id: str,
    revision_id: str,
    actor: Actor,
    binding_sha256: Annotated[str, Query(pattern="^[a-f0-9]{64}$")],
    branch_id: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
    review_context_id: Annotated[
        str | None, Query(min_length=1, max_length=120)
    ] = None,
):
    from . import building_details

    _unique_selection(request)
    if len(request.query_params.getlist("binding_sha256")) != 1:
        raise Problem(422, "INVALID_INPUT", "한 도면 연결만 지정하세요.")
    data = building_details.review(
        project_id, revision_id, actor, branch_id, review_context_id, binding_sha256
    )
    return JSONResponse(data, headers={"Cache-Control": "private, no-store"})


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
