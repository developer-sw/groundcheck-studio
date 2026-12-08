from uuid import uuid4

from services.backend.app import worker
from services.backend.app.store import connect
from services.backend.tests.test_projects import DEMO, PROJECTS, write


def test_clone_preserves_design_and_isolates_members_with_ordered_job_history(client):
    branch = client.get(DEMO + "/branches/branch_main").json()
    doc = {
        "name": "별도 검토",
        "from_review_context_id": branch["active_review_context_id"],
    }
    assert write(client, "POST", DEMO + "/clones", doc).status_code == 403
    with connect() as db:
        db.execute(
            "UPDATE memberships SET role='owner' WHERE project_id='project_demo' AND user_id='local-editor'"
        )
    key = str(uuid4())
    start = write(client, "POST", DEMO + "/clones", doc, key=key)
    assert start.status_code == 202, start.text
    assert write(client, "POST", DEMO + "/clones", doc, key=key).json() == start.json()
    jid = start.json()["job_id"]
    assert worker.run_one()
    done = client.get(DEMO + "/jobs/" + jid).json()
    assert done["status"] == "succeeded", done
    cloned = PROJECTS + "/" + done["result_id"]
    head = client.get(cloned + "/branches/branch_main").json()
    assert head["active_review_context_id"] != branch["active_review_context_id"]
    assert (
        client.get(cloned + "/scenes/" + head["head_revision_id"]).json()["entities"]
        == client.get(DEMO + "/scenes/" + branch["head_revision_id"]).json()["entities"]
    )
    assert client.get(cloned + "/members").json()["items"] == [
        {"user_id": "local-editor", "role": "owner"}
    ]
    assert (
        client.get(
            cloned + "/events", headers={"Authorization": "Bearer local-viewer"}
        ).status_code
        == 403
    )
    assert not client.get(DEMO + "/jobs").json()["items"]
    assert client.get(DEMO + "/jobs?scope=all").json()["items"] == [done]
    events = client.get(DEMO + "/events?limit=2").json()
    rest = client.get(
        DEMO + "/events", params={"cursor": events["next_cursor"]}
    ).json()["items"]
    history = events["items"] + rest
    assert [e["type"] for e in history] == [
        "job.queued",
        "job.running",
        "job.succeeded",
    ]
    assert {e["resource_id"] for e in history} == {jid}
    assert client.get(DEMO + "/events?cursor=-1").status_code == 422
    assert (
        client.get(
            DEMO + "/events/stream", headers={"Last-Event-ID": "100"}
        ).status_code
        == 409
    )


def test_revoked_clone_owner_cannot_publish(client):
    with connect() as db:
        db.execute(
            "UPDATE memberships SET role='owner' WHERE project_id='project_demo' AND user_id='local-editor'"
        )
    b = client.get(DEMO + "/branches/branch_main").json()
    j = write(
        client,
        "POST",
        DEMO + "/clones",
        {"name": "검토 분리", "from_review_context_id": b["active_review_context_id"]},
    ).json()
    with connect() as db:
        db.execute(
            "UPDATE memberships SET role='editor' WHERE project_id='project_demo' AND user_id='local-editor'"
        )
    assert worker.run_one()
    result = client.get(DEMO + "/jobs/" + j["job_id"]).json()
    assert result["status"] == "failed" and result["error_code"] == "FORBIDDEN"
    assert len(client.get(PROJECTS).json()["items"]) == 1
