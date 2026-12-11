"""Clone a reviewed synthetic design into an independently owned project."""

import json
from uuid import uuid4

from . import review_snapshot, workspace
from .access import authorize
from .store import (
    ROOT,
    Problem,
    checked,
    connect,
    insert_row,
    read_one,
    scene,
    seed_bundle,
)


def unsupported():
    raise Problem(
        422,
        "CLONE_REIMPORT_REQUIRED",
        "외부 원본이나 자산이 있는 장면입니다. 새 프로젝트에서 사용 범위를 확인하고 자료를 다시 반입하세요.",
    )


def bundle_for(db, project, context_id, name, target):
    ctx = review_snapshot.context_access(db, project, context_id)
    layout = scene(db, project, ctx["scene_revision_id"])
    if not layout["synthetic"] or any(
        e.get("cad_instance")
        or e.get("canonical_geometry_asset")
        or e.get("derived_mesh_asset_id")
        for e in layout["entities"]
    ):
        unsupported()
    destination = workspace.starter_bundle(
        {
            "project_id": target,
            "name": name,
            "data_policy": "synthetic_only",
            "archived": False,
        }
    )
    fresh = destination["review_context"]
    manifest = read_one(
        db, "source_manifests", "id", project, ctx["source_manifest_version_id"]
    )["document"]
    shipped = json.loads(
        (ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8")
    )
    if (
        manifest["calibration_version_ids"]
        or manifest.get("cad_bundle_ids")
        or set(manifest["mapping_profile_versions"])
        - set(shipped["source_manifest"]["mapping_profile_versions"])
    ):
        unsupported()
    destination["source_manifest"]["mapping_profile_versions"] = list(
        manifest["mapping_profile_versions"]
    )
    # Only the shipped catalog/source records are independently available in a
    # new workspace. Never copy storage keys or membership/approval records.
    public = {s["source_version_id"]: s["sha256"] for s in destination["sources"]}
    for sid in manifest["source_version_ids"]:
        source = read_one(db, "source_versions", "id", project, sid)["document"]
        if not source["synthetic"] or public.get(sid) != source["sha256"]:
            unsupported()
    for key, table in (
        ("requirement_set", "requirement_sets"),
        ("rule_pack", "rule_packs"),
        ("catalog", "catalogs"),
        ("analysis_profile", "analysis_profiles"),
    ):
        field = key + "_version_id"
        record = read_one(db, table, "id", project, ctx[field])["document"]
        destination[key] = {**record, field: fresh[field], "project_id": target}
    frame = destination["frame"]["frame_version_id"]
    destination["frame"] = {
        **read_one(db, "frames", "id", project, layout["frame_version_id"])["document"],
        "frame_version_id": frame,
    }
    destination["scene"] = {
        **layout,
        "project_id": target,
        "scene_revision_id": fresh["scene_revision_id"],
        "frame_version_id": frame,
        "parent_revision_id": None,
    }
    # A reviewed requirement is copied as design input only when every
    # referenced source is available independently in the destination.
    refs, sources = review_snapshot.references(
        [
            destination[k]
            for k in (
                "scene",
                "requirement_set",
                "rule_pack",
                "catalog",
                "analysis_profile",
            )
        ]
    )
    visible = {a["evidence_id"] for a in destination["evidence"]}
    if not refs <= visible or not sources <= set(public):
        unsupported()
    requirements = destination["requirement_set"]
    for key in ("previous_set_version_id", "review_ids", "reviewer_id", "reason"):
        requirements.pop(key, None)
    for item in requirements["requirements"]:
        item["supersedes_requirement_id"] = None
    if destination["analysis_profile"].get("specialist_source_version_ids"):
        unsupported()
    if any(item.get("mesh_asset_id") for item in destination["catalog"]["items"]):
        unsupported()
    return destination


def enqueue(db, p, actor, body):
    checked("CloneProject", body)
    if read_one(db, "projects", "project_id", p, p)["document"]["archived"]:
        raise Problem(409, "PROJECT_ARCHIVED", "프로젝트를 다시 연 뒤 복제하세요.")
    name = workspace.project_name(body["name"])
    cid = body["from_review_context_id"]
    if not db.execute(
        "SELECT 1 FROM branch_review_contexts WHERE project_id=%s AND context_id=%s",
        (p, cid),
    ).fetchone():
        raise Problem(422, "SAVED_CONTEXT_REQUIRED", "저장된 분기 판본을 선택하세요.")
    target, jid = str(uuid4()), str(uuid4())
    bundle_for(db, p, cid, name, target)
    insert_row(
        db,
        "jobs",
        dict(
            project_id=p,
            job_id=jid,
            kind="project_clone",
            status="queued",
            review_context_id=cid,
        ),
    )
    insert_row(
        db,
        "project_clone_inputs",
        dict(project_id=p, job_id=jid, actor=actor, name=name, target_id=target),
    )
    return job_view(db, p, jid)


def job_view(db, p, jid):
    row = read_one(db, "jobs", "job_id", p, jid)
    target = (
        read_one(db, "project_clone_inputs", "job_id", p, jid)["target_id"]
        if row["status"] == "succeeded"
        else None
    )
    return checked(
        "Job",
        dict(
            project_id=p,
            job_id=jid,
            type="project_clone",
            status=row["status"],
            review_context_id=row["review_context_id"],
            attempt=max(1, row["attempt"]),
            progress_stage=row["status"],
            result_type="project" if target else None,
            result_id=target,
            error_code=row["error_code"],
        ),
    )


def run_job(job):
    from .worker import finish

    p, jid = job["project_id"], job["job_id"]
    try:
        with connect() as db:
            source_project = db.execute(
                "SELECT document FROM projects WHERE project_id=%s FOR SHARE", (p,)
            ).fetchone()
            if source_project["document"]["archived"]:
                raise Problem(
                    409, "PROJECT_ARCHIVED", "프로젝트를 다시 연 뒤 복제하세요."
                )
            req = read_one(db, "project_clone_inputs", "job_id", p, jid)
            authorize(db, p, req["actor"], manage=True)
            bundle = bundle_for(
                db, p, job["review_context_id"], req["name"], req["target_id"]
            )
            if not finish(db, job, "succeeded"):
                return
            if not seed_bundle(db, bundle, members=[(req["actor"], "owner")]):
                raise Problem(
                    409, "PROJECT_ID_CONFLICT", "새 프로젝트 식별자 충돌입니다."
                )
    except Problem as exc:
        with connect() as db:
            finish(db, job, "failed", exc.code)
