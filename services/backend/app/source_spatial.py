"""Reviewed source-to-project transforms and immutable review input versions."""

import math

from psycopg.types.json import Jsonb

from .store import Problem, checked, read_one


def fail(code, msg):
    raise Problem(422, code, msg)


def save_version(db, p, table, field, schema, doc):
    checked(schema, doc)
    row = db.execute(
        f"INSERT INTO {table}(project_id,id,document) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id",
        (p, doc[field], Jsonb(doc)),
    ).fetchone()
    if not row and read_one(db, table, "id", p, doc[field])["document"] != doc:
        raise Problem(409, "VERSION_EXISTS", "This version ID already identifies different data.")
    return doc


def fit(points, axis):
    if len(points) < 2:
        fail("CALIBRATION_REQUIRED", "Enter two distinct control points.")
    sign = -1 if axis == "y_down" else 1
    a, b = points[:2]
    dx = b["source"][0] - a["source"][0]
    dy = sign * (b["source"][1] - a["source"][1])
    tx = b["target"][0] - a["target"][0]
    ty = b["target"][1] - a["target"][1]
    norm = dx * dx + dy * dy
    if norm <= 1e-18 or tx * tx + ty * ty <= 1e-18:
        fail("INVALID_CONTROL_POINTS", "Control points must be distinct in both frames.")
    c = (dx * tx + dy * ty) / norm
    s = (dx * ty - dy * tx) / norm
    x, y = a["source"]
    X, Y = a["target"]
    m = [c, -s * sign, X - c * x + s * sign * y, s, c * sign, Y - s * x - c * sign * y, 0, 0, 1]
    residual = math.sqrt(
        sum(math.dist(project_xy(m, v["source"]), v["target"]) ** 2 for v in points) / len(points)
    )
    return m, residual


def project_xy(m, xy):
    x, y = xy
    return [m[0] * x + m[1] * y + m[2], m[3] * x + m[4] * y + m[5]]


def calibration(db, p, body):
    checked("Calibration", body)
    sid = body["source_version_id"]
    source = read_one(db, "source_versions", "id", p, sid)["document"]
    sheet = body.get("page")
    if source["kind"] == "csv":
        fail("NON_SPATIAL_SOURCE", "CSV records have row and column locations, not spatial control points.")
    if source["kind"] == "pdf":
        if (
            sheet is None
            or not db.execute(
                "SELECT 1 FROM evidence WHERE project_id=%s AND source_version_id=%s AND document->>'page'=%s LIMIT 1",
                (p, sid, str(sheet)),
            ).fetchone()
        ):
            fail("INVALID_CALIBRATION_PAGE", "Choose one parsed PDF page for these control points.")
    elif sheet is not None:
        fail("INVALID_CALIBRATION_PAGE", "Page binding applies to PDF files only.")
    read_one(db, "frames", "id", p, body["frame_version_id"])
    if (
        body["model"] != "similarity_2d"
        or body["status"] != "confirmed"
        or not body.get("control_points")
        or "source_axis" not in body
    ):
        fail(
            "CALIBRATION_REQUIRED",
            "Confirm a 2D similarity using source and project control points.",
        )
    if len(body["control_points"]) > 100:
        fail("INVALID_CONTROL_POINTS", "Too many control points.")
    for pt in body["control_points"]:
        if not all(math.isfinite(v) and abs(v) < 1e12 for xy in pt.values() for v in xy):
            fail("INVALID_CONTROL_POINTS", "Control coordinates must be finite.")
    mat, res = fit(body["control_points"], body["source_axis"])
    if len(body["matrix_row_major"]) != 9 or not all(
        math.isclose(a, b, abs_tol=1e-8) for a, b in zip(mat, body["matrix_row_major"])
    ):
        fail("CALIBRATION_MISMATCH", "Transform differs from control points.")
    for eid in body["evidence_ids"]:
        anchor = read_one(db, "evidence", "id", p, eid)
        if anchor["source_version_id"] != sid or (sheet and anchor["document"]["page"] != sheet):
            fail("CROSS_PROJECT_REFERENCE", "Control point evidence belongs to another source.")
    return save_version(
        db,
        p,
        "calibrations",
        "calibration_version_id",
        "Calibration",
        {**body, "matrix_row_major": mat, "residual_m": res},
    )


