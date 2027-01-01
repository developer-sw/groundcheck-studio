"""A notification can be early, absent or interrupted. The job row is authoritative."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Event
from uuid import uuid4

import psycopg
from psycopg import sql

from services.backend.app import sources_api, worker
from services.backend.app.store import connect
from services.backend.tests.test_job_signals import ROOT, enqueue


def done_channel(jid):
    key = hashlib.sha256(f"project_demo/{jid}".encode()).hexdigest()[:40]
    return "studio_done_" + key


def test_rolled_back_completion_keeps_lease_and_sends_no_signal(client):
    jid = str(uuid4())
    with connect() as tx, connect() as listener:
        enqueue(client, tx, jid)
        job = worker.claim(tx)
        tx.commit()
        listener.autocommit = True
        channel = done_channel(jid)
        listener.execute(sql.SQL("LISTEN {}").format(sql.Identifier(channel)))

        assert worker.finish(tx, job, "succeeded") == 1
        assert client.get(ROOT + "/jobs/" + jid).json()["status"] == "running"
        tx.rollback()
        assert not list(listener.notifies(timeout=0.05))
        assert worker.finish(tx, job, "succeeded") == 1
        tx.commit()
        notice = next(listener.notifies(timeout=1, stop_after=1))
        assert (notice.channel, notice.payload, notice.pid) == (channel, "", tx.info.backend_pid)
        assert client.get(ROOT + "/jobs/" + jid).json()["status"] == "succeeded"


def test_early_hint_and_missed_completion_both_read_current_status(client, monkeypatch):
    jid = str(uuid4())
    with connect() as db:
        enqueue(client, db, jid)
    url = ROOT + "/jobs/" + jid
    wait = sources_api.wait_for_completion

    def early(listener, wait_ms):
        with connect() as sender:
            sender.execute("SELECT pg_notify(%s, '')", (done_channel(jid),))
        wait(listener, wait_ms)

    def missed(listener, wait_ms):
        listener.execute("UNLISTEN *")
        listener.commit()
        assert worker.run_one()
        wait(listener, wait_ms)

    monkeypatch.setattr(sources_api, "wait_for_completion", early)
    queued = client.get(url, params={"wait_ms": 1000}).json()
    assert queued["status"] == "queued" and queued["result_id"] is None
    monkeypatch.setattr(sources_api, "wait_for_completion", missed)
    done = client.get(url, params={"wait_ms": 10}).json()
    assert done["job_id"] == jid and done["status"] == "succeeded"


def test_saturated_wait_returns_immediately_and_failed_listener_frees_slot(client, monkeypatch):
    jid = str(uuid4())
    with connect() as db:
        enqueue(client, db, jid)
    url = ROOT + "/jobs/" + jid
    entered, resume = Event(), Event()
    monkeypatch.setattr(sources_api, "_wait_slots", BoundedSemaphore(1))

    def broken(listener, wait_ms):
        entered.set()
        assert resume.wait(timeout=5)
        raise psycopg.OperationalError("interrupted listener")

    monkeypatch.setattr(sources_api, "wait_for_completion", broken)
    with ThreadPoolExecutor(1) as pool:
        held = pool.submit(client.get, url, params={"wait_ms": 3000})
        try:
            assert entered.wait(timeout=2)
            assert client.get(url, params={"wait_ms": 3000}).json()["status"] == "queued"
            assert not held.done()
        finally:
            resume.set()
        failed = held.result(timeout=2)
        assert failed.status_code == 503 and failed.json()["retryable"]

    def recovered(listener, wait_ms):
        assert worker.run_one()

    monkeypatch.setattr(sources_api, "wait_for_completion", recovered)
    result = client.get(url, params={"wait_ms": 1000}).json()
    assert result["job_id"] == jid and result["status"] == "succeeded"
