"""Project parser output into reviewable source evidence. Applying a scene is a separate command."""

import base64
import json
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

from psycopg.types.json import Jsonb

from . import cad_review, commands, editing, reimport, source_spatial
from .adapters import INSTANCE_READERS
from .source_objects import put_blob
from .store import Problem, checked, read_one, scene


def stable(*parts):
    return str(uuid5(NAMESPACE_URL, json.dumps(parts, ensure_ascii=False)))


def assets(db, p, source, frame, eid, item, m, zscale):
    if "canonical" not in item or "mesh" not in item:
        return None, None
    native = base64.b64decode(item["canonical"]["content_b64"], validate=True)
    render = json.dumps(item["mesh"], allow_nan=False, separators=(",", ":")).encode()
    values = []
    for tag, blob in (("ifc_shape", native), ("triangles", render)):
        key, sha = put_blob(p, "geometry", blob)
        aid = stable(eid, tag, sha)
        db.execute(
            "INSERT INTO geometry_assets VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (p, aid, source["source_version_id"], eid, frame, tag, sha, key),
        )
        values.append((aid, sha))
    item["attributes"].update(native_asset_id=values[0][0], display_mesh_id=values[1][0])
    if m is None or zscale is None:
        return None, None  # a planar calibration cannot establish unknown IFC Z units
    transform = [m[0], m[1], 0, m[2], m[3], m[4], 0, m[5], 0, 0, zscale, 0, 0, 0, 0, 1]
    return {
        "asset_id": values[0][0],
        "sha256": values[0][1],
        "format": "ifc_shape",
        "frame_version_id": frame,
        "native_to_local_matrix_row_major": transform,
        "quality": "needs_review",
        "verified_for": ["render"],
        "evidence_ids": [eid],
    }, values[1][0]


def source_anchor(source, jid, item):
    key = item["key"]
    return checked("EvidenceAnchor", {
        "evidence_id": stable(jid, "anchor", key),
        "source_version_id": source["source_version_id"],
        "locator_type": item["locator_type"], "page": item["page"],
        "quote": item["quote"], "locator": item["locator"],
        "verification": "candidate", "synthetic": source["synthetic"],
        "import_result_id": jid, "candidate_id": stable(jid, "candidate", key),
    })


