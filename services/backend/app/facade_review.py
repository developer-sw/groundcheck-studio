"""Resolve immutable scene, import and CAD evidence without producing a new version."""

import hashlib
import json
import re
import unicodedata
from functools import lru_cache

from shapely import Point, Polygon

from . import cad_facades, cad_store, cad_units, import_jobs, source_objects
from .adapters import INSTANCE_READERS
from .cad_height_lines import EvidenceLimit
from .import_review import stable
from .review_snapshot import source_access
from .source_spatial import project_xy
from .store import Problem, checked, scene


@lru_cache(maxsize=4)
def _index(project, sid, sha, storage_key, version):
    # Only IDs and closed-polyline eligibility from this exact source edition
    # may be reused. Neither project authorization nor a wall/height is cached.
    data = source_objects.get_blob(storage_key)
    if hashlib.sha256(data).hexdigest() != sha:
        raise Problem(503, "STORAGE_INTEGRITY", "Source hash mismatch.")
    try:
        return import_jobs.parse_isolated(None, "facade_index", data, version)["blocks"]
    except ValueError as exc:
        raise Problem(
            422, "INVALID_GEOMETRY", "원본 블록의 닫힌 폴리선을 확인할 수 없습니다."
        ) from exc


def _anchors(db, project, ids):
    return {
        row["id"]: row
        for row in db.execute(
            """
          SELECT e.id, e.source_version_id sid, s.document source, r.id job,
                 jsonb_build_object(
                     'adapter_version', r.document->'adapter_version',
                     'metres_per_unit', r.document->'metres_per_unit',
                     'calibration_version_id', r.document->'calibration_version_id'
                 ) AS result, cal.document calibration,
                 e.document->>'locator' handle,
                 c.document#>'{feature,attributes,source_anchor}' point
            FROM evidence e
            JOIN source_versions s ON s.project_id=e.project_id AND s.id=e.source_version_id
            JOIN import_results r ON r.project_id=e.project_id
              AND r.id=e.document->>'import_result_id'
            JOIN import_candidates c ON c.project_id=e.project_id AND c.result_id=r.id
              AND c.id=e.document->>'candidate_id'
            LEFT JOIN calibrations cal ON cal.project_id=e.project_id
              AND cal.id=r.document->>'calibration_version_id'
           WHERE e.project_id=%s AND e.id=ANY(%s) AND s.document->>'kind'='dxf'
        """,
            (project, list(ids)),
        )
    }


def _floors(entity):
    return next((p for p in entity["properties"] if p["key"] == "floor_count"), {})


def withheld_floors(quote):
    """Conservative illustration filter, not a confirmed storey assignment."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", quote)).upper()
    if not re.search(r"필로티|피로티|PILOTIS?", text):
        return None
    counts = re.findall(r"(?<![0-9])([1-9][0-9]?)(?:개층|층|FLOORS?|STOREYS?|F)", text)
    return int(counts[0]) if len(counts) == 1 else 1


def _notes(db, project, job, matrix):
    notes = []
    for row in db.execute(
        """
        SELECT c.document#>>'{feature,key}' handle,
               c.document#>>'{feature,evidence_id}' eid,
               c.document#>'{feature,attributes,source_anchor}' point,
               e.document->>'quote' quote
          FROM import_candidates c JOIN evidence e
          ON c.project_id=e.project_id AND c.document#>>'{feature,evidence_id}'=e.id
         WHERE c.project_id=%s AND c.result_id=%s
           AND c.document#>>'{feature,attributes,space}'='model'
           AND c.document#>>'{feature,attributes,entity_type}' IN ('TEXT','MTEXT')
           AND e.document->>'quote' IS NOT NULL
         ORDER BY c.id""",
        (project, job),
    ):
        count = withheld_floors(row["quote"])
        if row["point"] and count:
            notes.append(
                {
                    "handle": row["handle"],
                    "evidence_id": row["eid"],
                    "point": project_xy(matrix, row["point"]),
                    "withheld_floors": count,
                }
            )
    return notes


def floor_labels(entity, refs, job, matrix):
    if zones := entity.get("height_zones"):
        return [
            {k: v[k] for k in ("point", "handle", "floors", "evidence_id")}
            for v in zones["proposal"]["labels"]
        ]
    prop = _floors(entity)
    return [
        {
            "point": project_xy(matrix, refs[eid]["point"]),
            "handle": refs[eid]["handle"],
            "floors": prop["value"],
            "evidence_id": eid,
        }
        for eid in prop.get("evidence_ids", [])
        if eid in refs and refs[eid]["job"] == job and refs[eid]["point"]
    ]


def review(db, project, revision):
    entities = [
        e
        for e in scene(db, project, revision, reuse_validation=True)["entities"]
        if e["kind"] == "building"
    ]
    ids = {
        eid
        for e in entities
        if e.get("cad_class") == "building"
        for eid in [*e["evidence_ids"][:1], *_floors(e).get("evidence_ids", [])]
    }
    refs = _anchors(db, project, ids) if ids else {}
    source_access(db, project, {r["sid"] for r in refs.values()})
    held = cad_units.held_anchors(db, project, list(refs))
    drawings = {}
    notes = {}
    buildings = []
    for entity in entities:
        ref = refs.get(entity["evidence_ids"][0]) if entity["evidence_ids"] else None
        if (
            entity.get("cad_class") != "building"
            or entity["geometry"]["type"] != "polygon"
            or not ref
            or ref["result"]["adapter_version"] not in INSTANCE_READERS
            or ref["id"] in held
        ):
            buildings.append(
                {
                    "entity_id": entity["entity_id"],
                    "bands": [],
                    "warnings": [
                        "원본 블록 또는 검토한 축척이 없어 외관 예시를 보류합니다."
                    ],
                }
            )
            continue
        sid, job, source = ref["sid"], ref["job"], ref["source"]
        factor = ref["result"]["metres_per_unit"]
        matrix = (
            ref["calibration"]["matrix_row_major"]
            if ref["calibration"]
            else [factor, 0, 0, 0, factor, 0, 0, 0, 1]
        )
        version = ref["result"]["adapter_version"]
        basis = (sid, ref["result"]["calibration_version_id"], version)
        if basis not in drawings:
            data, _ = cad_store.load_definitions(db, project, sid, version)
            flags = _index(
                project, sid, source["sha256"], source["storage_key"], version
            )
            try:
                drawings[basis] = list(
                    cad_facades.placements(json.loads(data), flags, matrix)
                )
            except EvidenceLimit as exc:
                raise Problem(
                    422, "DXF_RESOURCE_LIMIT", "검토 대상 블록이 너무 많습니다."
                ) from exc
        labels = floor_labels(entity, refs, job, matrix)
        result = cad_facades.building(
            entity,
            drawings[basis],
            labels,
            lambda key, job=job: stable(job, "anchor", key),
        )
        if job not in notes:
            notes[job] = _notes(db, project, job, matrix)
        rings = entity["geometry"]["rings"]
        outline = Polygon(rings[0], rings[1:])
        pilotis = [v for v in notes[job] if outline.contains(Point(v["point"]))]
        if pilotis:
            result["pilotis"] = pilotis
            count = max(r["withheld_floors"] for r in pilotis)
            result["warnings"].append(
                f"필로티 표기와 연결된 하부 {count}개 층은 동 전체에서 예시를 보류합니다. 시작층과 수평 범위는 미확인입니다."
            )
        buildings.append(result)
    return checked(
        "FacadeReview", {"scene_revision_id": revision, "buildings": buildings}
    )
