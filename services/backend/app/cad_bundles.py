"""Resolve only explicitly approved DXF versions; XREF path strings never reach filesystem APIs."""

import math
import posixpath
import re
import unicodedata

from psycopg.types.json import Jsonb

from .adapters import INSTANCE_READERS
from .cad_store import MAX_GRAPH_PATHS, source
from .cad_units import declarations, requires_review
from .source_spatial import project_xy
from .store import Problem, checked, read_one


def alias_key(name):
    name = unicodedata.normalize("NFC", name.replace(chr(92), "/"))
    if (
        not name
        or name.startswith("/")
        or name.endswith("/")
        or ".." in name.split("/")
        or re.search(r'[\x00-\x1f:<>"|?*]', name)
    ):
        return None
    normalized = posixpath.normpath(name)
    if normalized == ".":
        return None
    return normalized.casefold()


def _cycle(owner, target, attached_edges):
    stack, visited = [target], set()
    while stack:
        node = stack.pop()
        if node == owner:
            return True
        if node not in visited:
            visited.add(node)
            stack.extend(attached_edges.get(node, ()))
    return False


def _calibration(db, project, cid, sid, unit):
    if cid is None:
        return None
    cal = read_one(db, "calibrations", "id", project, cid)["document"]
    if (
        cal["source_version_id"] != sid
        or cal["status"] != "confirmed"
        or cal["source_unit"] != unit
        or cal.get("source_axis") != "y_up"
    ):
        raise Problem(
            422,
            "FRAME_MISMATCH",
            "Pin a confirmed calibration of this source and its declared units.",
        )
    return cal


def _drawing(db, project, drawing):
    sid = drawing["source_version_id"]
    src = source(db, project, sid)
    result = read_one(db, "import_results", "id", project, drawing["import_result_id"])[
        "document"
    ]
    if (
        src["kind"] != "dxf"
        or result["source_version_id"] != sid
        or result.get("adapter_version") not in INSTANCE_READERS
    ):
        raise Problem(
            422, "CAD_SOURCE_MISMATCH", "Pin the instance-mode import of this DXF."
        )
    cid = drawing.get("conversion_id")
    if cid and read_one(db, "cad_conversions", "id", project, cid)["derived_id"] != sid:
        raise Problem(
            422,
            "CAD_SOURCE_MISMATCH",
            "The conversion does not produce this DXF version.",
        )
    cal = _calibration(
        db, project, drawing.get("calibration_version_id"), sid, result["source_unit"]
    )
    native = [u for _, _, u in declarations(db, project, [sid])]
    if requires_review(result["source_unit"], native, cal):
        return (None, None), result["source_unit"], result["adapter_version"]
    return (
        (result.get("metres_per_unit"), cal),
        result["source_unit"],
        result["adapter_version"],
    )


def _display(ref, owner, target, tolerance):
    if ref["space"] == "paper":
        return
    factor, owner_cal = owner
    if owner_cal:
        a, b, c, d, e, f = owner_cal["matrix_row_major"][:6]
    elif factor:
        a, b, c, d, e, f = factor, 0, 0, 0, factor, 0
    else:
        ref["status"] = "registration_required"
        return
    m = ref["transform"]
    if abs(m[8]) > 1e-12 or abs(m[9]) > 1e-12:
        # The XY position depends on source Z; a two-dimensional registration
        # and reference points at Z=0 cannot establish this placement.
        ref["status"] = "registration_required"
        return
    affine = [
        a * m[0] + b * m[1],
        a * m[4] + b * m[5],
        a * m[12] + b * m[13] + c,
        d * m[0] + e * m[1],
        d * m[4] + e * m[5],
        d * m[12] + e * m[13] + f,
    ]
    ref["display_transform"] = affine
    ref["status"] = "registration_required"
    _, target_cal = target
    if not (
        owner_cal
        and target_cal
        and owner_cal["frame_version_id"] == target_cal["frame_version_id"]
    ):
        return
    controls = target_cal["control_points"]
    errors = [
        math.dist(project_xy(affine, cp["source"]), cp["target"]) for cp in controls
    ]
    if not errors:
        return
    worst = max(
        *errors, owner_cal["residual_m"] or 0.0, target_cal["residual_m"] or 0.0
    )
    ref["registration_error_m"] = worst
    if tolerance is None or worst > tolerance:
        return
    # Collinear controls can miss an entire dimension of a shear, reflection,
    # or nonuniform scale. A registered similarity needs agreement off that line.
    same_linear = all(
        math.isclose(
            affine[i], target_cal["matrix_row_major"][i], rel_tol=1e-9, abs_tol=1e-12
        )
        for i in (0, 1, 3, 4)
    )
    if not same_linear:
        x, y = controls[0]["source"]
        vectors = [(cp["source"][0] - x, cp["source"][1] - y) for cp in controls[1:]]
        if not any(
            abs(dx * vy - dy * vx) > 1e-9 * math.hypot(dx, dy) * math.hypot(vx, vy)
            for dx, dy in vectors
            for vx, vy in vectors
        ):
            return
    ref["status"] = "resolved"


