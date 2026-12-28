"""Project-scoped upload, source inspection, calibration and import lifecycle routes."""

import hashlib
from datetime import UTC, datetime, timedelta
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Request, Response
from psycopg import sql

from . import import_jobs, import_review, source_objects, source_spatial
from .access import Actor, Document, Key, authorize, mutate
from .projects_api import Cursor, Limit, version_document
from .store import Problem, checked, connect, read_one
from .workspace import page

router = APIRouter(prefix="/api/v1/projects/{project_id}")


def doc_page(db, p, table, limit, cursor, id_name, *, result_id=None):
    where = sql.SQL(" AND result_id=%s") if result_id else sql.SQL("")
    query = sql.SQL(
        "SELECT document FROM {} WHERE project_id=%s AND id>%s {} ORDER BY id LIMIT %s"
    ).format(sql.Identifier(table), where)
    args = [p, cursor or ""] + ([result_id] if result_id else []) + [limit + 1]
    return page([r["document"] for r in db.execute(query, args)], limit, id_name)


@router.get("/sources")
def sources(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None):
    with connect() as db:
        authorize(db, project_id, actor)
        return doc_page(db, project_id, "source_versions", limit, cursor, "source_version_id")


@router.post("/uploads", status_code=201)
def reserve(project_id: str, actor: Actor, key: Key, doc: Document):
    return mutate(
        project_id,
        actor,
        key,
        "create_upload",
        doc.root,
        lambda db: source_objects.reserve(db, project_id, actor, doc.root),
    )


@router.put("/uploads/{upload_id}/content")
async def upload_bytes(project_id: str, upload_id: str, actor: Actor, key: Key, request: Request):
    with connect() as db:
        authorize(db, project_id, actor, write=True)
        reservation = source_objects.own_upload(db, project_id, upload_id, actor)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > min(
            reservation["request"]["size_bytes"], source_objects.MAX_BYTES
        ):
            raise Problem(413, "FILE_TOO_LARGE", "Upload exceeds the reserved size.")
        data.extend(chunk)
    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(
        mutate,
        project_id,
        actor,
        key,
        "store_upload_bytes",
        {"upload_id": upload_id, "sha256": hashlib.sha256(data).hexdigest()},
        lambda db: source_objects.receive(db, project_id, upload_id, actor, data),
    )


@router.post("/uploads/finalize")
def finalize(project_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "finalize_upload",
        doc.root,
        lambda db: source_objects.finalize(db, project_id, actor, doc.root),
    )


