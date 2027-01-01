"""Durable import requests, cancellable attempts and final lease fencing."""

import hashlib
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from psycopg.types.json import Jsonb

from .adapters import CURRENT_VERSIONS, DXF_INSTANCES, INSTANCE_READERS
from .parse_cache import ParseCache
from .source_objects import get_blob
from .store import Problem, checked, connect, digest, read_one

BUILDING_REVIEW_VERSION = 5
_parsed = ParseCache()
_logger = logging.getLogger(__name__)


def job_view(db, p, jid):
    # A retry can complete between two READ COMMITTED statements. Read the
    # import stage in the same snapshot as its attempt, status and result.
    row = db.execute(
        """SELECT j.*, i.stage, i.request, i.adapter_version, i.source_id
           FROM jobs j LEFT JOIN import_inputs i USING (project_id, job_id)
           WHERE j.project_id=%s AND j.job_id=%s""",
        (p, jid),
    ).fetchone()
    if not row:
        raise Problem(404, "RESOURCE_NOT_FOUND", "Resource not found in this project.")
    if row["kind"] == "project_clone":
        from .project_clones import job_view as clone_view
        return clone_view(db,p,jid)
    if row["kind"] == "fixed_export":
        from .fixed_exports import job_view as export_view
        return export_view(db,p,jid)
    if row["kind"] == "alternative_generation":
        from .generation_jobs import job_view as generation_view

        return generation_view(db, p, jid)
    if row["kind"] == "as_built_review":
        from .asbuilt_jobs import job_view as as_built_view

        return as_built_view(db, p, jid)
    if row["kind"] == "change_impact":
        from .impact_jobs import job_view as impact_view

        return impact_view(db, p, jid)
    if row["kind"] in ("spatial_check", "quantity", "physical_analysis"):
        from .spatial_jobs import job_view as spatial_view

        return spatial_view(db, p, jid)
    if row["kind"] == "scene_proposal":
        from .proposal_jobs import job_view as proposal_view

        return proposal_view(db, p, jid)
    if row["kind"] == "requirement_extraction":
        from .requirements_extractions import job_view as extraction_view

        return extraction_view(db, p, jid)
    return import_status(row, row if row["source_id"] is not None else None)


def import_status(row, details):
    p, jid = row["project_id"], row["job_id"]
    done = row["status"] == "succeeded" and details is not None
    return checked(
        "Job",
        {
            "project_id": p,
            "job_id": jid,
            "type": row["kind"],
            "status": row["status"],
            "review_context_id": row["review_context_id"],
            "attempt": max(1, row["attempt"]),
            "progress_stage": details["stage"] if details else row["status"],
            "result_type": "import_result" if done else None,
            "result_id": jid if done else None,
            "error_code": row["error_code"],
            "source_version_id": details["source_id"] if details else None,
            "calibration_version_id": details["request"]["calibration_version_id"]
            if details
            else None,
            "mapping_profile_id": details["request"]["mapping_profile_id"] if details else None,
            **({"adapter_version": details["adapter_version"]} if details else {}),
        },
    )


