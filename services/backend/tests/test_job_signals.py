"""Commit visibility, lost wakeups and bounded per-job waits in an isolated schema."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

from services.backend.app import worker
from services.backend.app.store import connect

ROOT = "/api/v1/projects/project_demo"


def enqueue(client, db, jid):
    context = client.get(ROOT + "/branches/branch_main").json()["active_review_context_id"]
    db.execute(
        """INSERT INTO jobs(project_id,job_id,kind,status,review_context_id)
        VALUES('project_demo',%s,'verify_snapshot','queued',%s)""",
        (jid, context),
    )


def test_wakeup_only_after_commit_and_idle_recovery(client):
    with connect() as listener, connect() as tx:
        listener.autocommit = True
        listener.execute("LISTEN studio_job_ready")
        enqueue(client, tx, str(uuid4()))
        tx.rollback()
        jid = str(uuid4())
        enqueue(client, tx, jid)
        assert not list(listener.notifies(timeout=0.05))
        tx.commit()
        assert next(listener.notifies(timeout=1, stop_after=1), None)
    # Lost signal, e.g. worker starts after submission. Always claim before sleeping.
    assert worker.run_one()
    assert client.get(ROOT + "/jobs/" + jid).json()["status"] == "succeeded"


def test_wait_is_bounded_and_rechecks_requested_job(client, monkeypatch):
    from services.backend.app import sources_api

    jid, other = str(uuid4()), str(uuid4())
    with connect() as db:
        enqueue(client, db, jid)
        enqueue(client, db, other)
    url = ROOT + "/jobs/" + jid
    for ms in (-1, 3001):
        assert client.get(url, params={"wait_ms": ms}).status_code == 422
    assert client.get(url, params={"wait_ms": 20}).json()["status"] == "queued"
    ready = Event()
    wait = sources_api.wait_for_completion

    def observe(*args):
        ready.set()
        return wait(*args)

    monkeypatch.setattr(sources_api, "wait_for_completion", observe)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(client.get, url, params={"wait_ms": 3000})
        assert ready.wait(timeout=2)
        with connect() as db:
            db.execute("UPDATE jobs SET status='cancelled' WHERE job_id=%s", (other,))
        assert not pending.done()
        assert worker.run_one()
        result = pending.result(timeout=2).json()
        assert result["job_id"] == jid and result["status"] == "succeeded"


def test_access_can_change_while_waiting(client, monkeypatch):
    from services.backend.app import sources_api

    jid = str(uuid4())
    with connect() as db:
        enqueue(client, db, jid)

    def lose_access(listener, wait_ms):
        # The first authorization must no longer hold its FOR SHARE lock.
        with connect() as other:
            other.execute("SET LOCAL lock_timeout = '500ms'")
            other.execute(
                "DELETE FROM memberships WHERE project_id='project_demo' AND user_id='local-editor'"
            )

    monkeypatch.setattr(sources_api, "wait_for_completion", lose_access)
    response = client.get(ROOT + "/jobs/" + jid, params={"wait_ms": 1000})
    assert response.status_code == 403


def test_busy_wait_pool_does_not_block_or_skip_access(client, monkeypatch):
    from threading import BoundedSemaphore

    from services.backend.app import sources_api

    jid = str(uuid4())
    with connect() as db:
        enqueue(client, db, jid)
    monkeypatch.setattr(sources_api, "_wait_slots", BoundedSemaphore(0))

    def unexpected_wait(*args):
        raise AssertionError("Busy wait pool should return the current status immediately")

    monkeypatch.setattr(sources_api, "wait_for_completion", unexpected_wait)
    url = ROOT + "/jobs/" + jid
    assert client.get(url, params={"wait_ms": 1000}).json()["status"] == "queued"
    assert client.get(url.replace("project_demo", "other"), params={"wait_ms": 1000}).status_code == 403