def mapping(db, p, body):
    from .editing import SHAPES

    checked("MappingProfile", body)
    if (
        body.get("source_version_id")
        and read_one(db, "source_versions", "id", p, body["source_version_id"])["document"]["kind"]
        != body["source_kind"]
    ):
        fail("INVALID_MAPPING", "Mapping must match its source format.")
    entries = body["entries"]
    decisions = body.get("height_zone_decisions", [])
    if decisions and (
        body["source_kind"] != "dxf"
        or not body.get("source_version_id")
        or not any(row["target_field"] == "building" for row in entries)
        or len({d["handle"] for d in decisions}) != len(decisions)
    ):
        fail("INVALID_MAPPING", "Bind each height decision to one building and DXF version.")
    if body["source_kind"] == "dxf":
        from .cad_review import validate_profile

        validate_profile(body)
    else:
        cad_fields = {"cad_selector", "catalog_item_id", "cad_evidence_keys"}
        if body.get("cad_schedule_rows") or any(cad_fields.intersection(v) for v in entries):
            fail("INVALID_MAPPING", "CAD evidence and selectors require a DXF mapping.")
        if len({v["source_path"] for v in entries}) != len(entries) or any(
            v["target_field"] not in SHAPES for v in entries
        ):
            fail("INVALID_MAPPING", "Choose one registered object type per source layer.")
    return save_version(db, p, "mapping_profiles", "mapping_profile_id", "MappingProfile", body)


def manifest(db, p, body):
    checked("SourceManifest", body)
    if body["project_id"] != p:
        fail("CROSS_PROJECT_REFERENCE", "Source manifest project mismatch.")
    read_one(db, "frames", "id", p, body["frame_version_id"])
    ids = body["source_version_ids"]
    for sid in ids:
        read_one(db, "source_versions", "id", p, sid)
    for bundle_id in body.get("cad_bundle_ids", []):
        bundle = read_one(db, "cad_bundles", "id", p, bundle_id)["document"]
        if not {d["source_version_id"] for d in bundle["drawings"]}.issubset(ids):
            fail("SOURCE_MANIFEST_REQUIRED", "Pin every drawing source in the reviewed bundle.")
        if not {d["calibration_version_id"] for d in bundle["drawings"]
                if d.get("calibration_version_id")}.issubset(body["calibration_version_ids"]):
            fail("FRAME_MISMATCH", "Pin each drawing registration in the same review frame.")
    sources = set()
    for cid in body["calibration_version_ids"]:
        v = read_one(db, "calibrations", "id", p, cid)["document"]
        if (
            v["source_version_id"] not in ids
            or v["frame_version_id"] != body["frame_version_id"]
            or (v["source_version_id"], v.get("page")) in sources
        ):
            fail("FRAME_MISMATCH", "Pin one matching calibration per source and PDF page.")
        sources.add((v["source_version_id"], v.get("page")))
    mapped = set()
    for mid in body["mapping_profile_versions"]:
        if (
            mid == "synthetic_manual_v1"
            and db.execute(
                "SELECT 1 FROM source_manifests WHERE project_id=%s AND document->'mapping_profile_versions' ? %s LIMIT 1",
                (p, mid),
            ).fetchone()
        ):
            continue
        profile = read_one(db, "mapping_profiles", "id", p, mid)["document"]
        sid = profile.get("source_version_id")
        if sid:
            if sid not in ids or sid in mapped:
                fail("INVALID_MAPPING", "Pin one reviewed mapping per source.")
            mapped.add(sid)
    return save_version(
        db, p, "source_manifests", "source_manifest_version_id", "SourceManifest", body
    )


def geometry(m, g):
    if g["type"] == "point":
        return {"type": "point", "coordinates": project_xy(m, g["coordinates"])}
    if g["type"] == "polyline":
        return {"type": "polyline", "coordinates": [project_xy(m, pt) for pt in g["coordinates"]]}
    return {"type": "polygon", "rings": [[project_xy(m, pt) for pt in ring] for ring in g["rings"]]}
