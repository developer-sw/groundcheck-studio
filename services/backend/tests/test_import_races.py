"""Import status and publication at cancellation and transaction boundaries."""

from unittest.mock import Mock

import pytest

from services.backend.app import import_jobs, import_review, worker
from services.backend.app.store import connect
from services.backend.tests.test_import_flow import new_project, start
from services.backend.tests.test_parse_cache import source
from services.backend.tests.test_projects import write


def test_status_does_not_mix_attempts_during_retry(client, monkeypatch):
    project = new_project(client)
    jid = start(client, project, source(client, project))
    path = project + "/jobs/" + jid
    with connect() as db:
        first = worker.claim(db)
    before = client.get(path).json()
    assert (before["attempt"], before["progress_stage"]) == (1, "reading")

    with connect() as reader:
        execute = reader.execute

        def execute_then_retry(*args, **kwargs):
            # The first SELECT has its snapshot. Commit the replacement attempt
            # on separate connections before this reader can issue another one.
            cursor = execute(*args, **kwargs)
            monkeypatch.setattr(reader, "execute", execute)
            assert (
                write(
                    client, "POST", path + "/cancel", {"reason": "review"}
                ).status_code
                == 200
            )
            assert write(client, "POST", path + "/retry", None).status_code == 200
            assert worker.run_one()
            return cursor

        monkeypatch.setattr(reader, "execute", execute_then_retry)
        observed = import_jobs.job_view(reader, first["project_id"], jid)

    after = client.get(path).json()
    assert (after["attempt"], after["progress_stage"]) == (2, "review")
    fields = ("status", "attempt", "progress_stage", "result_id")
    assert observed in (before, after), tuple(observed[key] for key in fields)


@pytest.mark.parametrize("interruption", ["cancel", "rollback"])
def test_staged_import_is_private_until_commit(client, monkeypatch, interruption):
    project = new_project(client)
    sid = source(client, project)
    jid = start(client, project, sid)
    path = project + "/jobs/" + jid
    cache = import_jobs._parsed
    post = Mock(wraps=cache.publish)
    monkeypatch.setattr(cache, "publish", post)

    def counts(db):
        return db.execute(
            """SELECT (SELECT count(*) FROM import_results WHERE id=%s) AS results,
                      (SELECT count(*) FROM import_candidates WHERE result_id=%s) AS candidates,
                      (SELECT count(*) FROM evidence WHERE source_version_id=%s) AS anchors,
                      (SELECT count(*) FROM activity_events WHERE resource_id=%s
                       AND event_type='job.succeeded') AS successes""",
            (jid, jid, sid, jid),
        ).fetchone()

    staged = []
    empty = {"results": 0, "candidates": 0, "anchors": 0, "successes": 0}
    target = import_review if interruption == "cancel" else import_jobs
    name = "publish" if interruption == "cancel" else "complete"
    original = getattr(target, name)

    def interrupt(db, job, parsed=None, **kwargs):
        original(db, job, parsed, **kwargs)
        if parsed is None:  # the worker recording the failed attempt
            return
        staged.append(counts(db))
        with connect() as observer:
            staged.append(counts(observer))
        if interruption == "cancel":
            assert (
                write(client, "POST", path + "/cancel", {"reason": "stop"}).status_code
                == 200
            )
        else:
            db.execute("SELECT 1/0")  # abort after the fenced UPDATE, before COMMIT

    with monkeypatch.context() as patch:
        patch.setattr(target, name, interrupt)
        assert worker.run_one()

    assert staged == [
        {"results": 1, "candidates": 1, "anchors": 1, "successes": 0},
        empty,
    ]
    status = client.get(path).json()
    assert status["status"] == ("cancelled" if interruption == "cancel" else "failed")
    assert status["result_id"] is None
    post.assert_not_called()
    with connect() as db:
        assert counts(db) == empty
    assert write(client, "POST", path + "/retry", None).status_code == 200
    assert worker.run_one()
    post.assert_called_once()
    assert cache.read(post.call_args.args[0])[1] == "hit"
    with connect() as db:
        assert counts(db) == {
            "results": 1,
            "candidates": 1,
            "anchors": 1,
            "successes": 1,
        }
    status = client.get(path).json()
    assert (status["status"], status["attempt"], status["result_id"]) == (
        "succeeded",
        2,
        jid,
    )
