"""Synthetic HTTP tests. No database, object store or project drawings are used."""

from collections import OrderedDict
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from services.backend.app import site_review, solar_clock, sun_study
from services.backend.app.api import app
from services.backend.app.store import Problem, checked
from services.backend.tests.test_solar_geometry import SITE, plain, rectangle, terraces

URL = "/api/v1/projects/example/scenes/new/sunlight"
MATRIX = (1, 0, 0, 0, 1, 0, 0, 0, 1)
FILES = ["drawing-" + role for role in site_review.ROLES]


def request_doc():
    return {
        "scene_revision_id": "new",
        "reference_revision_id": "prior",
        "calibration_id": "frame-A",
        "drawing_ids": FILES.copy(),
        "locations": [
            {"key": "primary/A", "xy": None},
            {"key": "planting/B", "xy": None},
            {"key": "planting/C", "xy": None},
            {"key": "probe:manual", "xy": [3, -1]},
        ],
        "light": {"mode": "fixed", "azimuth_deg": 0, "elevation_deg": 45},
    }


def date_light(**kwargs):
    return {
        "mode": "date",
        "day": "2027-04-22",
        "minute": 735,
        "latitude": 32.7,
        "longitude": 130,
        "timezone": "Asia/Tokyo",
        "north_deg": 23,
        "basis": "drawing",
    } | kwargs


@pytest.fixture
def synthetic(monkeypatch):
    layers = {
        "trees": [{"path": "A", "xy": [2, 0], "match_path": "B", "match_xy": [2, 0.2]}],
        "differences": [{"right": [{"path": "C", "xy": [-4, -3]}]}],
        "areas": [{"kind": "site", "polygons": SITE, "repaired": False}],
        "bearings": [{"role": "base", "space": "model", "cad_azimuth_deg": 23}],
    }
    records = [
        {"source_version_id": key, "sha256": str(i) * 64, "storage_key": f"stored-{i}"}
        for i, key in enumerate(FILES)
    ]
    snapshots = {
        "new": (records, "frame-A", MATRIX, [terraces()]),
        "prior": (
            deepcopy(records),
            "frame-A",
            MATRIX,
            [plain("B", 1, rectangle(1, 4, 6, 7))],
        ),
    }
    state = SimpleNamespace(
        calls=[], parsed=0, layers=layers, snapshots=snapshots, denied=set()
    )

    def context(db, project, actor, revision, other, *, include_scene):
        assert include_scene and db is storage
        state.calls.append((project, actor, revision, other))
        if actor != "local-viewer" or project != "example" or revision in state.denied:
            raise Problem(403, "FORBIDDEN", "Synthetic access revoked.")
        assert other == tuple(FILES[1:])
        return deepcopy(snapshots[revision])

    def parse(project, files, matrix):
        state.parsed += 1
        assert project == "example" and [f[0] for f in files] == FILES
        return deepcopy(layers)

    storage = object()
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_AUTH_ENABLED", "true")
    monkeypatch.setattr(sun_study, "connect", lambda: nullcontext(storage))
    monkeypatch.setattr(sun_study, "_cache", OrderedDict())
    monkeypatch.setattr(site_review, "_context", context)
    monkeypatch.setattr(site_review, "_layers", parse)
    with TestClient(
        app,
        headers={
            "Authorization": "Bearer local-viewer",
            "Idempotency-Key": "sun-retry",
        },
    ) as session:
        state.client = session
        yield state


def analyze(state, payload):
    response = state.client.post(URL, json=payload)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return checked("SunStudy", response.json())


def held(state, payload, code):
    response = state.client.post(URL, json=payload)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "SOLAR_HELD"
    assert code in response.json()["message"]
    assert not sun_study._cache


def test_http_contract_compare_modes_pinned_points_and_tree_population(synthetic):
    payload = request_doc()
    before = deepcopy(synthetic.snapshots)
    doc = analyze(synthetic, payload)
    assert doc["calibration_id"] == "frame-A"
    assert doc["locations"] == [
        {"key": "primary/A", "xy": [2, 0]},
        {"key": "planting/B", "xy": [2, 0.2]},
        {"key": "planting/C", "xy": [-4, -3]},
        {"key": "probe:manual", "xy": [3, -1]},
    ]
    # B is retrievable separately, never double-counted alongside its matched A.
    assert doc["trees"] == ["primary/A", "planting/C"]
    current, maximum, prior = doc["models"]
    assert [(m["mode"], m["revision_id"]) for m in doc["models"]] == [
        ("zones", "new"),
        ("maximum", "new"),
        ("reference", "prior"),
    ]
    assert current["rays"][0]["hit"]["zone_id"] == "high"
    assert current["rays"][0]["passed"][0]["zone_id"] == "low"
    assert maximum["rays"][0]["hit"]["zone_id"] == "low"
    assert prior["rays"][0]["state"] == "clear"
    assert current["tree_states"] == ["apartment-A/high", "clear"]
    assert current["areas"]["common_m2"] == prior["areas"]["common_m2"] > 0
    assert all(m["timeline"] == [] for m in doc["models"])
    zone = next(z for z in current["zones"] if z["zone_id"] == "high")
    assert zone["evidence_ids"] == ["outline-ref", "high-ref"]
    assert synthetic.snapshots == before


