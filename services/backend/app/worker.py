"""Verify the pinned, committed snapshot in a leased job. No spatial analyses are run."""

import logging
import time
from uuid import uuid4

from .store import Problem, connect, read_one, scene

LOG = logging.getLogger(__name__)


def claim(db):
    return db.execute(
        """
        WITH candidate AS (
            SELECT project_id,job_id FROM jobs WHERE kind='verify_snapshot' AND
                (status='queued' OR (status='running' AND lease_until <= now()))
            ORDER BY attempt,job_id FOR UPDATE SKIP LOCKED LIMIT 1
        )
        UPDATE jobs j SET status='running',attempt=j.attempt+1,lease_token=%s,lease_until=now()+interval '60 seconds'
          FROM candidate c WHERE j.project_id=c.project_id AND j.job_id=c.job_id RETURNING j.*
    """,
        (uuid4(),),
    ).fetchone()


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


if __name__ == "__main__":
    import psycopg

    logging.basicConfig(level=logging.INFO)
    LOG.info("Listening for verify_snapshot jobs")
    while True:
        try:
            if not run_one():
                time.sleep(2)
        except psycopg.OperationalError:
            LOG.warning("Database unavailable; retrying")
            time.sleep(3)
