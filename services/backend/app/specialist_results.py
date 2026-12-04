"""Preserve specialist reports and their exact UTF-8 JSON record locations."""

import json
import re
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from psycopg.types.json import Jsonb

from .store import Problem, checked, finite, insert_row, read_one

UNITS = {
    "soil_depth": {"effective_soil_depth_m": "m"},
    "walkability": {"effective_width_m": "m"},
    "shadow_screening": {
        "direct_sun_hours": "hour",
        "sunlit_fraction": "ratio",
        "shadow_area_m2": "m2",
    },
    "drainage_screening": {"peak_flow_lps": "L/s", "ponding_depth_m": "m"},
}
MAX_BYTES = 2 * 1024 * 1024
SPACE = re.compile(r"[ \t\r\n]*")


def fail(message):
    raise Problem(422, "INVALID_SPECIALIST_REPORT", message)


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        fail("JSON field names must be unique.")
    return result


def timestamp(value):
    # JSON Schema date-time checks are optional in some jsonschema installations.
    # Require the RFC 3339 offset on original timestamps in all worker images.
    if isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})",
        value,
    ):
        try:
            return datetime.fromisoformat(value.upper())
        except ValueError:
            pass
    raise Problem(
        422, "INVALID_INPUT", "Supply an ISO timestamp with an explicit UTC offset."
    )


def record_quotes(text):
    # The strict report has a top-level features array. Walk JSON token boundaries
    # so quotes remain byte-for-byte faithful even when strings contain braces.
    decoder = json.JSONDecoder()

    def skip(index):
        return SPACE.match(text, index).end()

    pos = skip(skip(0) + 1)
    while text[pos] != "}":
        name, end = decoder.raw_decode(text, pos)
        pos = skip(skip(end) + 1)
        if name == "features":
            pos = skip(pos + 1)
            quotes = []
            while text[pos] != "]":
                _, end = decoder.raw_decode(text, pos)
                quotes.append(text[pos:end])
                pos = skip(end)
                if text[pos] == ",":
                    pos = skip(pos + 1)
            return quotes
        _, end = decoder.raw_decode(text, pos)
        pos = skip(end)
        if text[pos] == ",":
            pos = skip(pos + 1)
    return []


def parse(data):
    if len(data) > MAX_BYTES:
        raise Problem(
            413, "FILE_TOO_LARGE", "A specialist JSON report must be at most 2 MiB."
        )
    try:
        text = bytes(data).decode("utf-8-sig")
        report = json.loads(text, object_pairs_hook=unique_fields)
    except (UnicodeError, ValueError, RecursionError):
        fail("Supply a valid UTF-8 specialist result JSON document.")
    checked("SpecialistReport", report)
    timestamp(report["reported_at"])
    if not report["method"].strip() or not report["provider"].strip():
        fail("The external analysis provider and method are required.")
    seen = set()
    for item in report["features"]:
        metric, unit = item["metric_key"], item["unit"]
        if UNITS[report["analyzer_key"]].get(metric) != unit:
            fail("The metric and unit must match the report analyzer.")
        value = item["value"]
        if not finite(value) or value < 0 or (unit == "ratio" and value > 1):
            fail("An external metric must be a finite value in its declared unit.")
        key = (
            item["entity_id"],
            item["scope_entity_id"],
            metric,
            timestamp(item["observed_at"]),
        )
        if key in seen:
            fail(
                "Duplicate measurements need distinct objects, scopes, quantities or observation times."
            )
        seen.add(key)
    return report, record_quotes(text)