def enqueue(db, p, body):
    checked("ImportRequest", body)
    sid = body["source_version_id"]
    source = read_one(db, "source_versions", "id", p, sid)["document"]
    from .source_objects import policy

    if not source["synthetic"] and policy(db, p) == "synthetic_only":
        raise Problem(403, "SOURCE_POLICY_DENIED", "This project only accepts synthetic sources.")
    version = CURRENT_VERSIONS.get(source["kind"])
    if "cad_mode" in body:
        if source["kind"] != "dxf" or body["cad_mode"] != "instances":
            raise Problem(422, "INVALID_CAD_MODE", "Select a converted DXF for instance import.")
        version = DXF_INSTANCES
    if bundle_id := body.get("cad_bundle_id"):
        from .cad_store import require_bundle_member

        if version not in INSTANCE_READERS:
            raise Problem(422, "INVALID_CAD_MODE", "Drawing bundles require instance import.")
        require_bundle_member(db, p, bundle_id, sid)
    if version is None:
        raise Problem(422, "UNSUPPORTED_FORMAT", "Select an uploaded drawing, PDF or image.")
    branch = read_one(db, "branches", "branch_id", p, "branch_main")
    cid = body["calibration_version_id"]
    mid = body["mapping_profile_id"]
    if source["kind"] == "csv" and (cid or mid):
        raise Problem(422, "NON_SPATIAL_SOURCE", "CSV rows do not use spatial calibration or mapping.")
    if cid:
        cal = read_one(db, "calibrations", "id", p, cid)["document"]
        frame = read_one(db, "scenes", "scene_revision_id", p, branch["head_revision_id"])[
            "frame_version_id"
        ]
        if (
            cal["source_version_id"] != sid
            or cal["frame_version_id"] != frame
            or cal["status"] != "confirmed"
        ):
            raise Problem(422, "FRAME_MISMATCH", "Calibration must match this source and frame.")
    if mid:
        mapping = read_one(db, "mapping_profiles", "id", p, mid)["document"]
        if mapping["source_kind"] != source["kind"] or mapping.get("source_version_id", sid) != sid:
            raise Problem(422, "INVALID_MAPPING", "Mapping must match this source and format.")
        if source["kind"] == "dxf" and version not in INSTANCE_READERS:
            from .cad_review import CAD_CLASSES

            if mapping.get("cad_schedule_rows") or mapping.get("height_zone_decisions") or any(
                v.get("cad_selector") or v.get("catalog_item_id") or v["target_field"] in CAD_CLASSES | {"building"}
                for v in mapping["entries"]
            ):
                raise Problem(422, "INVALID_CAD_MODE", "Use the instance adapter for this CAD mapping.")
    identity = {"adapter_version": version, "input": body}
    if source["kind"] == "dxf":
        from .cad_units import declarations

        # Preserve the parser version and immutable CAD definitions. Only the
        # building projection changed, so unrelated requests can reuse their jobs.
        building_review = mid and any(e["target_field"] == "building" for e in mapping["entries"])
        identity.update(
            review_version=BUILDING_REVIEW_VERSION if building_review else 2,
            conversion_units=declarations(db, p, [sid]),
        )
    fingerprint = digest(identity)
    existing = db.execute(
        "SELECT job_id FROM import_inputs WHERE project_id=%s AND fingerprint=%s", (p, fingerprint)
    ).fetchone()
    if existing:
        return job_view(db, p, existing["job_id"])
    jid = str(uuid4())
    db.execute(
        "INSERT INTO jobs(project_id,job_id,kind,status,review_context_id) VALUES (%s,%s,'source_import','queued',%s)",
        (p, jid, branch["active_review_context_id"]),
    )
    db.execute(
        """INSERT INTO import_inputs(project_id,job_id,source_id,request,fingerprint,adapter_version)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        (p, jid, sid, Jsonb(body), fingerprint, version),
    )
    return job_view(db, p, jid)


def transition(db, p, jid, body, action):
    if action == "cancel":
        checked("CancelRequest", body)
    row = db.execute(
        """SELECT * FROM jobs WHERE project_id=%s AND job_id=%s
           AND kind IN ('source_import','spatial_check','quantity','physical_analysis','scene_proposal','requirement_extraction','change_impact','as_built_review','alternative_generation','fixed_export') FOR UPDATE""",
        (p, jid),
    ).fetchone()
    if not row:
        raise Problem(404, "RESOURCE_NOT_FOUND", "No cancellable or retryable job with this ID.")
    if row["kind"] in ("scene_proposal", "requirement_extraction") and action == "retry":
        raise Problem(409, "AI_NEW_RUN_REQUIRED", "Review transmission and accounting, then start a new run.")
    if row["kind"]=="fixed_export" and action=="retry":
        from .fixed_exports import run_access
        owner=read_one(db,"export_runs","id",p,jid)["actor"]
        run_access(db,p,owner,jid)
    allowed = {"cancel": {"queued", "running"}, "retry": {"cancelled", "failed"}}
    if row["status"] not in allowed[action]:
        raise Problem(409, "JOB_STATE_CONFLICT", "Refresh the current job state.")
    if row["kind"] == "alternative_generation" and action == "retry":
        from .generation_inputs import authorize_read, authorize_run

        authorize_read(db,p,jid)
        authorize_run(db, p, read_one(db, "generation_runs", "id", p, jid))
    if row["kind"] in ("physical_analysis","spatial_check","quantity") and action == "retry":
        from .spatial_jobs import authorize_run, engine_version

        run = read_one(db, "spatial_runs", "id", p, jid)
        authorize_run(db, p, run["actor"], run["context_id"], run["baseline_id"])
        if run["fingerprint"]["engine_version"] != engine_version(db, run["analyzer_key"], cad=run["fingerprint"]["schema_version"] == "1.1"):
            raise Problem(409, "ENGINE_VERSION_CHANGED", "Start a new analysis with the installed engine.")
    if row["kind"] == "as_built_review" and action == "retry":
        from .asbuilt_jobs import authorize_run

        authorize_run(db, p, read_one(db, "as_built_runs", "id", p, jid))
    if row["kind"] == "change_impact" and action == "retry":
        from . import impact_jobs, impact_pins

        run = read_one(db, "change_impact_runs", "id", p, jid)
        impact_pins.authorize(db, p, run["actor"], run["pins"])
        if run["fingerprint"]["engine_version"] != impact_jobs.VERSION:
            raise Problem(409, "ENGINE_VERSION_CHANGED", "Start a new comparison.")
    state = "cancelled" if action == "cancel" else "queued"
    db.execute(
        "UPDATE jobs SET status=%s,lease_token=NULL,lease_until=NULL,error_code=NULL WHERE project_id=%s AND job_id=%s",
        (state, p, jid),
    )
    if row["kind"] != "source_import":
        if row["kind"] == "alternative_generation" and action == "cancel":
            from .generation_jobs import job_view as generation_view

            return generation_view(db, p, jid, cancelled=True)
        return job_view(db, p, jid)
    if action == "cancel":
        db.execute(
            "UPDATE import_attempts SET state='cancelled',finished_at=clock_timestamp(),reason=%s WHERE project_id=%s AND job_id=%s AND state='running'",
            (body["reason"][:500], p, jid),
        )
    db.execute(
        "UPDATE import_inputs SET stage=%s WHERE project_id=%s AND job_id=%s", (state, p, jid)
    )
    return job_view(db, p, jid)


def mark_claim(db, job):
    args = (job["project_id"], job["job_id"])
    db.execute(
        "UPDATE import_attempts SET state='expired',finished_at=clock_timestamp() WHERE project_id=%s AND job_id=%s AND state='running'",
        args,
    )
    db.execute(
        "INSERT INTO import_attempts(project_id,job_id,attempt,state) VALUES (%s,%s,%s,'running')",
        (*args, job["attempt"]),
    )
    db.execute("UPDATE import_inputs SET stage='reading' WHERE project_id=%s AND job_id=%s", args)


class LeaseLost(Exception):
    pass


def heartbeat(job, stage):
    p, jid = job["project_id"], job["job_id"]
    with connect() as db:
        renewed = db.execute(
            """UPDATE jobs SET lease_until=clock_timestamp()+interval '60 seconds'
             WHERE project_id=%s AND job_id=%s AND status='running' AND lease_token=%s AND lease_until>clock_timestamp()""",
            (p, jid, job["lease_token"]),
        ).rowcount
        if not renewed:
            raise LeaseLost()
        db.execute(
            "UPDATE import_inputs SET stage=%s WHERE project_id=%s AND job_id=%s", (stage, p, jid)
        )


def complete(db, job, parsed=None, error=None):
    from .import_review import publish
    from .worker import finish

    p, jid = job["project_id"], job["job_id"]
    if parsed is not None:
        publish(db, job, parsed)
        # Serialize the final policy check with owner updates after parsing and staging.
        excluded = db.execute(
            """SELECT p.document->>'data_policy'='synthetic_only'
                      AND s.document->>'synthetic'='false' AS denied
               FROM projects p JOIN import_inputs i USING(project_id)
               JOIN source_versions s ON s.project_id=i.project_id AND s.id=i.source_id
               WHERE p.project_id=%s AND i.job_id=%s FOR SHARE OF p""",
            (p, jid),
        ).fetchone()
        if excluded["denied"]:
            raise Problem(403, "SOURCE_POLICY_DENIED", "The project policy changed during parsing.")
    state = "failed" if error else "succeeded"
    if not finish(db, job, state, error):
        raise LeaseLost()  # roll back result, evidence, candidates and attempt together
    db.execute(
        "UPDATE import_inputs SET stage=%s WHERE project_id=%s AND job_id=%s",
        ("failed" if error else "review", p, jid),
    )
    db.execute(
        "UPDATE import_attempts SET state=%s,reason=%s,finished_at=clock_timestamp() WHERE project_id=%s AND job_id=%s AND attempt=%s",
        (state, error, p, jid, job["attempt"]),
    )


def parse_isolated(job, kind, data, version, *, definitions=None):
    with TemporaryDirectory() as directory:
        src = Path(directory) / "source"
        out = Path(directory) / "parsed.json"
        src.write_bytes(data)
        if definitions is not None:
            (src.parent / "definitions.json").write_text(
                json.dumps(definitions), "utf8"
            )
        # Parser children have no database or object-store credentials.
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            in {
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "TMP",
                "TEMP",
                "LANG",
                "LD_LIBRARY_PATH",
                "PYTHONPATH",
                "TESSDATA_PREFIX",
            }
        }
        env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", PYTHONIOENCODING="utf-8")
        # ezdxf resolves a config/cache home even for read-only parsing, including on Windows.
        env["HOME"] = env["USERPROFILE"] = directory
        proc = subprocess.Popen(
            [
                sys.executable, "-m", "services.backend.app.parse_file", kind,
                str(src), str(out), str(version),
            ],
            env=env,
            start_new_session=os.name == "posix",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        started = time.monotonic()
        try:
            while True:
                try:
                    proc.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    if job is not None:
                        heartbeat(job, "parsing")
                    if time.monotonic() - started > 240:
                        raise ValueError("PARSER_TIMEOUT")
            if not out.exists() or out.stat().st_size > 96 * 1024 * 1024:
                raise ValueError("PARSER_RESOURCE_LIMIT")
            result = json.loads(out.read_text("utf8"))
            if proc.returncode or "error" in result:
                raise ValueError(result.get("error", "PARSER_FAILED"))
            return result
        finally:
            if proc.poll() is None:
                if os.name == "posix":
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    proc.kill()
                proc.wait()


def run(job):
    try:
        p, jid = job["project_id"], job["job_id"]
        with connect() as db:
            inp = read_one(db, "import_inputs", "job_id", p, jid)
            src = read_one(db, "source_versions", "id", p, inp["source_id"])["document"]
        data = get_blob(src["storage_key"])
        if hashlib.sha256(data).hexdigest() != src["sha256"]:
            raise ValueError("STORAGE_INTEGRITY")
        heartbeat(job, "parsing")
        version = inp["adapter_version"]
        key = (p, inp["source_id"], src["kind"], src["sha256"], version)
        started = time.monotonic()
        staged = None
        result, reason = _parsed.read(key) if src["kind"] == "dxf" else (None, "ineligible")
        if result is None:
            result = parse_isolated(job, src["kind"], data, version)
            if src["kind"] == "dxf":
                staged = _parsed.stage(key, result)
                if staged is None:
                    reason = "oversize"
        _logger.info(
            "import_read job=%s attempt=%d adapter=%s cache=%s ms=%.3f",
            jid, job["attempt"], version, reason, (time.monotonic() - started) * 1000,
        )
        heartbeat(job, "publishing")
        with connect() as db:
            complete(db, job, result)
        # Do not reuse uncommitted, expired, cancelled or failed attempts.
        _parsed.publish(key, staged)
    except LeaseLost:
        return
    except Exception as exc:  # noqa: BLE001 -- one parser/storage failure must not stop the worker
        code = (
            exc.code
            if isinstance(exc, Problem)
            else str(exc)
            if isinstance(exc, ValueError)
            else ""
        )
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,64}", code):
            code = "PARSER_FAILED"
        try:
            with connect() as db:
                complete(db, job, error=code)
        except LeaseLost:
            return
