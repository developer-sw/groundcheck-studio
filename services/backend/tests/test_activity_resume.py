"""Durable cursors must not observe notifications for uncommitted child jobs."""

from uuid import uuid4

from services.backend.app.store import connect
from services.backend.tests.test_projects import DEMO


def test_cancel_resume_across_child_rollback_and_next_commit(client):
    project = "project_demo"
    context = client.get(DEMO + "/branches/branch_main").json()["active_review_context_id"]

    def enqueue(db):
        job = str(uuid4())
        db.execute(
            """INSERT INTO jobs(project_id,job_id,kind,status,review_context_id)
               VALUES(%s,%s,'verify_snapshot','queued',%s)""",
            (project, job, context),
        )
        return job

    def page(**params):
        response = client.get(DEMO + "/events", params={"limit": 1, **params})
        assert response.status_code == 200
        return response.json()

    with connect() as db:
        initial = enqueue(db)
    with connect() as pending:
        rolled_back = enqueue(pending)
        with connect() as independent:
            independent.execute("SET LOCAL lock_timeout='500ms'")
            independent.execute(
                "UPDATE jobs SET status='cancelled' WHERE project_id=%s AND job_id=%s",
                (project, initial),
            )
        first = page()
        assert first["items"][0]["type"] == "job.queued"
        second = page(cursor=first["next_cursor"])
        assert second["items"][0]["resource_id"] == initial
        assert second["items"][0]["type"] == "job.cancelled"
        assert second["next_cursor"] is None
        cursor = second["items"][0]["sequence"]
        pending.rollback()

    assert page(cursor=cursor) == {"items": [], "next_cursor": None}
    with connect() as db:
        successor = enqueue(db)
    resumed = page(cursor=cursor)
    assert [(e["sequence"], e["resource_id"]) for e in resumed["items"]] == [
        (cursor + 1, successor)
    ]
    assert resumed["next_cursor"] is None
    with connect() as db:
        assert not db.execute(
            "SELECT 1 FROM activity_events WHERE project_id=%s AND resource_id=%s",
            (project, rolled_back),
        ).fetchone()
    ahead = client.get(
        DEMO + "/events/stream", headers={"Last-Event-ID": str(cursor + 2)}
    )
    assert ahead.status_code == 409
    assert ahead.json()["code"] == "EVENT_CURSOR_AHEAD"