@router.get("/sources/{source_version_id}/download")
def download(project_id: str, source_version_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        from .review_snapshot import source_access
        source_access(db,project_id,[source_version_id])
        read_one(db, "source_versions", "id", project_id, source_version_id)
        token = uuid4()
        until = datetime.now(UTC) + timedelta(minutes=5)
        db.execute(
            "DELETE FROM source_downloads WHERE expires_at < clock_timestamp() AND project_id=%s",
            (project_id,),
        )
        db.execute(
            "INSERT INTO source_downloads VALUES (%s,%s,%s,%s,%s)",
            (project_id, token, actor, source_version_id, until),
        )
    return checked(
        "DownloadLink",
        {
            "download_url": f"/api/v1/projects/{project_id}/sources/{source_version_id}/content?ticket={token}",
            "expires_at": until.isoformat(),
        },
    )


def binary(data):
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/sources/{source_version_id}/content")
def source_bytes(project_id: str, source_version_id: str, ticket: UUID, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        from .review_snapshot import source_access
        source_access(db,project_id,[source_version_id])
        if not db.execute(
            "SELECT 1 FROM source_downloads WHERE project_id=%s AND source_id=%s AND actor=%s AND ticket=%s AND expires_at>clock_timestamp()",
            (project_id, source_version_id, actor, ticket),
        ).fetchone():
            raise Problem(403, "DOWNLOAD_EXPIRED", "Request a fresh link for this source.")
        src = read_one(db, "source_versions", "id", project_id, source_version_id)["document"]
    data = source_objects.get_blob(src["storage_key"])
    if hashlib.sha256(data).hexdigest() != src["sha256"]:
        raise Problem(503, "STORAGE_INTEGRITY", "Source hash mismatch.")
    return binary(data)


@router.get("/geometry-assets/{asset_id}/content")
def asset_bytes(project_id: str, asset_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        asset = read_one(db, "geometry_assets", "id", project_id, asset_id)
        from .review_snapshot import source_access

        source_access(db, project_id, [asset["source_id"]])
    data = source_objects.get_blob(asset["storage_key"])
    if hashlib.sha256(data).hexdigest() != asset["sha256"]:
        raise Problem(503, "STORAGE_INTEGRITY", "Asset hash mismatch.")
    return binary(data)


@router.post("/imports", status_code=202)
def enqueue(project_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "create_import",
        doc.root,
        lambda db: import_jobs.enqueue(db, project_id, doc.root),
    )


@router.get("/jobs")
def jobs(project_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None, scope: Literal["imports","all"]="imports"):
    with connect() as db:
        authorize(db, project_id, actor)
        if scope=="all":
            from .activity import list_jobs
            return list_jobs(db,project_id,actor,cursor,limit)
        rows = db.execute(
            """SELECT j.project_id, j.job_id, j.review_context_id, j.kind, j.status,
                      j.attempt, j.error_code, i.stage, i.request, i.adapter_version, i.source_id
               FROM import_inputs i JOIN jobs j USING (project_id, job_id)
               WHERE j.project_id=%s AND j.job_id>%s ORDER BY j.job_id LIMIT %s""",
            (project_id, cursor or "", limit + 1),
        ).fetchall()
        return page([import_jobs.import_status(r, r) for r in rows], limit, "job_id")


def authorized_job(db, project_id, job_id, actor):
    authorize(db, project_id, actor)
    result = import_jobs.job_view(db, project_id, job_id)
    if result["type"] == "fixed_export":
        from .fixed_exports import run_access

        run_access(db, project_id, actor, job_id)
    return result


# Keep capacity for writes and immediate reads under concurrent long polling.
_wait_slots = BoundedSemaphore(12)


def wait_for_completion(db, wait_ms):
    list(db.notifies(timeout=wait_ms / 1000, stop_after=1))


@router.get("/jobs/{job_id}")
def job(
    project_id: str,
    job_id: str,
    actor: Actor,
    wait_ms: Annotated[int, Query(ge=0, le=3000)] = 0,
):
    with connect() as db:
        if not wait_ms or not _wait_slots.acquire(blocking=False):
            return authorized_job(db, project_id, job_id, actor)
        try:
            key = hashlib.sha256(f"{project_id}/{job_id}".encode()).hexdigest()[:40]
            db.execute(sql.SQL("LISTEN {}").format(sql.Identifier("studio_done_" + key)))
            db.commit()
            result = authorized_job(db, project_id, job_id, actor)
            if result["status"] not in ("running", "queued"):
                return result
            # Wait without a snapshot or locks. Always revalidate after waking.
            db.commit()
            wait_for_completion(db, wait_ms)
            return authorized_job(db, project_id, job_id, actor)
        finally:
            _wait_slots.release()


def lifecycle_roles(project, actor, jid):
    from .spatial_jobs import PHYSICAL, ROLES

    with connect() as db:
        authorize(db, project, actor)
        kind = read_one(db, "jobs", "job_id", project, jid)["kind"]
        if kind=="fixed_export":
            from .fixed_exports import run_access
            run_access(db,project,actor,jid)
    if kind == "requirement_extraction":
        from .requirements_extractions import ROLES as extraction_roles
        return extraction_roles
    return ROLES if kind in (PHYSICAL, "change_impact", "as_built_review","fixed_export") else None


@router.post("/jobs/{job_id}/cancel")
def cancel(project_id: str, job_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "cancel_job",
        {"id": job_id, "body": doc.root},
        lambda db: import_jobs.transition(db, project_id, job_id, doc.root, "cancel"),
        roles=lifecycle_roles(project_id, actor, job_id),
    )


@router.post("/jobs/{job_id}/retry")
def retry(project_id: str, job_id: str, actor: Actor, key: Key):
    from .generation_inputs import authorize_read

    return mutate(
        project_id,
        actor,
        key,
        "retry_import",
        {"id": job_id},
        lambda db: import_jobs.transition(db, project_id, job_id, {}, "retry"),
        roles=lifecycle_roles(project_id, actor, job_id),
        authorize_replay=lambda db, saved: authorize_read(db,project_id,job_id) if saved["type"]=="alternative_generation" else None,
    )


@router.get("/imports/{import_result_id}")
def result(project_id: str, import_result_id: str, actor: Actor):
    with connect() as db:
        authorize(db, project_id, actor)
        document = read_one(db, "import_results", "id", project_id, import_result_id)["document"]
        if "adapter_version" in document:
            return document
        # Pre-versioned immutable result JSON retains its original bytes and identifiers.
        inputs = read_one(db, "import_inputs", "job_id", project_id, import_result_id)
        return {**document, "adapter_version": inputs["adapter_version"]}


@router.get("/imports/{import_result_id}/candidates")
def candidates(
    project_id: str, import_result_id: str, actor: Actor, limit: Limit = 50, cursor: Cursor = None,
    candidate_id: Annotated[str | None, Query(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")] = None,
):
    with connect() as db:
        authorize(db, project_id, actor)
        read_one(db, "import_results", "id", project_id, import_result_id)
        if candidate_id is not None:
            rows = db.execute(
                """SELECT document FROM import_candidates
                   WHERE project_id=%s AND id=%s AND result_id=%s AND id>%s""",
                (project_id, candidate_id, import_result_id, cursor or ""),
            )
            return {"items": [r["document"] for r in rows], "next_cursor": None}
        return doc_page(
            db,
            project_id,
            "import_candidates",
            limit,
            cursor,
            "candidate_id",
            result_id=import_result_id,
        )


@router.post("/imports/{import_result_id}/change-sets", status_code=201)
def accept(project_id: str, import_result_id: str, doc: Document, actor: Actor, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "accept_import",
        {"id": import_result_id, "body": doc.root},
        lambda db: import_review.accept(db, project_id, import_result_id, doc.root),
    )


@router.post("/calibrations", status_code=201)
def create_calibration(project_id: str, actor: Actor, doc: Document, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "create_calibration",
        doc.root,
        lambda db: source_spatial.calibration(db, project_id, doc.root),
    )


@router.get("/calibrations/{calibration_version_id}")
def get_calibration(project_id: str, calibration_version_id: str, actor: Actor):
    return version_document(
        project_id, actor, "calibrations", calibration_version_id, "Calibration"
    )


@router.post("/mapping-profiles", status_code=201)
def create_mapping(project_id: str, actor: Actor, doc: Document, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "create_mapping",
        doc.root,
        lambda db: source_spatial.mapping(db, project_id, doc.root),
    )


@router.get("/mapping-profiles/{mapping_profile_id}")
def get_mapping(project_id: str, mapping_profile_id: str, actor: Actor):
    return version_document(
        project_id, actor, "mapping_profiles", mapping_profile_id, "MappingProfile"
    )


@router.post("/source-manifests", status_code=201)
def create_source_manifest(project_id: str, actor: Actor, doc: Document, key: Key):
    return mutate(
        project_id,
        actor,
        key,
        "create_source_manifest",
        doc.root,
        lambda db: source_spatial.manifest(db, project_id, doc.root),
    )


@router.get("/source-manifests/{source_manifest_version_id}")
def get_manifest(project_id: str, source_manifest_version_id: str, actor: Actor):
    return version_document(
        project_id, actor, "source_manifests", source_manifest_version_id, "SourceManifest"
    )
