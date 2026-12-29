"""Durable fixed-input exports. Publication and download are independently authorized."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from psycopg.types.json import Jsonb

from . import (
    cad_store,
    export_detail,
    export_geometry,
    export_reports,
    inspection_exports,
    review_snapshot,
    source_objects,
    worker,
)
from .access import authorize
from .foundation_refs import now
from .requirements_extractions import LeaseLost, keep_lease
from .store import Problem, checked, connect, digest, insert_row, read_one

VERSION = "groundcheck.fixed-export/1.4"
TEMPLATE = "p6-v1"
MIME = {
    "pdf": "application/pdf",
    "json": "application/json",
    "csv": "text/csv; charset=utf-8",
    "svg": "image/svg+xml",
    "glb": "model/gltf-binary",
    "dxf": "image/vnd.dxf",
}
MAX_BYTES = 64 * 1024 * 1024


def run_access(db, p, actor, rid):
    row = read_one(db, "export_runs", "id", p, rid)
    review_snapshot.access(db, p, actor, row["snapshot"])
    return row


def landscape_proof(p, actor, body):
    """Read private storage outside the project mutation lock."""
    from .site_lineage import ROLES
    from .site_verification import verify

    if "detail_glb" not in body and "tree_report" not in body:
        return None
    checked("CreateExport", body)
    inspection_exports.scope(body)
    binding = body.get("tree_report", body.get("detail_glb", {})).get("landscape")
    if not binding:
        return None
    with connect() as db:
        authorize(db, p, actor)
        branch = body.get("branch_id", "branch_main")
        context = body["review_context_id"]
        revision = review_snapshot.owned_context(db, p, branch, context)[
            "scene_revision_id"
        ]
        if "detail_glb" in body and body["detail_glb"]["scene_revision_id"] != revision:
            review_snapshot.mismatch()
    return verify(
        p, actor, revision, tuple(binding[r] for r in ROLES[1:]), branch, context
    )


def enqueue(db, p, actor, body, proof=None):
    checked("CreateExport", body)
    fmt = body["format"]
    if fmt not in MIME:
        raise Problem(
            422, "FORMAT_UNSUPPORTED", "Choose PDF, JSON, CSV, SVG, GLB or DXF."
        )
    if body["template_version"] != TEMPLATE:
        raise Problem(422, "UNKNOWN_TEMPLATE", "Choose the installed p6-v1 template.")
    report_kind = inspection_exports.scope(body)
    if set(body["include_sections"]) - export_reports.NAMES.keys():
        raise Problem(422, "UNKNOWN_SECTION", "Choose documented report sections.")
    detail = body.get("detail_glb")
    if detail and fmt != "glb":
        raise Problem(422, "DETAIL_FORMAT", "상세 검토 모델의 파일 형식은 GLB입니다.")
    if detail and (body.get("view") or body["include_sections"]):
        raise Problem(422, "DETAIL_SCOPE", "상세 모델은 판본 전체를 출력합니다.")
    snap = review_snapshot.capture(db, p, actor, body)
    if report_kind:
        reuse = inspection_exports.pin(db, actor, snap, report_kind, body, proof)
        if reuse:
            run_access(db, p, actor, reuse)
            return job_view(db, p, reuse, detailed=False)
    if detail:
        reuse = export_detail.pin(db, p, actor, snap, detail, proof)
        if reuse:
            run_access(db, p, actor, reuse)
            return job_view(db, p, reuse, detailed=True)
    snap.update(
        format=fmt,
        report_type=body.get("report_type", "design"),
        template_version=TEMPLATE,
    )
    stamp = now()
    fingerprint = {
        "engine": "groundcheck.fixed-export",
        "engine_version": VERSION,
        "schema_version": "1.0",
        "model_id": None,
        "prompt_version": None,
        "input_sha256": digest(snap),
        "execution_mode": "local_rules",
    }
    snap["created_at"] = stamp
    if len(json.dumps(snap, ensure_ascii=False).encode()) > MAX_BYTES:
        raise Problem(413, "EXPORT_RESOURCE_LIMIT", "Narrow the review scope.")
    rid = str(uuid4())
    cid = body["review_context_id"]
    insert_row(
        db,
        "jobs",
        dict(
            project_id=p,
            job_id=rid,
            review_context_id=cid,
            kind="fixed_export",
            status="queued",
        ),
    )
    insert_row(
        db,
        "export_runs",
        dict(
            project_id=p,
            id=rid,
            actor=actor,
            branch_id=snap["branch_id"],
            context_id=cid,
            snapshot=Jsonb(snap),
            fingerprint=Jsonb(fingerprint),
        ),
    )
    return job_view(db, p, rid, detailed=bool(detail))


def job_view(db, p, rid, *, detailed=None):
    j = read_one(db, "jobs", "job_id", p, rid)
    if detailed is None:
        detailed = db.execute(
            "SELECT snapshot ? 'detail_manifest' AS detailed FROM export_runs WHERE project_id=%s AND id=%s",
            (p, rid),
        ).fetchone()["detailed"]
    return checked(
        "Job",
        dict(
            project_id=p,
            job_id=rid,
            type="fixed_export",
            **({"export_variant": "detail_glb"} if detailed else {}),
            status=j["status"],
            review_context_id=j["review_context_id"],
            attempt=max(1, j["attempt"]),
            progress_stage=j["status"],
            result_type="artifact" if j["status"] == "succeeded" else None,
            result_id=rid if j["status"] == "succeeded" else None,
            error_code=j["error_code"],
        ),
    )


def render(snap, defs):
    fmt = snap["format"]
    mapping = []
    omissions = []
    if "tree_report" in snap:
        omissions.append(snap["tree_report"]["impact"]["reason"])
    elif "inspection_report" in snap:
        if not snap["inspection_report"].get("impact"):
            omissions.append("연결된 설계변경비 산정 자료가 없어 미산정")
    elif not snap["records"]["impacts"] and not snap["records"].get("generation"):
        omissions.append("선택한 경제·공정 실행이 없어 미산정")
    if fmt == "json":
        data = json.dumps(
            {"package_version": "1.0", "review": snap},
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    elif fmt == "dxf":
        data, mapping, notes = export_geometry.dxf(snap, defs)
        omissions.extend(notes)
    elif fmt == "svg":
        data = export_geometry.svg(snap, defs)
    elif fmt == "csv":
        data = export_reports.csv_file(snap)
    elif fmt == "pdf":
        data = export_reports.pdf_file(snap)
    elif fmt == "glb":
        data = export_geometry.glb(snap, defs)
        if any(e.get("height_zones") for e in export_geometry.entities(snap)):
            omissions.append(
                "구역별 높이는 검수자가 채택한 경계와 층고·기준면 가정으로 만든 검토 모형입니다. 실제 층고·절대 표고·옥탑은 미확인입니다."
            )
        omissions.append(
            "검토된 IFC 표시 메시와 CAD 평면 심벌을 포함합니다. 건물의 미확인 높이는 평면으로, 미확인 하단 표고는 표시 원점으로 나타냅니다. 미정합 XREF와 미제공 제작 형상은 제외됩니다."
        )
    else:
        raise Problem(422, "FORMAT_UNSUPPORTED", "Unsupported output format.")
    if len(data) > MAX_BYTES:
        raise Problem(
            413, "EXPORT_RESOURCE_LIMIT", "Reduce the output layers or report sections."
        )
    return data, mapping, omissions


def run_job(job):
    p, rid = job["project_id"], job["job_id"]
    try:
        with keep_lease(job):
            with connect() as db:
                row = read_one(db, "export_runs", "id", p, rid)
                review_snapshot.access(db, p, row["actor"], row["snapshot"])
                if authorize(db, p, row["actor"]) not in (
                    "owner",
                    "editor",
                    "reviewer",
                ):
                    raise Problem(403, "FORBIDDEN", "Export role revoked.")
                snap = row["snapshot"]
                fp = row["fingerprint"]
                if fp["engine_version"] != VERSION:
                    raise Problem(
                        409,
                        "ENGINE_VERSION_CHANGED",
                        "Request an output with the installed engine.",
                    )
                defs = {}
                detailed = "detail_manifest" in snap
                if not detailed and snap["format"] in ("dxf", "svg", "glb"):
                    for pin in snap["cad"]["cad_sources"]:
                        data, sha = cad_store.load_definitions(
                            db, p, pin["source_version_id"], pin["reader_version"]
                        )
                        if sha != pin["definition_sha256"]:
                            raise Problem(
                                409,
                                "SNAPSHOT_MISMATCH",
                                "CAD display definition differs from its pin.",
                            )
                        sid = pin["source_version_id"]
                        parsed = json.loads(data)["definitions"]
                        if sid in defs and defs[sid] != parsed:
                            raise Problem(
                                422,
                                "AMBIGUOUS_CAD_VERSION",
                                "Select one reviewed symbol definition version.",
                            )
                        defs[sid] = parsed
                if not detailed and snap["format"] == "glb":
                    for pin in snap["display_assets"]:
                        asset = read_one(db, "geometry_assets", "id", p, pin["id"])
                        data = source_objects.get_blob(asset["storage_key"])
                        if hashlib.sha256(data).hexdigest() != pin["sha256"]:
                            raise Problem(
                                503,
                                "STORAGE_INTEGRITY",
                                "The display mesh differs from its pinned digest.",
                            )
                        defs[("mesh", pin["id"])] = json.loads(data)
            if (
                digest({k: v for k, v in snap.items() if k != "created_at"})
                != fp["input_sha256"]
            ):
                raise Problem(
                    409, "SNAPSHOT_MISMATCH", "The stored input fingerprint differs."
                )
            if detailed:
                data, mapping, omissions = export_detail.render(snap, row["actor"])
                if len(data) > MAX_BYTES:
                    raise Problem(
                        413,
                        "EXPORT_RESOURCE_LIMIT",
                        "상세 파일 용량 한도를 초과했습니다.",
                    )
            else:
                inspection_exports.resolve(snap, row["actor"], rid)
                data, mapping, omissions = render(snap, defs)
            key, sha = source_objects.put_blob(p, "outputs", data)
            with connect() as db:
                db.execute("SELECT 1 FROM projects WHERE project_id=%s FOR SHARE", (p,))
                run_access(db, p, row["actor"], rid)
                if authorize(db, p, row["actor"]) not in (
                    "owner",
                    "editor",
                    "reviewer",
                ):
                    raise Problem(403, "FORBIDDEN", "Export role revoked.")
                if not worker.finish(db, job, "succeeded"):
                    return
                manifest = {
                    k: snap[k]
                    for k in (
                        "context",
                        "cad",
                        "display_assets",
                        "selection",
                        "view",
                        "contexts_used",
                        "sources_used",
                        "include_sections",
                        "branch_version",
                    )
                }
                if detailed:
                    manifest["detail_glb"] = snap["detail_manifest"]
                for kind in inspection_exports.KINDS:
                    if kind in snap:
                        manifest[kind] = snap[kind]
                basis = snap["business_basis"] or {}
                manifest.update(
                    impact_basis_version_id=basis.get("impact_basis_version_id"),
                    graph_version_id=basis.get("graph_version_id"),
                    baseline_context=snap["docs"].get("baseline_context"),
                    source_versions=[
                        {
                            "source_version_id": s["source_version_id"],
                            "sha256": s["sha256"],
                        }
                        for s in snap["source_versions"]
                    ],
                    spatial_run_ids=[r["id"] for r in snap["spatial"]],
                    cad_entity_map=mapping,
                    generated_at=now(),
                )
                artifact = checked(
                    "Artifact",
                    dict(
                        artifact_id=rid,
                        project_id=p,
                        review_context_id=row["context_id"],
                        branch_id=row["branch_id"],
                        scene_revision_id=snap["context"]["scene_revision_id"],
                        format=snap["format"],
                        storage_key=key,
                        sha256=sha,
                        template_version=TEMPLATE,
                        fingerprint=fp,
                        created_at=snap["created_at"],
                        report_type=snap["report_type"],
                        byte_length=len(data),
                        omissions=omissions,
                        input_manifest=manifest,
                    ),
                )
                insert_row(
                    db,
                    "export_artifacts",
                    dict(project_id=p, id=rid, document=Jsonb(artifact)),
                )
    except LeaseLost:
        return
    except Exception as exc:
        with connect() as db:
            worker.finish(
                db,
                job,
                "failed",
                exc.code if isinstance(exc, Problem) else "EXPORT_RENDER_FAILED",
            )


def artifact(db, p, actor, rid):
    run_access(db, p, actor, rid)
    return read_one(db, "export_artifacts", "id", p, rid)["document"]


def ticket(db, p, actor, rid):
    db.execute("SELECT 1 FROM projects WHERE project_id=%s FOR SHARE", (p,))
    artifact(db, p, actor, rid)
    token = uuid4()
    end = datetime.now(UTC) + timedelta(minutes=5)
    db.execute(
        "DELETE FROM artifact_tickets WHERE project_id=%s AND expires_at<clock_timestamp()",
        (p,),
    )
    db.execute(
        "INSERT INTO artifact_tickets VALUES (%s,%s,%s,%s,%s)",
        (p, rid, actor, token, end),
    )
    return checked(
        "DownloadLink",
        dict(
            download_url=f"/api/v1/projects/{p}/artifacts/{rid}/content?ticket={token}",
            expires_at=end.isoformat(),
        ),
    )


def content(db, p, actor, rid, token):
    db.execute("SELECT 1 FROM projects WHERE project_id=%s FOR SHARE", (p,))
    a = artifact(db, p, actor, rid)
    if not db.execute(
        "SELECT 1 FROM artifact_tickets WHERE project_id=%s AND artifact_id=%s AND actor=%s AND ticket=%s AND expires_at>clock_timestamp()",
        (p, rid, actor, token),
    ).fetchone():
        raise Problem(403, "DOWNLOAD_EXPIRED", "Request a new download link.")
    data = source_objects.get_blob(a["storage_key"])
    if hashlib.sha256(data).hexdigest() != a["sha256"]:
        raise Problem(
            503, "STORAGE_INTEGRITY", "The output file differs from its digest."
        )
    return a, data
