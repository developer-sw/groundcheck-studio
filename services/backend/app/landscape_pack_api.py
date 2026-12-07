from fastapi import APIRouter

from .access import Actor, Document, Key, authorize
from .landscape_pack import install
from .store import checked, connect, read_one

router = APIRouter(prefix="/api/v1")


@router.post("/data-packs/{pack_id}/imports", status_code=201)
def import_pack(pack_id: str, doc: Document, actor: Actor, key: Key):
    with connect() as db:
        return install(db, pack_id, actor, key, doc.root)


@router.get("/projects/{project_id}/data-packs/{pack_id}")
def imported_pack(project_id: str, pack_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        return checked(
            "P1DataPack", read_one(db, "p1_data_packs", "id", project_id, pack_id)["document"]
        )