def register_bundle(db, project, actor, body):
    checked("CadBundleRequest", body)
    aliases, metrics, drawings, units, readers = {}, {}, {}, {}, {}
    for drawing in body["drawings"]:
        key = alias_key(drawing["alias"])
        sid = drawing["source_version_id"]
        if key is None:
            raise Problem(
                422,
                "CAD_UNSAFE_ALIAS",
                "Choose a relative filename inside the approved bundle.",
            )
        if key in aliases or sid in drawings:
            raise Problem(
                422,
                "CAD_AMBIGUOUS_ALIAS",
                "Give every source version one unique bundle path.",
            )
        aliases[key], drawings[sid] = sid, drawing
        metrics[sid], units[sid], readers[sid] = _drawing(db, project, drawing)
    overrides = {}
    for override in body.get("placement_calibrations", []):
        key = (override["owner_source_version_id"], tuple(override["insert_path"]))
        if key in overrides:
            raise Problem(
                422,
                "CAD_AMBIGUOUS_PLACEMENT",
                "Choose one calibration per insertion path.",
            )
        overrides[key] = override
    calibration_cache = {}
    placements, edges = [], {}
    for sid, drawing in drawings.items():
        row = db.execute(
            "SELECT reference_graph FROM cad_definition_sets WHERE project_id=%s AND source_id=%s AND reader_version=%s",
            (project, sid, readers[sid]),
        ).fetchone()
        if not row:
            raise Problem(
                422,
                "CAD_DEFINITIONS_REQUIRED",
                "Complete the instance-mode import before binding references.",
            )
        owner_dir = posixpath.dirname(alias_key(drawing["alias"]))
        for leaf in row["reference_graph"]:
            key = alias_key(leaf["reference_name"])
            target = aliases.get(posixpath.join(owner_dir, key)) if key else None
            ref = {
                **leaf,
                "owner_source_version_id": sid,
                "target_source_version_id": target,
                "status": "unsafe_path"
                if not key
                else "missing"
                if target is None
                else "resolved",
            }
            override = overrides.pop((sid, tuple(leaf["insert_path"])), None)
            if override and (
                not target
                or ref["space"] != "model"
                or target != override["target_source_version_id"]
            ):
                raise Problem(
                    422,
                    "CAD_PLACEMENT_SCOPE",
                    "Bind the model placement to its resolved target source.",
                )
            if target:
                target_metrics = metrics[target]
                if override:
                    cid = override["calibration_version_id"]
                    pair = (target, cid)
                    if pair not in calibration_cache:
                        override_cal = _calibration(
                            db, project, cid, target, units[target]
                        )
                        native = [u for _, _, u in declarations(db, project, [target])]
                        if requires_review(units[target], native, override_cal):
                            raise Problem(
                                422, "CAD_SCALE_REVIEW",
                                "Verify the scale with an independent point for this placement.",
                            )
                        calibration_cache[pair] = override_cal
                    cal = calibration_cache[pair]
                    parent = metrics[sid][1]
                    if (
                        not parent
                        or cal["frame_version_id"] != parent["frame_version_id"]
                    ):
                        raise Problem(
                            422,
                            "FRAME_MISMATCH",
                            "Control points must use the registered parent frame.",
                        )
                    target_metrics = (target_metrics[0], cal)
                    ref["calibration_version_id"] = cid
                _display(
                    ref,
                    metrics[sid],
                    target_metrics,
                    body.get("registration_tolerance_m"),
                )
                if ref["xref_mode"] == "attach" and ref["space"] == "model":
                    edges.setdefault(sid, set()).add(target)
            placements.append(ref)
            if len(placements) > MAX_GRAPH_PATHS:
                raise Problem(
                    422, "DXF_RESOURCE_LIMIT", "The bundle has too many placements."
                )
    if overrides:
        raise Problem(
            422,
            "CAD_PLACEMENT_SCOPE",
            "Some calibration overrides have no matching reference placement.",
        )
    for ref in placements:
        target = ref["target_source_version_id"]
        if (
            target
            and ref["space"] == "model"
            and _cycle(ref["owner_source_version_id"], target, edges)
        ):
            ref["status"] = "cycle"
    # Missing files, inaccurate registration, or uncalibrated drawings keep quantitative results gated.
    ready = (
        all(cal for _, cal in metrics.values())
        and len({cal["frame_version_id"] for _, cal in metrics.values() if cal}) == 1
        and all(ref["status"] == "resolved" for ref in placements)
    )
    doc = checked(
        "CadBundle",
        {
            **body,
            "project_id": project,
            "registered_by": actor,
            "placements": placements,
            **(
                {"reader_versions": readers}
                if any(v != 3 for v in readers.values())
                else {}
            ),
            "registration_status": "confirmed" if ready else "review_required",
        },
    )
    bid = body["bundle_id"]
    inserted = db.execute(
        "INSERT INTO cad_bundles VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id",
        (project, bid, Jsonb(doc)),
    ).fetchone()
    if not inserted:
        if read_one(db, "cad_bundles", "id", project, bid)["document"] != doc:
            raise Problem(409, "VERSION_EXISTS", "Choose a new bundle version.")
        return doc
    with db.cursor() as cur:
        cur.executemany(
            "INSERT INTO cad_bundle_members VALUES (%s,%s,%s,%s,%s,%s)",
            [
                (
                    project,
                    bid,
                    sid,
                    d["import_result_id"],
                    d.get("conversion_id"),
                    d.get("calibration_version_id"),
                )
                for sid, d in drawings.items()
            ],
        )
    return doc