def publish(db, job, parsed, *, seeded_anchors=None):
    from .import_jobs import heartbeat

    p, jid = job["project_id"], job["job_id"]
    inputs = read_one(db, "import_inputs", "job_id", p, jid)
    req = inputs["request"]
    source = read_one(db, "source_versions", "id", p, req["source_version_id"])["document"]
    sid = source["source_version_id"]
    ctx = read_one(db, "contexts", "review_context_id", p, job["review_context_id"])
    frame = read_one(db, "scenes", "scene_revision_id", p, ctx["scene_revision_id"])[
        "frame_version_id"
    ]
    factor = parsed["metres_per_unit"]
    m = [factor, 0, 0, 0, factor, 0, 0, 0, 1] if factor else None
    sheet = cal = None
    if req["calibration_version_id"]:
        cal = read_one(db, "calibrations", "id", p, req["calibration_version_id"])["document"]
        if cal["source_unit"] != parsed["unit"] or cal["source_axis"] != parsed["axis"]:
            raise Problem(422, "UNIT_MISMATCH", "Calibration uses different source coordinates.")
        m = cal["matrix_row_major"]
        sheet = cal.get("page")
    warnings = list(parsed["warnings"])
    if source["kind"] == "dxf":
        from .cad_units import HOLD, check_error, declarations, requires_review

        native = {u for _, _, u in declarations(db, p, [sid])}
        if requires_review(parsed["unit"], native, cal):
            m = None
            warnings.append(HOLD)
        if native and native != {parsed["unit"]}:
            warnings.append(f"원본 단위 {', '.join(sorted(native))} · DXF 단위 {parsed['unit']}")
        if (error := check_error(cal)) is not None:
            warnings.append(f"보정점 2개 제외 · 독립 검산 최대 오차 {error:.6g} m")
    mapping = {}
    profile = {}
    if req["mapping_profile_id"]:
        profile = read_one(db, "mapping_profiles", "id", p, req["mapping_profile_id"])["document"]
        mapping = {v["source_path"]: v["target_field"] for v in profile["entries"]}
    instances = (
        source["kind"] == "dxf" and inputs["adapter_version"] in INSTANCE_READERS
    )
    invalid = {}
    if instances:
        from . import cad_buildings
        from .cad_store import save_definitions

        save_definitions(
            db,
            p,
            sid,
            parsed["cad_definitions"],
            parsed["items"],
            version=inputs["adapter_version"],
        )
        rules = cad_review.index_rules(profile)
        source_items = {i["key"]: i for i in parsed["items"]}
        invalid = cad_review.topology_issues(db, parsed["items"])
        classified = {key: cad_review.classify(item, rules) for key, item in source_items.items()}
        for entry in profile.get("entries", ()):
            if entry["target_field"] in cad_review.CLOSURE_RULES:
                handle = entry["cad_selector"]["handle"]
                if (
                    handle not in source_items
                    or source_items[handle]["layer"] != entry["source_path"]
                    or classified[handle][0] != "building"
                ):
                    raise Problem(422, "INVALID_MAPPING", "Review the current building handle first.")
        buildings = cad_buildings.review(
            parsed["items"],
            [key for key, entry in classified.items() if entry[0] == "building"],
            invalid,
            lambda key: stable(jid, "anchor", key),
            entries=profile.get("entries", ()),
            matrix=m,
        )
        if buildings or profile.get("height_zone_decisions"):
            cad_buildings.review_zones(
                parsed, buildings, m, lambda key: stable(jid, "anchor", key), sid,
                req["calibration_version_id"], profile.get("height_zone_decisions", ()),
            )
        repairs = []
        for key, review in buildings.items():
            if review.closure:
                review.closure.update(
                    handle=key,
                    source_version_id=sid,
                    mapping_profile_id=req["mapping_profile_id"],
                    calibration_version_id=req["calibration_version_id"],
                    source_unit=parsed["unit"],
                )
                if review.closure["state"] in ("available", "requested"):
                    polygon = {"type": "polygon", "rings": [review.closure["ring"]]}
                    repairs.append({"key": key, "geometry": source_spatial.geometry(m, polygon)})
        for key in cad_review.topology_issues(db, repairs):
            buildings[key].warnings.add("BUILDING_CLOSURE_INVALID")
            buildings[key].closure.update(state="blocked", reason="BUILDING_CLOSURE_INVALID")
        catalog = read_one(db, "catalogs", "id", p, ctx["catalog_version_id"])["document"]
        catalog_types = {entry["catalog_item_id"]: entry["kind"] for entry in catalog["items"]}
    candidates = []
    drawing_anchors = []
    supported = spatial = text_count = 0
    last_beat = time.monotonic()
    for item in parsed["items"]:
        if seeded_anchors is None and time.monotonic() - last_beat > 3:
            heartbeat(job, "publishing")
            last_beat = time.monotonic()
        key = item["key"]
        anchor = source_anchor(source, jid, item)
        cid, eid = anchor["candidate_id"], anchor["evidence_id"]
        if seeded_anchors is None:
            values = (p, eid, sid, Jsonb(anchor))
            if source["kind"] == "dxf":
                drawing_anchors.append(values)
                if len(drawing_anchors) == 256:
                    with db.cursor() as cur:
                        cur.executemany("INSERT INTO evidence VALUES (%s,%s,%s,%s)", drawing_anchors)
                    drawing_anchors.clear()
            else:
                # IFC assets must be able to refer to their anchor immediately.
                db.execute("INSERT INTO evidence VALUES (%s,%s,%s,%s)", values)
        elif seeded_anchors.get(eid) != anchor:
            # A trusted pack writes its initial scene and all parsed anchors in one transaction.
            raise Problem(422, "PACK_ANCHOR_MISMATCH", "Seeded evidence differs from the parsed source.")
        transform = m if sheet is None or item["page"] == sheet else None
        canon, mesh = assets(db, p, source, frame, eid, item, transform, factor)
        # ImportCandidate validates both SourceFeature and SceneEntity recursively
        # below, after mapping and any additional building evidence are attached.
        feature = {k: item[k] for k in ("key", "label", "layer", "geometry")}
        feature.update(attributes=item.get("attributes", {}), evidence_id=eid)
        entity = None
        issues = []
        raw = item["geometry"]
        if raw or item["quote"]:
            supported += 1
        if item["quote"]:
            text_count += 1
        kind = mapping.get(item["layer"], "reference_proxy")
        catalog_id = None
        evidence_ids = [eid]
        properties = []
        height_zones = None
        label = item["label"]
        semantic = None
        if instances:
            kind, semantic, selected, issue = classified[key]
            catalog_id = selected.get("catalog_item_id")
            for evidence_key in selected.get("cad_evidence_keys", []):
                related = source_items.get(evidence_key)
                if not related or related["attributes"].get("cad_role") != "annotation":
                    raise Problem(422, "INVALID_MAPPING", "Choose annotation evidence from this drawing version.")
                related_id = stable(jid, "anchor", evidence_key)
                if related_id not in evidence_ids:
                    evidence_ids.append(related_id)
                if label == item["label"] and related["quote"]:
                    label = related["quote"][:120]
            if issue:
                issues.append(issue)
            if key in buildings:
                review = buildings[key]
                feature["attributes"] = {**feature["attributes"], "building_review": review.details()}
                if review.warnings:
                    issues.extend(sorted(review.warnings))
                    kind = None
                else:
                    (number,) = review.numbers
                    label = number + "동"
                    if review.closure:
                        # The immutable SourceFeature remains a polyline. Only
                        # the proposed SceneEntity may use the repaired face.
                        raw = {"type": "polygon", "rings": [review.closure["ring"]]}
                    height_zones = review.height_zones
                    if height_zones:
                        from .cad_zone_evidence import direct_evidence

                        evidence_ids.append(review.zone_proposal["insert"]["evidence_id"])
                        evidence_ids.extend(e["evidence_id"] for e in direct_evidence(review.zone_proposal))
                    else:
                        properties.append(review.floor_property())
                    evidence_ids = list(dict.fromkeys([eid, *review.number_ids, *review.floor_ids, *evidence_ids]))
            if key in invalid:
                kind = None
                issues.append("INVALID_GEOMETRY: " + invalid[key])
            if catalog_id is not None and kind not in editing.CATALOG_KINDS.get(catalog_types.get(catalog_id), set()):
                kind = None
                issues.append("INVALID_CATALOG_REFERENCE")
            warnings.extend(key + ": " + why for why in issues)
        if raw and transform and kind:
            if raw["type"] not in editing.SHAPES[kind]:
                issues.append("MAPPING_GEOMETRY_MISMATCH")
                warnings.append(key + ": MAPPING_GEOMETRY_MISMATCH")
            else:
                # IFC GUIDs identify the same logical element across file revisions. DXF
                # handles are local to a drawing lineage and may recur in unrelated files.
                lineage = "ifc" if source["kind"] == "ifc" else (source["kind"], source["name"])
                entity = {
                    "entity_id": stable(p, lineage, "element", key),
                    "kind": kind,
                    "geometry": source_spatial.geometry(transform, raw),
                    "type_schema_version": "1.0",
                    "layer_id": "source_" + stable(p, sid, item["layer"]),
                    "label": label,
                    "footprint_mode": "reference",
                    "vertical": {
                        "status": "unknown",
                        "z_min_m": None,
                        "z_max_m": None,
                        "note": "현장 높이 기준 미확인",
                    },
                    "properties": properties,
                    **({"height_zones": height_zones} if height_zones else {}),
                    "catalog_item_id": catalog_id,
                    "locked": False,
                    "evidence_ids": evidence_ids,
                    "canonical_geometry_asset": canon,
                    "derived_mesh_asset_id": mesh,
                    **({"cad_class": semantic, **cad_review.instance(item, sid, transform, semantic)} if instances else {}),
                }
                spatial += 1
        elif raw and not transform:
            issues.append("CALIBRATION_REQUIRED")
        candidates.append(
            checked(
                "ImportCandidate",
                {
                    "candidate_id": cid,
                    "import_result_id": jid,
                    "kind": "entity" if entity else "source_feature",
                    "entity": entity,
                    "requirement_candidate": None,
                    "feature": feature,
                    "warnings": issues,
                },
            )
        )
    result = checked(
        "ImportResult",
        {
            "import_result_id": jid,
            "adapter_version": inputs["adapter_version"],
            "project_id": p,
            "source_version_id": sid,
            "status": "partial" if warnings or parsed["unsupported_count"] else "needs_review",
            "supported_count": supported,
            "unsupported_count": parsed["unsupported_count"],
            "warnings": warnings,
            "calibration_required": m is None and source["kind"] != "csv",
            "candidate_entity_count": spatial,
            "candidate_requirement_count": 0,
            "text_count": text_count,
            "source_unit": parsed["unit"],
            "metres_per_unit": factor if m is not None else None,
            "axis": parsed["axis"],
            "calibration_version_id": req["calibration_version_id"],
            "mapping_profile_id": req["mapping_profile_id"],
            **({"cad_bundle_id": req["cad_bundle_id"]} if req.get("cad_bundle_id") else {}),
            **({"cad_schedule_rows": cad_review.schedule(profile["cad_schedule_rows"], parsed["items"],
                 lambda item: stable(jid, "anchor", item["key"]))} if instances and profile.get("cad_schedule_rows") else {}),
        },
    )
    db.execute("INSERT INTO import_results VALUES (%s,%s,%s)", (p, jid, Jsonb(result)))
    with db.cursor() as cur:
        if drawing_anchors:
            cur.executemany("INSERT INTO evidence VALUES (%s,%s,%s,%s)", drawing_anchors)
        cur.executemany(
            "INSERT INTO import_candidates VALUES (%s,%s,%s,%s)",
            [(p, c["candidate_id"], jid, Jsonb(c)) for c in candidates],
        )


