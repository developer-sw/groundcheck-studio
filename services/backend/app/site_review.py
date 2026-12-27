"""Read-only site layers tied to a calibrated building source and four pinned DXFs."""

import hashlib
import io
import json
from functools import lru_cache
from threading import BoundedSemaphore
from zipfile import ZIP_STORED, ZipFile

from shapely import Point, Polygon

from . import (
    cad_store,
    cad_units,
    facade_review,
    generation_inputs,
    import_jobs,
    source_objects,
)
from .access import authorize
from .store import Problem, checked, connect, scene

ROLES = ("base", "green", "primary", "planting", "facility")
slots = BoundedSemaphore(2)


def _context(db, project, actor, revision, other, *, include_scene=False):
    authorize(db, project, actor)
    generation_inputs.authorize_resource(db, project, "scene", revision)
    layout = scene(db, project, revision, reuse_validation=include_scene)
    buildings = [
        e
        for e in layout["entities"]
        if e.get("cad_class") == "building" and e["geometry"]["type"] == "polygon"
    ]
    anchors = [e["evidence_ids"][0] for e in buildings if e["evidence_ids"]]
    refs = facade_review._anchors(db, project, anchors) if anchors else {}
    base = {
        (r["sid"], r["result"].get("calibration_version_id")) for r in refs.values()
    }
    if (
        len(base) != 1
        or len(anchors) != len(buildings)
        or any(i not in refs for i in anchors)
        or cad_units.held_anchors(db, project, anchors)
    ):
        raise Problem(
            422, "SITE_FRAME_REQUIRED", "건물의 공통 원본과 검산점을 확인하세요."
        )
    sid, cid = next(iter(base))
    cal = refs[anchors[0]]["calibration"]
    if (
        not cal
        or cal["status"] != "confirmed"
        or cal["frame_version_id"] != layout["frame_version_id"]
        or cal["source_version_id"] != sid
        or cal.get("source_axis") != "y_up"
        or cad_units.check_error(cal) is None
    ):
        raise Problem(
            422,
            "SITE_FRAME_REQUIRED",
            "건물 원본에서 보정점 두 개와 독립 검산점을 확인하세요.",
        )
    records = [cad_store.source(db, project, k) for k in (sid, *other)]
    if len({r["sha256"] for r in records}) != len(ROLES) or any(
        r["kind"] != "dxf" for r in records
    ):
        raise Problem(
            422, "SITE_FILE_SET", "각 역할에 서로 다른 DXF 판본을 선택하세요."
        )
    if sum(r["size_bytes"] for r in records) > 120 * 1024 * 1024:
        raise Problem(422, "DXF_RESOURCE_LIMIT", "도면 묶음이 처리 한도를 초과합니다.")
    return (
        records,
        cid,
        tuple(cal["matrix_row_major"]),
        (layout["entities"] if include_scene else buildings),
    )


@lru_cache(maxsize=2)
def _layers(project, files, matrix):
    # No client-supplied archive or paths. Only role names enter the isolated parser.
    data = io.BytesIO()
    with ZipFile(data, "w", compression=ZIP_STORED) as bundle:
        bundle.writestr("matrix", json.dumps(matrix))
        for role, (_, sha, key) in zip(ROLES, files, strict=True):
            raw = source_objects.get_blob(key)
            if hashlib.sha256(raw).hexdigest() != sha:
                raise Problem(503, "STORAGE_INTEGRITY", "저장 원본의 해시가 다릅니다.")
            bundle.writestr(role, raw)
    try:
        result = import_jobs.parse_isolated(None, "site_study", data.getvalue(), 1)
    except ValueError as exc:
        if str(exc) == "SITE_PLANTING_ROLES":
            raise Problem(
                422,
                "SITE_PLANTING_ROLES",
                "교목 수량표가 비교도에서만 발견됐습니다. 교목과 관목·초화 판본을 확인하세요.",
            ) from exc
        raise Problem(
            422, str(exc), "공통 참조와 단위, 도면 종류 및 읽기 한도를 확인하세요."
        ) from exc
    return checked("SiteLayers", result)


def outline_checks(trees, buildings):
    """Check only source symbol disks. Never infer clearance from a drawing symbol."""
    shapes = [
        (b["entity_id"], Polygon(b["geometry"]["rings"][0], b["geometry"]["rings"][1:]))
        for b in buildings
    ]
    result = []
    for t in trees:
        center = Point(t["xy"])
        radius = (t["symbol_m"] or 0) / 2
        for eid, shape in shapes:
            inside = shape.contains(center)
            overlap = max(0.0, radius - center.distance(shape.boundary))
            if inside or overlap > 1e-8:
                result.append(
                    {
                        "entity_id": eid,
                        "path": t["path"],
                        "center_inside": inside,
                        "symbol_overlap_m": overlap,
                    }
                )
    return result


def _drawings(records):
    return [
        {"role": role, **{k: r[k] for k in ("source_version_id", "sha256", "name")}}
        for role, r in zip(ROLES, records, strict=True)
    ]


def pins(db, project, revision, actor, binding):
    """Validate the immutable drawing set without running a parser under a write lock."""
    other = tuple(binding[role] for role in ROLES[1:])
    records, cid, matrix, _ = _context(db, project, actor, revision, other)
    return {
        "calibration_id": cid,
        "matrix": list(matrix),
        "drawings": _drawings(records),
    }


def review(project, revision, actor, other):
    with connect() as db:
        records, cid, matrix, buildings = _context(db, project, actor, revision, other)
    files = tuple(
        (r["source_version_id"], r["sha256"], r["storage_key"]) for r in records
    )
    with slots:
        layers = _layers(project, files, matrix)
    # Re-authorize after the potentially long parse without holding a DB connection.
    with connect() as db:
        _context(db, project, actor, revision, other)
    return {
        "scene_revision_id": revision,
        "calibration_id": cid,
        "matrix": list(matrix),
        "drawings": _drawings(records),
        "layers": layers,
        "checks": outline_checks(layers["trees"], buildings),
    }
