from datetime import UTC, datetime
from uuid import uuid4

from psycopg.errors import ObjectNotInPrerequisiteState
import pytest

from services.backend.app import benchmark
from services.backend.app.store import connect, digest
from services.backend.tests.test_projects import CREATE, DEMO, PROJECTS, write

PATH = DEMO + "/benchmarks"


def plan(**edits):
    return (
        dict(
            pair_id=str(uuid4()),
            period=1,
            participant="tester-1",
            cohort="automation",
            sequence="west_studio",
            tools="benchmark test",
            skill="fixture author",
        )
        | edits
    )


def test_trials_seal_inputs_permissions_timing_and_cross_over(client):
    setup = plan()
    r = write(client, "POST", PATH, setup)
    assert r.status_code == 201, r.text
    run = r.json()
    url = PATH + "/" + run["run_id"]
    assert run["protocol"]["dataset"] == "west" and run["plan"]["method"] == "studio"
    source = client.get(url + "/files/plan.dxf")
    from hashlib import sha256

    assert sha256(source.content).hexdigest() == next(
        f["sha256"] for f in run["protocol"]["files"] if f["name"] == "plan.dxf"
    )
    assert client.get(url + "/files/scoring-key.json").status_code == 404
    assert (
        client.get(
            url + "/raw", headers={"Authorization": "Bearer local-viewer"}
        ).status_code
        == 403
    )
    assert write(client, "POST", PATH, setup, actor="local-viewer").status_code == 403
    assert write(client, "POST", PATH, setup).status_code == 409
    assert write(client, "POST", PATH, {**setup, "period": 2}).status_code == 422
    new = write(client, "POST", PROJECTS, CREATE).json()
    assert (
        client.get(
            PROJECTS + "/" + new["project_id"] + "/benchmarks/" + run["run_id"]
        ).status_code
        == 404
    )
    assert (
        write(
            client, "POST", url + "/finish", dict(status="completed", reason="")
        ).status_code
        == 422
    )
    # An early interrupted attempt survives a later correct answer.
    stamp = datetime.now(UTC).isoformat()
    obs = dict(
        task="A",
        status="interrupted",
        started_at=stamp,
        ended_at=stamp,
        phase_ms={k: None for k in benchmark.PHASES},
        actions=None,
        transport_calls=0,
        ai_mode="none",
        ai_job_ids=[],
        answers=[],
        report="",
        note="source unavailable",
    )
    assert (
        write(
            client,
            "POST",
            url + "/observations",
            {**obs, "ai_mode": "live", "ai_job_ids": ["unrelated"]},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            url + "/observations",
            {**obs, "phase_ms": {**obs["phase_ms"], "review": 1000}},
        ).status_code
        == 422
    )
    k = str(uuid4())
    first = write(client, "POST", url + "/observations", obs, key=k)
    assert first.status_code == 201, first.text
    assert (
        write(client, "POST", url + "/observations", obs, key=k).json() == first.json()
    )
    key = benchmark.pack("west")[1]
    for task in run["protocol"]["tasks"]:
        stamp = datetime.now(UTC).isoformat()
        items = [dict(key=i["key"], **key[i["key"]]) for i in task["items"]]
        record = {
            **obs,
            "task": task["task"],
            "status": "completed",
            "started_at": stamp,
            "ended_at": stamp,
            "answers": items,
            "report": "증가 면적과 재료비 산식·출처를 기록함",
            "note": "",
        }
        if task["task"] == "A":
            wrong = [dict(items[0], sources=["outside.pdf#p3"]), items[1]]
            assert (
                write(
                    client, "POST", url + "/observations", {**record, "answers": wrong}
                ).status_code
                == 422
            )
        saved = write(client, "POST", url + "/observations", record)
        assert saved.status_code == 201, saved.text
    result = write(
        client,
        "POST",
        url + "/finish",
        dict(status="completed", reason="four tasks recorded"),
    ).json()
    score = result["result"]["score"]
    assert [
        score[x]
        for x in (
            "tp",
            "fp",
            "fn",
            "precision",
            "recall",
            "evidence_rate",
            "unknown_correct",
            "interruptions",
            "retries",
        )
    ] == [4, 0, 0, 1, 1, 1, 1, 1, 1]
    assert score["cost_error_krw"] == "0" and score["actions"] is None
    assert client.get(url + "/raw").json() == result
    assert client.get(PATH).json()["groups"] == [
        dict(
            protocol_sha256=run["protocol"]["protocol_sha256"],
            dataset_label=run["protocol"]["label"],
            cohort="automation",
            method="studio",
            samples=1,
            discontinued=0,
            median_completed_ms=result["result"]["elapsed_ms"],
        )
    ]
    assert result["result"]["observations_sha256"] == digest(result["observations"])
    assert write(client, "POST", url + "/observations", obs).status_code == 409
    assert (
        write(
            client, "POST", PATH, {**setup, "period": 2, "cohort": "practitioner"}
        ).status_code
        == 422
    )
    paired = write(
        client, "POST", PATH, {**setup, "period": 2, "tools": "CAD and spreadsheet"}
    ).json()
    assert (
        paired["protocol"]["dataset"] == "east"
        and paired["plan"]["method"] == "standard"
    )
    assert "answer_key" not in result
    with pytest.raises(ObjectNotInPrerequisiteState), connect() as db:
        db.execute(
            "UPDATE benchmark_trials SET actor=actor WHERE project_id=%s AND id=%s",
            ("project_demo", run["run_id"]),
        )


def test_grade_false_positives_missing_evidence_and_unknowns():
    protocol, key, _ = benchmark.pack("east")
    first = dict(
        task="A",
        status="completed",
        actions=4,
        phase_ms={k: 0 for k in benchmark.PHASES},
        answers=[dict(key="width", finding="mismatch", value="2.1", sources=[])],
    )
    score = benchmark.grade(protocol, key, [first])
    assert score["tp"] == 0 and score["fp"] == 1 and score["fn"] == 4
    assert (
        score["precision"] == 0
        and score["recall"] == 0
        and score["absolute_errors"]["width"] == "0.3"
    )
    assert score["area_error_m2"] is None and score["unknown_correct"] == 0
    no_attempt = benchmark.grade(protocol, key, [])
    assert no_attempt["precision"] is None and no_attempt["actions"] is None
