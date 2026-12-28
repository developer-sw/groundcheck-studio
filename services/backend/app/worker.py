"""Run leased snapshot verification, source imports and requirement extractions."""

import logging
import time
from uuid import uuid4

from . import import_jobs
from .store import Problem, connect, read_one, scene

LOG = logging.getLogger(__name__)


def claim(db):
    # The previous process may already have sent a live provider request. Mark
    # an expired extraction failed so a retry is explicit and has a new run ID.
    db.execute(
        """UPDATE jobs SET status='failed',
               error_code=CASE kind WHEN 'scene_proposal' THEN 'PROPOSAL_INTERRUPTED' ELSE 'EXTRACTION_INTERRUPTED' END,
               lease_until=NULL,lease_token=NULL
           WHERE kind IN ('requirement_extraction','scene_proposal')
             AND status='running' AND lease_until<=clock_timestamp()"""
    )
    job = db.execute(
        """
        WITH candidate AS (
            SELECT project_id,job_id FROM jobs WHERE kind IN ('verify_snapshot','source_import','requirement_extraction','scene_proposal','spatial_check','quantity','physical_analysis','change_impact','as_built_review','alternative_generation','fixed_export','project_clone') AND
                (status='queued' OR (status='running' AND lease_until <= clock_timestamp()))
            ORDER BY attempt,job_id FOR UPDATE SKIP LOCKED LIMIT 1
        )
        UPDATE jobs j SET status='running',attempt=j.attempt+1,lease_token=%s,lease_until=clock_timestamp()+interval '60 seconds'
          FROM candidate c WHERE j.project_id=c.project_id AND j.job_id=c.job_id RETURNING j.*
    """,
        (uuid4(),),
    ).fetchone()
    if job and job["kind"] == "source_import":
        import_jobs.mark_claim(db, job)
    return job


def finish(db, job, status, error=None):
    return db.execute(
        """UPDATE jobs SET status=%s,error_code=%s,lease_until=NULL,lease_token=NULL
        WHERE project_id=%s AND job_id=%s AND status='running' AND lease_token=%s
          AND lease_until > clock_timestamp()""",
        (status, error, job["project_id"], job["job_id"], job["lease_token"]),
    ).rowcount


def run_one():
    with connect() as db:
        job = claim(db)
    if not job:
        return False
    if job["kind"] == "project_clone":
        from .project_clones import run_job
        run_job(job)
        return True
    if job["kind"] == "fixed_export":
        from .fixed_exports import run_job
        run_job(job)
        return True
    if job["kind"] == "source_import":
        import_jobs.run(job)
        return True
    if job["kind"] == "alternative_generation":
        from .generation_jobs import run_job

        run_job(job)
        return True
    if job["kind"] in ("spatial_check", "quantity", "physical_analysis"):
        from .spatial_jobs import run_job

        run_job(job)
        return True
    if job["kind"] == "requirement_extraction":
        from .requirements_extractions import run_job

        run_job(job)
        return True
    if job["kind"] == "as_built_review":
        from .asbuilt_jobs import run_job

        run_job(job)
        return True
    if job["kind"] == "change_impact":
        from .impact_jobs import run_job

        run_job(job)
        return True
    if job["kind"] == "scene_proposal":
        from .proposal_jobs import run_job

        run_job(job)
        return True
    with connect() as db:
        context = read_one(
            db, "contexts", "review_context_id", job["project_id"], job["review_context_id"]
        )
        try:
            scene(db, job["project_id"], context["scene_revision_id"])
        except Problem as error:
            finish(db, job, "failed", error.code)
        else:
            finish(db, job, "succeeded")
    return True


def serve(listener):
    # Register before checking the queue, including after a worker restart.
    # Notifications are only hints. Recheck leases even if no signal arrives.
    listener.autocommit = True
    listener.execute("LISTEN studio_job_ready")
    while True:
        if not run_one():
            list(listener.notifies(timeout=2, stop_after=1))


if __name__ == "__main__":
    import psycopg

    logging.basicConfig(level=logging.INFO)
    LOG.info("Listening for snapshot and source import jobs")
    while True:
        try:
            with connect() as listener:
                serve(listener)
        except psycopg.OperationalError:
            LOG.warning("Database unavailable; retrying")
            time.sleep(3)
