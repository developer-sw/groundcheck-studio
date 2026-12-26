"""Keep a DXF declaration distinct from a reviewed conversion and surveyed scale."""

import math

from .source_spatial import project_xy
from .store import Problem

CHECK_LIMIT_M = 0.01
HOLD = "CAD_SCALE_REVIEW: 단위 또는 검산 근거가 불충분합니다. 보정점 2개와 직선 밖 독립 검산점(오차 0.01 m 이하)이 필요합니다."


def declarations(db, project, source_ids):
    return [
        (row["derived_id"], row["id"], row["native"])
        for row in db.execute(
            """SELECT derived_id, id, document->>'source_unit' AS native
               FROM cad_conversions WHERE project_id=%s AND derived_id=ANY(%s)
               ORDER BY derived_id,id""",
            (project, list(source_ids)),
        )
    ]


def check_error(cal):
    """Only the first two pairs fit a similarity. Never count them as independent checks."""
    points = (cal or {}).get("control_points") or []
    if len(points) < 3:
        return None
    (x, y), (u, v) = (p["source"] for p in points[:2])
    dx, dy = u - x, v - y
    if not any(
        abs(dx * (b - y) - dy * (a - x))
        > 1e-9 * math.hypot(dx, dy) * math.hypot(a - x, b - y)
        for a, b in (p["source"] for p in points[2:])
    ):
        return None
    return max(
        math.dist(project_xy(cal["matrix_row_major"], p["source"]), p["target"])
        for p in points[2:]
    )


def requires_review(unit, native, cal):
    error = check_error(cal)
    if len((cal or {}).get("control_points") or []) > 2:
        return error is None or error > CHECK_LIMIT_M + 1e-9
    if unit and unit != "unknown" and not unit.startswith("INSUNITS_") and all(
        original == unit for original in native
    ):
        return False
    return True


def held_anchors(db, project, ids):
    """Recheck at Preview/Apply and measurement even if an audit arrived after parsing."""
    if not ids:
        return set()
    held = set()
    for row in db.execute(
        """SELECT array_agg(e.id) AS anchors, r.document->>'source_unit' AS unit,
                  array_agg(DISTINCT c.document->>'source_unit') FILTER (WHERE c.id IS NOT NULL) AS native,
                  cal.document AS calibration
           FROM evidence e
           JOIN source_versions s ON s.project_id=e.project_id AND s.id=e.source_version_id
           JOIN import_results r ON r.project_id=e.project_id AND r.id=e.document->>'import_result_id'
           LEFT JOIN cad_conversions c ON c.project_id=e.project_id AND c.derived_id=s.id
           LEFT JOIN calibrations cal ON cal.project_id=e.project_id AND cal.id=r.document->>'calibration_version_id'
           WHERE e.project_id=%s AND e.id=ANY(%s) AND s.document->>'kind'='dxf'
           GROUP BY r.id,r.document->>'source_unit',cal.document""",
        (project, list(ids)),
    ):
        if requires_review(row["unit"], row["native"] or [], row["calibration"]):
            held.update(row["anchors"])
    return held


def require_import_scale(db, project, ids):
    if held_anchors(db, project, ids):
        raise Problem(422, "CAD_SCALE_REVIEW", HOLD)
