"""Immutable analysis profiles, reference checks and dispatch to pinned physical evaluators."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from psycopg.types.json import Jsonb

from . import catalogs, specialist_results
from .store import Problem, checked, finite

KEYS = set(specialist_results.UNITS)


def invalid(message):
    raise Problem(422, "INVALID_ANALYSIS_PROFILE", message)


def object_requirements(profile):
    """Each field fixes a geometry shape and, where needed, an object kind."""
    for slab in profile.get("slab_limits", []):
        yield (
            slab["zone_entity_id"],
            "polygon",
            {"zone", "planting_area", "lawn", "terrain"},
        )
    for route in profile.get("walk_routes", []):
        yield route["path_entity_id"], "polyline", {"path"}
        for eid in [*route["surface_entity_ids"], *route["obstacle_entity_ids"]]:
            yield eid, "polygon", None
        for eid in [route["start_entity_id"], route["end_entity_id"]]:
            yield eid, "point", None
    solar = profile.get("solar", {})
    if eid := solar.get("receiver_entity_id"):
        yield eid, "polygon", None
    for eid in solar.get("caster_ids", []):
        yield eid, {"point", "polygon"}, {"tree", "facility", "building"}
    drainage = profile.get("drainage", {})
    for facet in drainage.get("facets", []):
        yield facet["terrain_entity_id"], "polygon", {"terrain"}
        for eid in facet["sample_ids"]:
            yield eid, "point", None
    for eid in drainage.get("drain_entity_ids", []):
        yield eid, "point", {"drain"}


def verify(profile):
    checked("AnalysisProfile", profile)
    try:
        ZoneInfo(profile["timezone"])
    except (ValueError, ZoneInfoNotFoundError):
        invalid("Choose an IANA time zone for the analysis profile.")
    enabled = profile["enabled_analyzers"]
    if set(enabled) - KEYS or len(enabled) != len(set(enabled)):
        invalid("The enabled analyzers must be unique registered analyzer keys.")
    for records, field in (
        (profile.get("slab_limits", []), "zone_entity_id"),
        (profile.get("walk_routes", []), "path_entity_id"),
    ):
        ids = [r[field] for r in records]
        if len(ids) != len(set(ids)):
            invalid("Duplicate slab or walking-route settings.")
    for slab in profile.get("slab_limits", []):
        value = slab["max_soil_depth_m"]
        if value is not None and (not finite(value) or value < 0):
            invalid("Specify a finite nonnegative slab depth.")
    for walk in profile.get("walk_routes", []):
        value = walk["minimum_width_m"]
        if value is not None and (not finite(value) or value <= 0):
            invalid("A known minimum width must be positive.")
        if walk["start_entity_id"] == walk["end_entity_id"]:
            invalid("Specify two distinct route endpoints.")
    solar = profile.get("solar", {})
    for field, low, high in (
        ("latitude_deg", -90, 90),
        ("longitude_deg", -180, 180),
        ("north_rotation_deg", -360, 360),
        ("fixed_altitude_deg", -90, 90),
        ("fixed_azimuth_deg", 0, 360),
    ):
        if field in solar and not (
            finite(solar[field]) and low <= solar[field] <= high
        ):
            invalid("Solar coordinates and angles must be finite and in range.")
    for time in solar.get("times", []):
        specialist_results.timestamp(time)
    drainage = profile.get("drainage", {})
    if drainage and not (
        finite(drainage["capture_tolerance_m"]) and drainage["capture_tolerance_m"] >= 0
    ):
        invalid("Capture tolerance must be finite and nonnegative.")
    for facet in drainage.get("facets", []):
        if len(set(facet["sample_ids"])) != 3:
            invalid("A facet requires three distinct sample points.")


def check_shapes(profile, entities):
    for eid, shape, kinds in object_requirements(profile):
        allowed_shapes = {shape} if isinstance(shape, str) else shape
        if not any(
            s in allowed_shapes and (not kinds or kind in kinds)
            for s, kind in entities.get(eid, ())
        ):
            raise Problem(
                422,
                "INVALID_ANALYSIS_REFERENCE",
                "An analysis profile refers to an absent or incompatible scene object.",
            )


def validate_active(profile, scene, manifest):
    verify(profile)
    check_shapes(
        profile,
        {
            e["entity_id"]: [(e["geometry"]["type"], e["kind"])]
            for e in scene["entities"]
        },
    )
    if set(profile.get("specialist_source_version_ids", [])) - set(
        manifest["source_version_ids"]
    ):
        raise Problem(
            422,
            "UNPINNED_SPECIALIST_SOURCE",
            "Pin each specialist report in the selected source manifest.",
        )


def register(db, p, profile):
    verify(profile)
    if p != profile["project_id"]:
        raise Problem(
            422,
            "CROSS_PROJECT_REFERENCE",
            "The profile belongs to a different project.",
        )
    objects = {eid for eid, _, _ in object_requirements(profile)}
    known = {}
    for row in db.execute(
        """SELECT DISTINCT entity_id, GeometryType(shape) AS shape,attributes->>'kind' AS kind
           FROM entity_versions WHERE project_id=%s AND entity_id=ANY(%s)""",
        (p, sorted(objects)),
    ):
        kind = {"POINT": "point", "LINESTRING": "polyline", "POLYGON": "polygon"}[
            row["shape"]
        ]
        known.setdefault(row["entity_id"], []).append((kind, row["kind"]))
    check_shapes(profile, known)
    refs = set(catalogs.evidence_ids(profile))
    allowed = {
        r["id"]
        for r in db.execute(
            "SELECT id FROM evidence WHERE project_id=%s AND id=ANY(%s)",
            (p, sorted(refs)),
        )
    }
    if refs != allowed:
        raise Problem(
            422,
            "CROSS_PROJECT_REFERENCE",
            "Profile evidence does not belong to this project.",
        )
    source_ids = set(profile.get("specialist_source_version_ids", []))
    stored = {
        r["source_id"]
        for r in db.execute(
            "SELECT source_id FROM specialist_reports WHERE project_id=%s AND source_id=ANY(%s)",
            (p, sorted(source_ids)),
        )
    }
    if source_ids != stored:
        raise Problem(
            422,
            "INVALID_SPECIALIST_SOURCE",
            "Select a validated specialist report in this project.",
        )
    if not db.execute(
        "INSERT INTO analysis_profiles VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id",
        (p, profile["analysis_profile_version_id"], Jsonb(profile)),
    ).fetchone():
        raise Problem(
            409,
            "ANALYSIS_PROFILE_EXISTS",
            "Use a new immutable analysis profile version ID.",
        )
    return profile


def enrich(db, p, docs, key):
    profile = docs["analysis_profile"]
    if key not in KEYS:
        raise Problem(422, "UNKNOWN_ANALYZER", "Choose a registered physical analysis.")
    if key not in profile["enabled_analyzers"]:
        raise Problem(422, "ANALYZER_DISABLED", "Enable the analyzer in this profile.")
    reports = profile.get("specialist_source_version_ids", [])
    if set(reports) - set(docs["source_manifest"]["source_version_ids"]):
        raise Problem(
            422,
            "UNPINNED_SPECIALIST_SOURCE",
            "The report is not part of the pinned source manifest.",
        )
    docs.update(
        analyzer_key=key,
        specialist_reports=specialist_results.reports(db, p, reports, key),
    )
    return docs


def calculate(db, p, run, docs):
    from . import physical_drain, physical_soil, physical_sun, physical_walk
    from .cad_registration import (
        REGISTRATION_INPUT,
        CadRegistration,
        cad_scene,
        display_only,
    )

    key = run["analyzer_key"]
    engines = {
        "soil_depth": physical_soil.soil,
        "walkability": physical_walk.walk,
        "shadow_screening": physical_sun.solar,
        "drainage_screening": physical_drain.drainage,
    }
    registration = None
    local = docs
    if cad_scene(docs["scene"]) or docs.get("cad_unit_declarations"):
        registration = CadRegistration(db, p, docs["context"], docs["scene"])
        entities = [e for e in docs["scene"]["entities"] if not display_only(e)]
        local = {**docs, "scene": {**docs["scene"], "entities": entities}, "cad_registration": registration}
    features = engines[key](db, p, local)
    if registration:
        for f in features:
            if registration.needs_controls(f["entity_ids"]):
                metric = f["metric"]
                metric.update(value=None, state="unknown", definition="공통 좌표 정합 확인 후 계산")
                metric["missing_inputs"] = list(dict.fromkeys([*metric["missing_inputs"], REGISTRATION_INPUT]))
                f.update(outcome="unknown", geometry=None, overlays=[], assumptions=[])
    features.extend(specialist_results.external_features(docs))
    ids = set()
    objects = {e["entity_id"] for e in docs["scene"]["entities"]}
    for feature in features:
        checked("AnalysisFeature", feature)
        if feature["feature_id"] in ids or set(feature["entity_ids"]) - objects:
            raise Problem(
                422,
                "INVALID_ANALYSIS_FEATURE",
                "Analysis returned duplicate features or a foreign object.",
            )
        ids.add(feature["feature_id"])
        metric = feature["metric"]
        if (metric["state"] == "unknown") != (metric["value"] is None) or (
            metric["value"] is not None and not finite(metric["value"])
        ):
            raise Problem(
                422,
                "INVALID_ANALYSIS_FEATURE",
                "A metric must carry a finite value or explicit unknown.",
            )
    return {
        "analysis_run_id": run["id"],
        "analyzer_key": key,
        "status": "succeeded",
        "features": features,
        "metrics": [f["metric"] for f in features],
        "artifact_ids": [],
    }