def register(db, project, source, data):
    sid = source["source_version_id"]
    if db.execute(
        "SELECT 1 FROM specialist_reports WHERE project_id=%s AND source_id=%s",
        (project, sid),
    ).fetchone():
        return
    report, quotes = parse(data)
    scene_id = report["scene_revision_id"]
    scene = read_one(db, "scenes", "scene_revision_id", project, scene_id)
    if scene["frame_version_id"] != report["frame_version_id"]:
        raise Problem(
            422, "FRAME_MISMATCH", "The reported source frame does not match its scene."
        )
    candidates = report["features"]
    valid_pairs = {
        (r["target"], r["scope"])
        for r in db.execute(
            """WITH pairs AS (
                   SELECT p->>'entity_id' AS target,p->>'scope_entity_id' AS scope FROM jsonb_array_elements(%s::jsonb) p
               ), objects AS (
                   SELECT e.entity_id,e.shape FROM scene_entities s JOIN entity_versions e USING(project_id,entity_id,version_id)
                   WHERE s.project_id=%s AND s.scene_revision_id=%s)
               SELECT DISTINCT pairs.target,pairs.scope FROM pairs JOIN objects t ON t.entity_id=pairs.target
                   JOIN objects a ON a.entity_id=pairs.scope WHERE GeometryType(a.shape)='POLYGON'
                   AND ST_Intersects(t.shape,a.shape)
                   AND ST_Dimension(ST_Intersection(t.shape,a.shape))=ST_Dimension(t.shape)""",
            (Jsonb(candidates), project, scene_id),
        )
    }
    if valid_pairs != {(f["entity_id"], f["scope_entity_id"]) for f in candidates}:
        raise Problem(
            422,
            "SPECIALIST_SCOPE_MISMATCH",
            "Each source object must overlap its reported polygon in the pinned scene.",
        )
    ids = []
    for i, quote in enumerate(quotes):
        locator = "/features/" + str(i)
        eid = str(
            uuid5(NAMESPACE_URL, f"groundcheck/specialist/{project}/{sid}/{locator}")
        )
        anchor = checked(
            "EvidenceAnchor",
            {
                "evidence_id": eid,
                "source_version_id": sid,
                "locator_type": "text_span",
                "locator": locator,
                "quote": quote,
                "page": None,
                "synthetic": source["synthetic"],
                "verification": "candidate",
            },
        )
        insert_row(
            db,
            "evidence",
            {
                "project_id": project,
                "source_version_id": sid,
                "id": eid,
                "document": Jsonb(anchor),
            },
        )
        ids.append(eid)
    insert_row(
        db,
        "specialist_reports",
        {
            "project_id": project,
            "source_id": sid,
            "frame_id": scene["frame_version_id"],
            "scene_id": scene_id,
            "document": Jsonb(report),
            "evidence_ids": ids,
        },
    )


def reports(db, project, source_ids, key):
    rows = db.execute(
        """SELECT r.document,r.evidence_ids,r.source_id,s.document->>'sha256' AS sha256
              FROM specialist_reports r JOIN source_versions s ON s.project_id=r.project_id AND s.id=r.source_id
              WHERE r.project_id=%s AND r.source_id=ANY(%s) AND r.document->>'analyzer_key'=%s ORDER BY r.source_id""",
        (project, source_ids, key),
    )
    return list(rows)


def external_features(docs):
    scene = docs["scene"]
    entities = {e["entity_id"]: e for e in scene["entities"]}
    result = []
    for source in docs["specialist_reports"]:
        report = source["document"]
        matching = (report["frame_version_id"], report["scene_revision_id"]) == (
            scene["frame_version_id"],
            scene["scene_revision_id"],
        )
        for index, (rec, eid) in enumerate(
            zip(report["features"], source["evidence_ids"], strict=True)
        ):
            reference = {
                "source_version_id": source["source_id"],
                "source_sha256": source["sha256"],
                "locator": "/features/" + str(index),
                **{
                    k: report[k]
                    for k in (
                        "provider",
                        "method",
                        "reported_at",
                        "scene_revision_id",
                        "frame_version_id",
                    )
                },
                "scope_entity_id": rec["scope_entity_id"],
            }
            metric = {
                "key": rec["metric_key"],
                "unit": rec["unit"],
                "value": rec["value"] if matching else None,
                "state": "computed" if matching else "unknown",
                "definition": rec["label"] + " · " + report["method"],
                "missing_inputs": []
                if matching
                else ["현재 장면과 좌표계를 대상으로 산출한 외부 전문 보고서"],
            }
            result.append(
                checked(
                    "AnalysisFeature",
                    {
                        "feature_id": "external." + eid,
                        "label": rec["label"],
                        "metric": metric,
                        "outcome": "computed" if matching else "unknown",
                        "geometry": entities[rec["scope_entity_id"]]["geometry"]
                        if matching
                        else None,
                        "overlays": [],
                        "entity_ids": sorted({rec["entity_id"], rec["scope_entity_id"]})
                        if matching
                        else [],
                        "evidence_ids": [eid],
                        "assumptions": [],
                        "threshold_value": None,
                        "observed_at": rec["observed_at"],
                        "external_provenance": reference,
                    },
                )
            )
    return result
