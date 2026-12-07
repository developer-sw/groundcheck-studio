"""Independent hand and PostGIS comparisons on a separately seeded synthetic survey."""

from math import pi

import pytest
from psycopg.types.json import Jsonb

from services.backend.app.physical_common import geojson
from services.backend.app.physical_drain import drainage
from services.backend.app.physical_fixture import seed_study
from services.backend.app.physical_sun import solar, sun_position
from services.backend.app.spatial_jobs import inputs
from services.backend.app.store import checked, connect


@pytest.fixture
def study(client):
    project = "physical_study"
    with connect() as db:
        assert seed_study(db, project)
        assert not seed_study(db, project)
        head = db.execute(
            "SELECT active_review_context_id AS id FROM branches WHERE project_id=%s", (project,)
        ).fetchone()
        yield db, project, inputs(db, project, head["id"], None)


def metric(features, key, *, entity=None, at=None):
    for item in features:
        checked("AnalysisFeature", item)
    matches = [
        f
        for f in features
        if f["metric"]["key"] == key
        and f["observed_at"] == at
        and (entity is None or entity in f["entity_ids"])
    ]
    assert len(matches) == 1, (key, entity, at)
    return matches[0]


def test_horizontal_plane_and_observed_times(study):
    db, project, docs = study
    projected = solar(db, project, docs)
    fixed = metric(projected, "shadow_length_m", entity="pole")
    assert fixed["metric"]["value"] == pytest.approx(5)
    assert fixed["geometry"]["coordinates"][1] == pytest.approx([3, 8])
    cover = metric(projected, "canopy_area_m2")
    assert cover["metric"]["value"] == pytest.approx(pi * 1.5**2, rel=0.0005)
    profile = docs["analysis_profile"]["solar"]
    morning, noon = profile["times"]
    first = metric(projected, "shadow_length_m", entity="pole", at=morning)["metric"]["value"]
    second = metric(projected, "shadow_length_m", entity="pole", at=noon)["metric"]["value"]
    assert first > second > 0
    assert sun_position(noon, "Asia/Seoul", 37.5, 127) == pytest.approx(
        sun_position("2026-06-21T03:00:00Z", "Asia/Seoul", 37.5, 127)
    )
    # At the equator, solar noon is near zenith around the March equinox.
    assert sun_position("2026-03-20T12:08:00Z", "UTC", 0, 0)[0] > 88
    profile.update(
        north_rotation_deg=90, times=["2026-12-21T12:00:00+09:00", "2026-12-21T00:00:00+09:00"]
    )
    winter = solar(db, project, docs)
    assert metric(winter, "shadow_length_m", entity="pole")["geometry"]["coordinates"][
        1
    ] == pytest.approx([8, 3])
    assert (
        metric(winter, "shadow_length_m", entity="pole", at=profile["times"][0])["metric"]["value"]
        > second
    )
    assert metric(winter, "shadow_length_m", at=profile["times"][1])["outcome"] == "not_applicable"


def test_missing_solar_inputs_do_not_create_sunlit_claim(study):
    db, project, docs = study
    profile = docs["analysis_profile"]["solar"]
    profile["caster_ids"].append("removed")
    features = solar(db, project, docs)
    unknown = metric(features, "shadow_area_m2")["metric"]
    assert unknown["value"] is None and unknown["missing_inputs"]
    del profile["horizontal_receiver"]
    assert metric(solar(db, project, docs), "shadow_length_m")["outcome"] == "unknown"


def test_lit_and_shaded_overlays_partition_the_receiver(study):
    db, project, docs = study
    features = solar(db, project, docs)
    lit = metric(features, "sunlit_fraction")
    shade = metric(features, "shadow_area_m2")

    def collection(f):
        layers = [f["geometry"], *f["overlays"]]
        return Jsonb({"type": "GeometryCollection", "geometries": [geojson(g) for g in layers]})

    profile = docs["analysis_profile"]["solar"]
    site = next(e for e in docs["scene"]["entities"] if e["entity_id"] == profile["receiver_entity_id"])
    areas = db.execute(
        """WITH g AS (SELECT ST_UnaryUnion(ST_GeomFromGeoJSON(%s)) AS lit,
             ST_UnaryUnion(ST_GeomFromGeoJSON(%s)) AS shade, ST_GeomFromGeoJSON(%s) AS site)
           SELECT ST_Area(ST_Intersection(lit,shade)) AS overlap,
             ST_Area(ST_SymDifference(ST_Union(lit,shade),site)) AS difference,
             ST_Area(lit)/ST_Area(site) AS fraction FROM g""",
        (collection(lit), collection(shade), Jsonb(geojson(site["geometry"]))),
    ).fetchone()
    assert areas["overlap"] == pytest.approx(0, abs=1e-8)
    assert areas["difference"] == pytest.approx(0, abs=1e-8)
    assert areas["fraction"] == pytest.approx(lit["metric"]["value"])


