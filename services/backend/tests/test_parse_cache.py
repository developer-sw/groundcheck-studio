"""Exercise immutable parser reuse through the real import and publication path."""

from unittest.mock import Mock

import pytest

from services.backend.app import import_jobs, worker
from services.backend.app.store import connect
from services.backend.tests.test_cad_buildings import bytes_of, drawing
from services.backend.tests.test_import_flow import (
    branch_info,
    new_project,
    result,
    start,
    upload,
)
from services.backend.tests.test_projects import write


def source(client, project):
    doc = drawing()
    doc.modelspace().add_point((800, 2600))
    return upload(client, project, "sample.dxf", "image/vnd.dxf", "dxf", bytes_of(doc))[
        "source_version_id"
    ]


def calibration(client, project, sid, name, offset):
    revision = branch_info(client, project)[0]["scene_revision_id"]
    frame = client.get(project + "/scenes/" + revision).json()["frame_version_id"]
    record = {
        "calibration_version_id": name,
        "source_version_id": sid,
        "frame_version_id": frame,
        "source_unit": "mm",
        "source_axis": "y_up",
        "model": "similarity_2d",
        "status": "confirmed",
        "matrix_row_major": [0.001, 0, offset, 0, 0.001, 0, 0, 0, 1],
        "evidence_ids": [],
        "residual_m": None,
        "control_points": [
            {"source": [x, y], "target": [x / 1000 + offset, y / 1000]}
            for x, y in ((0, 0), (1000, 0), (0, 1000))
        ],
    }
    saved = write(client, "POST", project + "/calibrations", record)
    assert saved.status_code == 201
    return saved.json()


def test_reprojection_shares_parse_only_and_checks_source_again(client, monkeypatch):
    p = new_project(client)
    sid = source(client, p)
    calls = Mock(wraps=import_jobs.parse_isolated)
    monkeypatch.setattr(import_jobs, "parse_isolated", calls)
    first = start(client, p, sid)
    initial = result(client, p, first)[1][0]
    calibration(client, p, sid, "shift", 12)
    second = start(client, p, sid, "shift")
    shifted = result(client, p, second)[1][0]
    assert first != second and second == start(client, p, sid, "shift")
    assert initial["feature"]["geometry"] == shifted["feature"]["geometry"]
    assert initial["entity"]["geometry"]["coordinates"] == pytest.approx([0.8, 2.6])
    assert shifted["entity"]["geometry"]["coordinates"] == pytest.approx([12.8, 2.6])
    assert initial["feature"]["evidence_id"] != shifted["feature"]["evidence_id"]
    assert calls.call_count == 1
    calibration(client, p, sid, "tamper", 24)
    monkeypatch.setattr(import_jobs, "get_blob", lambda _: b"corrupt")
    bad = start(client, p, sid, "tamper")
    assert worker.run_one()
    state = client.get(p + "/jobs/" + bad).json()
    assert state["error_code"] == "STORAGE_INTEGRITY"
    assert calls.call_count == 1
    assert result(client, p, first)[1][0] == initial


@pytest.mark.parametrize("scope", ["source", "project", "adapter", "bytes"])
def test_cache_keys_and_integrity(scope):
    from services.backend.app.parse_cache import ParseCache

    cache = ParseCache()
    key = ("p", "s", "dxf", "sha", 1)
    modified = list(key)
    modified[{"project": 0, "source": 1, "bytes": 3, "adapter": 4}[scope]] = 2
    initial = {"items": [{"label": "original"}]}
    entry = cache.stage(key, initial)
    cache.publish(key, entry)
    assert cache.read(tuple(modified)) == (None, "miss")
    cache.read(key)[0]["items"].clear()
    assert cache.read(key) == (initial, "hit")
    cache.publish(tuple(modified), entry)
    assert cache.read(tuple(modified)) == (None, "corrupt")
    assert cache.read(tuple(modified)) == (None, "miss")


def test_cache_budget_limits_entries_and_bytes():
    from services.backend.app.parse_cache import ParseCache

    cache = ParseCache(budget=12, limit=2)
    for n in range(3):
        cache.publish(n, cache.stage(n, {}))
    assert cache.read(0)[0] is None
    assert cache.stage(3, {"large": 10000}) is None
    cache.publish(3, cache.stage(3, {"n": 12345}))
    assert cache.read(1)[0] is cache.read(2)[0] is None
    assert cache.read(3) == ({"n": 12345}, "hit")


@pytest.mark.parametrize("invalid", ["feature", "entity"])
def test_rejected_batch_rolls_back_evidence_and_staged_read(
    client, monkeypatch, invalid
):
    from services.backend.app import source_spatial

    p = new_project(client)
    doc = drawing()
    for x in range(257):
        doc.modelspace().add_point((x, 100))
    sid = upload(client, p, "batch.dxf", "image/vnd.dxf", "dxf", bytes_of(doc))[
        "source_version_id"
    ]
    job = start(client, p, sid)
    parse = import_jobs.parse_isolated
    transform = source_spatial.geometry
    reads = []

    def traced(*args):
        out = parse(*args)
        reads.append(len(out["items"]))
        return out

    monkeypatch.setattr(import_jobs, "parse_isolated", traced)

    with monkeypatch.context() as patch:

        def bad_feature(*args):
            out = traced(*args)
            out["items"][-1]["layer"] = ""
            return out

        def bad_transform(matrix, geom):
            projected = transform(matrix, geom)
            if geom["coordinates"][0] == 256:
                projected["coordinates"].append(0)
            return projected

        if invalid == "feature":
            patch.setattr(import_jobs, "parse_isolated", bad_feature)
        else:
            patch.setattr(source_spatial, "geometry", bad_transform)
        assert worker.run_one()
    job_path = p + "/jobs/" + job
    state = client.get(job_path).json()
    assert state["status"] == "failed" and state["error_code"] == "INVALID_INPUT"
    with connect() as db:
        assert not db.execute(
            "SELECT 1 FROM evidence WHERE source_version_id=%s", (sid,)
        ).fetchone()
    assert write(client, "POST", job_path + "/retry", None).status_code == 200
    parsed, _ = result(client, p, job)
    assert parsed["candidate_entity_count"] == 257
    assert reads == [257, 257]
