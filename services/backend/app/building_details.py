"""Revision-bound external evidence. No writes to approved entities or inputs."""

import hashlib
import io
import json
from zipfile import ZIP_STORED, ZipFile

from shapely.geometry import Point, Polygon

from . import (
    building_lines,
    facade_review,
    import_jobs,
    site_lineage,
    site_review,
    site_verification,
    source_objects,
)
from .parse_cache import ParseCache
from .store import Problem, checked, connect, digest

EDITION = "cad-exterior-plan-v3"
_cache = ParseCache(budget=16 * 1024 * 1024, limit=8)


def _footprints(db, data):
    entities = [
        e
        for e in data.entities
        if e.get("cad_class") == "building" and e["geometry"]["type"] == "polygon"
    ]
    anchors = facade_review._anchors(
        db, data.scope.project, [e["evidence_ids"][0] for e in entities]
    )
    notes = {
        job: facade_review._notes(db, data.scope.project, job, data.matrix)
        for job in {ref["job"] for ref in anchors.values()}
    }
    result = []
    for e in entities:
        source = anchors[e["evidence_ids"][0]]
        rings = e["geometry"]["rings"]
        shell = Polygon(rings[0], rings[1:])
        result.append(
            {
                "entity_id": e["entity_id"],
                "geometry": e["geometry"],
                "projection_parts": (e.get("height_zones") or {}).get(
                    "projection_parts", []
                ),
                "outline_handle": source["handle"],
                "pilotis": [
                    n for n in notes[source["job"]] if shell.contains(Point(n["point"]))
                ],
            }
        )
    return result


def _parse(data, footprints):
    stream = io.BytesIO()
    config = {"matrix": data.matrix, "buildings": footprints}
    with ZipFile(stream, "w", compression=ZIP_STORED) as z:
        for role, (sid, sha, key) in zip(
            ("base", "green"), data.files[:2], strict=True
        ):
            raw = source_objects.get_blob(key)
            if hashlib.sha256(raw).hexdigest() != sha:
                raise Problem(503, "STORAGE_INTEGRITY", "원본 지문이 다릅니다.")
            z.writestr(role, raw)
            config[role] = sid
        z.writestr("inputs", json.dumps(config, allow_nan=False))
    try:
        return import_jobs.parse_isolated(None, "exterior_plan", stream.getvalue(), 1)
    except ValueError as exc:
        raise Problem(
            422,
            str(exc),
            "건축 외부 상세의 도면·축척·배치 또는 처리 한도를 확인하세요.",
        ) from exc


def review(project, revision, actor, branch, context, binding):
    # Derive the ordered assignment from the saved context, never from a
    # proposed comparison, upload order, filenames or browser storage.
    with connect() as db:
        scope = site_lineage.resolve(db, project, actor, revision, branch, context)
        sources = scope.basis.get("ids")
        if scope.choices or not sources or len(sources) != len(site_lineage.ROLES):
            raise Problem(
                409, "SITE_NOT_LINKED", "검토 판본과 조경 도면 연결을 먼저 확인하세요."
            )
        data = site_verification.capture(
            db, project, actor, revision, sources[1:], branch, context
        )
        footprints = _footprints(db, data)
        originals = building_lines.lineage(db, project, sources[:2])
    proof = data.inspect()
    if proof.sha != binding:
        raise Problem(
            409, "SITE_BASIS_CHANGED", "현재 판본의 도면 연결을 다시 확인하세요."
        )
    drawings = site_review._drawings(data.records)[:2]
    basis = {
        **scope.identity(),
        "edition": EDITION,
        "binding_sha256": binding,
        "calibration_id": data.calibration,
        "matrix": list(data.matrix),
        "drawings": drawings,
        "originals": [originals.get(sid, []) for sid in sources[:2]],
    }
    key = (EDITION, project, revision, digest([basis, footprints]))
    with site_review.slots:
        value, status = _cache.read(key)
        if status != "hit":
            value = checked(
                "BuildingDetailReview", {**basis, **_parse(data, footprints)}
            )
    with connect() as db:
        data.recheck(db, actor)
        if originals != building_lines.lineage(db, project, sources[:2]):
            raise Problem(409, "SITE_BASIS_CHANGED", "변환 근거가 변경되었습니다.")
    if status != "hit":
        _cache.publish(key, _cache.stage(key, value))
    return value