def test_dates_rotate_from_true_to_drawing_to_calibrated_frame_once(synthetic):
    request = request_doc() | {"reference_revision_id": None, "light": date_light()}
    files, cid, _, entities = synthetic.snapshots["new"]
    synthetic.snapshots["new"] = files, cid, (0, 2, 1, -2, 0, 5, 0, 0, 1), entities
    doc = analyze(synthetic, request)
    sample = solar_clock.position("2027-04-22", 735, 32.7, 130, "Asia/Tokyo", 0)
    true = sample["true_azimuth_deg"]
    assert doc["true_azimuth_deg"] == pytest.approx(true)
    assert doc["cad_azimuth_deg"] == pytest.approx((true + 23) % 360)
    assert doc["azimuth_deg"] == pytest.approx((true + 23 + 90) % 360)
    assert len(doc["models"]) == 2
    for result in doc["models"]:
        assert len(result["timeline"]) == len(doc["locations"])
        for states, ray in zip(result["timeline"], result["rays"], strict=True):
            assert len(states) == 600
            hit = ray["hit"]
            expected = hit["entity_id"] + "/" + hit["zone_id"] if hit else ray["state"]
            assert states[735 - 480] == expected
    # Midnight selection changes the rays, not the fixed 08:00–18:00 study window.
    night = analyze(synthetic, request | {"light": date_light(minute=0)})
    assert night["input_hash"] != doc["input_hash"]
    assert night["models"][0]["timeline"] == doc["models"][0]["timeline"]
    assert all(r["state"] == "night" for r in night["models"][0]["rays"])


def test_reauthorize_both_revisions_before_serving_cached_results(synthetic):
    request = request_doc()
    cached = analyze(synthetic, request)
    assert [c[2] for c in synthetic.calls] == ["new", "prior", "new", "prior"]
    assert analyze(synthetic, request) == cached
    assert [c[2] for c in synthetic.calls[4:]] == ["new", "prior"]
    for token, expected in [("", 401), ("Bearer local-editor", 403)]:
        failed = synthetic.client.post(
            URL, json=request, headers={"Authorization": token}
        )
        assert failed.status_code == expected
    assert (
        synthetic.client.post(URL.replace("example", "other"), json=request).status_code
        == 403
    )
    synthetic.denied.add("prior")
    assert synthetic.client.post(URL, json=request).status_code == 403
    assert synthetic.parsed == 1


@pytest.mark.parametrize("change", ["new", "prior", "calibration", "input"])
def test_no_return_or_cache_when_permission_or_snapshot_changes_during_analysis(
    synthetic, monkeypatch, change
):
    calculate = sun_study.calculate

    def race(*args):
        result = calculate(*args)
        if change in ("new", "prior"):
            synthetic.denied.add(change)
        elif change == "calibration":
            synthetic.snapshots["new"][0][0]["sha256"] = "e" * 64
        else:
            synthetic.snapshots["prior"][3][0]["label"] = "updated"
        return result

    monkeypatch.setattr(sun_study, "calculate", race)
    if change in ("new", "prior"):
        assert synthetic.client.post(URL, json=request_doc()).status_code == 403
    else:
        held(synthetic, request_doc(), "SOLAR_FRAME")
    assert synthetic.parsed == 1 and not sun_study._cache


@pytest.mark.parametrize("change", ["base", "calibration", "hash", "transform"])
def test_input_snapshots_must_match_before_parsing(synthetic, change):
    files, cid, transform, entities = synthetic.snapshots["prior"]
    if change == "base":
        files[0]["source_version_id"] = "wrong"
    elif change == "calibration":
        cid = "other"
    elif change == "hash":
        files[-1]["sha256"] = "f" * 64
    else:
        transform = (1, 0, 5, 0, 1, 0, 0, 0, 1)
    synthetic.snapshots["prior"] = files, cid, transform, entities
    held(synthetic, request_doc(), "SOLAR_FRAME")
    assert synthetic.parsed == 0


@pytest.mark.parametrize(
    "matrix",
    [
        (-1, 0, 0, 0, 1, 0, 0, 0, 1),
        (2, 0, 0, 0, 1, 0, 0, 0, 1),
        (1, 0, 0, 0, 1, 0, 0, 0, 2),
    ],
)
def test_non_similarity_frame_is_rejected(synthetic, matrix):
    records, cid, _, entities = synthetic.snapshots["new"]
    synthetic.snapshots["new"] = records, cid, matrix, entities
    held(synthetic, request_doc() | {"reference_revision_id": None}, "SOLAR_FRAME")


@pytest.mark.parametrize(
    "key,xy",
    [
        ("primary/A", [0, 0]),
        ("planting/B", [0, 0]),
        ("planting/C", [0, 0]),
        ("probe:missing", None),
        ("primary/missing", None),
        ("probe:manual", [7, 7]),
    ],
)
def test_no_forged_or_duplicate_locations(synthetic, key, xy):
    request = request_doc()
    request["locations"].insert(0, {"key": key, "xy": xy})
    held(synthetic, request, "SOLAR_LOCATION")


@pytest.mark.parametrize(
    "basis,north,dupe",
    [("axis", 23, False), ("drawing", 12, False), ("drawing", 23, True)],
)
def test_north_requires_unique_matching_base_bearing(synthetic, basis, north, dupe):
    if dupe:
        synthetic.layers["bearings"] *= 2
    held(
        synthetic,
        request_doc() | {"light": date_light(basis=basis, north_deg=north)},
        "SOLAR_NORTH",
    )


def test_reject_wrong_revision_and_untrusted_payload_before_loading(synthetic):
    invalid = synthetic.client.post(
        URL, json=request_doc(), headers={"Idempotency-Key": "short"}
    )
    assert invalid.status_code == 422
    for patch, status in [
        ({"scene_revision_id": "old"}, 409),
        ({"entities": []}, 422),
        ({"light": date_light(minute=1440)}, 422),
        ({"locations": [{"key": "primary/A"}]}, 422),
    ]:
        response = synthetic.client.post(URL, json=request_doc() | patch)
        assert response.status_code == status
    assert not synthetic.calls