def test_zero_area_has_no_filled_overlay(study):
    db, project, docs = study
    docs["analysis_profile"]["solar"]["caster_ids"] = ["pole"]
    docs["scene"]["entities"] = [e for e in docs["scene"]["entities"] if e["kind"] != "tree"]
    features = solar(db, project, docs)
    for key in ("canopy_area_m2", "shadow_area_m2"):
        empty = metric(features, key)
        assert empty["metric"]["value"] == 0
        assert empty["geometry"] is None and empty["overlays"] == []
    assert metric(features, "sunlit_fraction")["metric"]["value"] == 1


def test_surface_flow_hand_check_and_hydraulic_scope(study):
    db, project, docs = study
    features = drainage(db, project, docs)
    assert metric(features, "slope_pct")["metric"]["value"] == pytest.approx(100 * 0.2 / 10)
    assert metric(features, "downhill_bearing_deg")["metric"]["value"] == pytest.approx(90)
    connected = metric(features, "drain_connection")
    assert connected["metric"]["value"] == 1 and "inlet" in connected["entity_ids"]
    assert connected["geometry"]["coordinates"][-1] == pytest.approx([10, 12])
    assert metric(features, "low_point_z_m", entity="level_b")["metric"]["value"] == 10
    capacity = metric(features, "hydraulic_capacity")
    assert capacity["outcome"] == "unknown" and any(
        "강우" in reason for reason in capacity["metric"]["missing_inputs"]
    )
    sample = next(e for e in docs["scene"]["entities"] if e["entity_id"] == "level_a")
    sample["vertical"].update(z_min_m=10, z_max_m=10)
    flat = drainage(db, project, docs)
    assert metric(flat, "slope_pct")["metric"]["value"] == 0
    assert metric(flat, "downhill_bearing_deg")["outcome"] == "unknown"
    sample["geometry"]["coordinates"] = [1, 10]
    gap = metric(drainage(db, project, docs), "slope_pct")
    assert gap["outcome"] == "unknown" and gap["metric"]["missing_inputs"]
    sample["vertical"].update(status="unknown", z_min_m=None, z_max_m=None)
    assert metric(drainage(db, project, docs), "slope_pct")["outcome"] == "unknown"


def test_flow_crosses_a_shared_tin_edge(study):
    db, project, docs = study
    scene = docs["scene"]["entities"]
    entities = {e["entity_id"]: e for e in scene}
    # Complete the square with a second triangular facet on the same slope.
    terrain = entities["grade"]
    terrain["geometry"]["rings"] = [[[0, 10], [10, 10], [10, 16], [0, 16], [0, 10]]]
    scene.append(
        {
            **entities["level_a"],
            "entity_id": "level_d",
            "geometry": {"type": "point", "coordinates": [0, 16]},
        }
    )
    settings = docs["analysis_profile"]["drainage"]
    settings["facets"].append(
        {
            "terrain_entity_id": "grade",
            "sample_ids": ["level_a", "level_c", "level_d"],
            "evidence_ids": ["ev_phys_terrain"],
        }
    )
    entities["inlet"]["geometry"]["coordinates"] = [10, 14]
    features = drainage(db, project, docs)
    flows = [
        f
        for f in features
        if f["metric"]["key"] == "drain_connection" and "level_d" in f["entity_ids"]
    ]
    assert len(flows) == 1 and flows[0]["metric"]["value"] == 1
    assert len(flows[0]["geometry"]["coordinates"]) == 3
    assert flows[0]["geometry"]["coordinates"][-1] == pytest.approx([10, 14])
    settings["vertical_datum"] = "different"
    unverified = metric(drainage(db, project, docs), "slope_pct")
    assert unverified["outcome"] == "unknown" and any(
        "변환" in x for x in unverified["metric"]["missing_inputs"]
    )
