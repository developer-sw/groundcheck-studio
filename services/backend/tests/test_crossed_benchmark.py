"""Blinding, role allocation and period linkage on the persisted experiment."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from services.backend.app import benchmark
from services.backend.tests.test_benchmark import PATH, plan, write
from services.backend.tests.test_projects import CREATE, PROJECTS


def trial():
    return plan(
        participant="D001",
        edition="gc16-v2",
        sequence="west_standard",
        allocation_seed=1647,
    )


def test_crossed_allocation():
    for role in "DS":
        assert (
            len(
                {
                    benchmark.assigned_sequence(f"{role}{i:03d}", 1647)
                    for i in range(1, 5)
                }
            )
            == 4
        )
    assert benchmark.assigned_sequence("D001", 1647) == "west_standard"


@pytest.mark.parametrize("stop", [0, 1, 2])
def test_blind_replay(client, stop):
    p = write(client, "POST", PROJECTS, CREATE).json()["project_id"]
    path = PROJECTS + "/" + p + "/benchmarks"
    setup = trial()

    def begin(**changes):
        return write(client, "POST", path, setup | changes)

    for changes in [
        {"sequence": "east_studio"},
        {"participant": "invalid"},
        {"period": 2},
    ]:
        assert begin(**changes).status_code == 422
    first = begin().json()
    assert begin().status_code == 409
    assert begin(period=2).status_code == 422
    assert begin(pair_id=str(uuid4())).status_code == 422
    assert write(client, "POST", path, plan()).status_code == 422
    urls = []
    for period in (1, 2):
        run = first if period == 1 else begin(period=2).json()
        assert (run["protocol"]["dataset"], run["plan"]["method"]) == (
            ("west", "standard") if period == 1 else ("east", "studio")
        )
        url = path + "/" + run["run_id"]
        urls.append(url)
        assert client.get(url + "/raw").status_code == 409
        for task in run["protocol"]["tasks"]:
            stamp = datetime.now(UTC).isoformat()
            obs = {
                "task": task["task"],
                "status": "completed",
                "started_at": stamp,
                "ended_at": stamp,
                "phase_ms": {k: None for k in benchmark.PHASES},
                "actions": None,
                "transport_calls": None,
                "ai_mode": "none",
                "ai_job_ids": [],
                "note": "",
                "report": "form test",
                "answers": [
                    {
                        "key": i["key"],
                        "value": None,
                        "sources": ["plan.dxf#PATH"],
                        "finding": "unknown",
                    }
                    for i in task["items"]
                ],
            }
            assert (
                write(
                    client,
                    "POST",
                    url + "/observations",
                    obs | {"ai_mode": "local_rules"},
                ).status_code
                == 422
            )
            assert write(client, "POST", url + "/observations", obs).status_code == 201
        end = {
            "status": "discontinued" if period == stop else "completed",
            "reason": "form test",
        }
        idem = str(uuid4())

        def seal(url=url, end=end, idem=idem):
            return write(client, "POST", url + "/finish", end, key=idem)

        response = seal()
        assert response.status_code == 200, response.text
        assert response.json() == seal().json()
        assert response.json()["sealed_status"] == end["status"]
        for r in [response, client.get(path), *[client.get(u) for u in urls]]:
            assert (
                r.status_code == 200
                and '"score"' not in r.text
                and '"absolute_errors"' not in r.text
            )
        if period == stop:
            break
        if period == 1:
            assert client.get(url + "/raw").status_code == 409
            for wrong in (
                {"skill": "different"},
                {"cohort": "developer"},
                {"pair_id": str(uuid4())},
            ):
                assert begin(period=2, **wrong).status_code == 422
    assert begin(period=2).status_code in (409, 422)
    for u in urls:
        assert client.get(u).json()["pair_closed"]
        assert client.get(u + "/raw").json()["result"]["score"]
        assert (
            client.get(
                u + "/raw", headers={"Authorization": "Bearer local-viewer"}
            ).status_code
            == 403
        )
    assert client.get(PATH).status_code == 200


def test_editor_submission_stays_blind_after_closure(client):
    p = PROJECTS + "/" + write(client, "POST", PROJECTS, CREATE).json()["project_id"]
    member = p + "/members/local-viewer"
    assert write(client, "PUT", member, {"role": "editor"}).is_success
    path = p + "/benchmarks"
    run = write(client, "POST", path, trial(), actor="local-viewer").json()
    url = path + "/" + run["run_id"]
    payload = {"status": "discontinued", "reason": "empty session"}
    assert write(client, "POST", url + "/finish", payload).status_code == 403
    assert write(client, "POST", url + "/finish", payload, actor="local-viewer").json()[
        "pair_closed"
    ]
    headers = {"Authorization": "Bearer local-viewer"}
    assert client.get(url + "/raw", headers=headers).status_code == 403
    assert client.get(url, headers=headers).json()["result"] is None
    assert client.get(url + "/raw").json()["result"]["status"] == "discontinued"
    assert write(client, "PUT", member, {"role": "reviewer"}).is_success
    assert client.get(url + "/raw", headers=headers).status_code == 200