def accept(db, p, jid, body):
    checked("AcceptImport", body)
    result = read_one(db, "import_results", "id", p, jid)["document"]
    if body["import_result_id"] != jid or not body["selected_candidate_ids"]:
        raise Problem(422, "INVALID_SELECTION", "Select spatial candidates from this import.")
    branch = read_one(db, "branches", "branch_id", p, "branch_main")
    if branch["active_review_context_id"] != body["base_review_context_id"]:
        raise Problem(409, "CONTEXT_CONFLICT", "Reload the branch before accepting candidates.")
    ctx = read_one(db, "contexts", "review_context_id", p, branch["active_review_context_id"])
    manifest = read_one(db, "source_manifests", "id", p, ctx["source_manifest_version_id"])[
        "document"
    ]
    if (
        result["source_version_id"] not in manifest["source_version_ids"]
        or (result.get("cad_bundle_id") and result["cad_bundle_id"] not in manifest.get("cad_bundle_ids", []))
        or (
            result["calibration_version_id"]
            and result["calibration_version_id"] not in manifest["calibration_version_ids"]
        )
        or (
            result["mapping_profile_id"]
            and result["mapping_profile_id"] not in manifest["mapping_profile_versions"]
        )
    ):
        raise Problem(
            409,
            "SOURCE_MANIFEST_REQUIRED",
            "Review and activate this source, calibration and mapping first.",
        )
    selected_calibration = (
        read_one(db, "calibrations", "id", p, result["calibration_version_id"])["document"]
        if result["calibration_version_id"]
        else {}
    )
    selected_page = selected_calibration.get("page")
    source_id = result["source_version_id"]
    source_kind = read_one(db, "source_versions", "id", p, source_id)["document"]["kind"]
    for cal_id in manifest["calibration_version_ids"]:
        cal = read_one(db, "calibrations", "id", p, cal_id)["document"]
        if (
            cal["source_version_id"] == result["source_version_id"]
            and cal.get("page") == selected_page
            and cal_id != result["calibration_version_id"]
        ):
            raise Problem(
                409, "SOURCE_MANIFEST_REQUIRED", "Reprocess using the active calibration."
            )
    for mid in manifest["mapping_profile_versions"]:
        if mid == "synthetic_manual_v1":
            continue
        profile = read_one(db, "mapping_profiles", "id", p, mid)["document"]
        if (
            profile.get("source_version_id") == result["source_version_id"]
            and mid != result["mapping_profile_id"]
        ):
            raise Problem(409, "SOURCE_MANIFEST_REQUIRED", "Reprocess using the active mapping.")
    added = []
    skipped = repairs = 0
    existing = {e["entity_id"]: e for e in scene(db, p, branch["head_revision_id"])["entities"]}
    for cid in body["selected_candidate_ids"]:
        entry = read_one(db, "import_candidates", "id", p, cid)
        entity = entry["document"]["entity"]
        if entry["result_id"] != jid or entity is None:
            raise Problem(
                422, "INVALID_SELECTION", "Evidence-only or foreign candidates cannot be placed."
            )
        if source_kind == "pdf":
            # Old results could contain an entity for every sheet even when only one
            # transform was measured. The original evidence is authoritative.
            eid = (entry["document"].get("feature") or {}).get("evidence_id")
            if not (
                selected_calibration.get("status") == "confirmed"
                and selected_calibration.get("source_version_id") == source_id
                and type(selected_page) is int
                and selected_page > 0
                and eid in entity["evidence_ids"]
                and db.execute(
                    """SELECT 1 FROM evidence WHERE project_id=%s AND id=%s AND source_version_id=%s
                       AND document->>'page'=%s AND document->>'import_result_id'=%s
                       AND document->>'candidate_id'=%s""",
                    (p, eid, source_id, str(selected_page), jid, cid),
                ).fetchone()
            ):
                raise Problem(
                    422,
                    "INVALID_CALIBRATION_PAGE",
                    "Reprocess this PDF sheet with its own confirmed calibration.",
                )
        command = {"type": "add_entity", "entity": entity, "requirement_ids": []}
        if current := existing.get(entity["entity_id"]):
            if reimport.same_building(db, p, current, entry["document"]):
                skipped += 1
                continue
            prior = reimport.placed_candidate(db, p, branch["head_revision_id"], current)
            command.update(
                type="update_imported_entity",
                previous_candidate_id=prior["candidate_id"],
                candidate_id=cid,
            )
        feature = entry["document"].get("feature") or {}
        review = feature.get("attributes", {}).get("building_review", {})
        if review.get("closure", {}).get("state") == "requested":
            repairs += 1
        added.append(command)
    if not added:
        raise Problem(409, "SOURCE_ELEMENT_EXISTS", "The selected buildings are already placed.")
    reason = "사용자가 검수한 원본 요소 반입"
    if repairs:
        reason += f" · 열린 외곽선 끝점 병합 {repairs}건"
    if skipped:
        reason += f" · 기존 건물 {skipped}건 유지"
    change = checked(
        "ChangeSet",
        {
            "change_set_id": str(uuid4()),
            "origin": "import",
            "project_id": p,
            "branch_id": branch["branch_id"],
            "base_scene_revision_id": branch["head_revision_id"],
            "base_review_context_id": ctx["review_context_id"],
            "commands": added,
            "evidence_ids": [v["entity"]["evidence_ids"][0] for v in added],
            "reason": reason,
        },
    )
    editing.edit(db, p, change)
    return commands.store_change(db, p, change)
