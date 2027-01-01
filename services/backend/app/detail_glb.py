"""Review-only building, facade and landscape model from one pinned snapshot."""

import numpy as np
from shapely.errors import GEOSException

from . import detail_routes, export_geometry, wall_review
from .building_height import resolve_building
from .detail_facades import add_facades
from .detail_ground import add_ground
from .detail_lines import PLAN_ENCODING, add_lines
from .detail_mesh import MAX_BYTES, Document, require_budget, valid
from .detail_objects import fixtures, trees
from .store import Problem

GENERATOR = "groundcheck-detail-v2"


def _building(doc, entity):
    paths = entity["geometry"]["rings"]
    x, y = paths[0][0]
    # Use the same first exterior vertex for every zone. Moving each zone
    # independently would break step seams on conversion to Float32.
    if zones := entity.get("height_zones"):
        vertices, meta = export_geometry._zone_triangles(entity, x, y)
        base = zones["base_m"]
        pieces = zones["zones"]
        groups = []
        for face in meta["face_ranges"]:
            i = face["start"]
            groups.append((face, vertices[i : i + face["count"]]))
        archive = {"height_zones": meta["height_zones"], "volume_m3": meta["volume_m3"]}
    else:
        resolved = resolve_building(entity)
        height = resolved["height_m"]
        if not height or height < 0:
            raise Problem(
                422, "DETAIL_HEIGHT_REQUIRED", "건물의 승인된 높이를 확인하세요."
            )
        base = resolved["base_m"] or 0
        pieces = [{"zone_id": None, "evidence_ids": resolved["evidence_ids"]}]
        vertices = export_geometry.building_triangles(paths, height, MAX_BYTES)
        parts = {"roof": [], "floor": [], "exterior": []}
        for i in range(0, len(vertices), 3):
            tri = vertices[i : i + 3]
            heights = {p[1] for p in tri}
            kind = (
                "roof"
                if heights == {height}
                else "floor"
                if heights == {0}
                else "exterior"
            )
            parts[kind].extend(tri)
        groups = [
            ({"kind": k, "zone_id": None, "boundary_id": None}, points)
            for k, points in parts.items()
        ]
        archive = {"building_height": resolved}
    materials = {
        "roof": doc.material("Roof | matte", "#c7c8c4"),
        "floor": doc.material("Slab", "#c2beb6"),
        "exterior": doc.material("Wall | render", "#dedbd2"),
        "step": doc.material("Wall | return", "#dedbd2"),
    }
    for i, piece in enumerate(pieces, 1):
        primitives = []
        for face, points in groups:
            if face["zone_id"] != piece["zone_id"]:
                continue
            valid(points)
            array = np.asarray(points)
            valid(np.max(np.linalg.norm(array.astype("<f4") - array, axis=1)) <= 0.0001)
            ids = np.arange(len(array)).reshape(-1, 3)
            info = {k: face[k] for k in ("kind", "zone_id", "boundary_id")}
            primitives.append(doc.primitive(array, ids, materials[face["kind"]], info))
        name = entity["label"] + " · " + str(i)
        doc.node(
            name,
            doc.mesh(name, primitives),
            doc.position([x, y], base),
            {
                "kind": "zone",
                "entity_id": entity["entity_id"],
                "building": entity["label"],
                "zone": i,
                "zone_id": piece["zone_id"],
                "evidence_ids": piece["evidence_ids"],
                "base_m": base,
                "height_m": piece["floors"] * piece["floor_height_m"]
                if zones
                else height,
                "height_state": "assumed" if zones else resolved["height_state"],
            },
        )
    return {
        **{
            k: entity[k]
            for k in (
                "entity_id",
                "label",
                "properties",
                "geometry",
                "vertical",
                "evidence_ids",
            )
        },
        **archive,
    }


def _anchors(snap, buildings):
    """Copy only the building anchors. Never embed download links or storage keys."""
    refs = {eid for entity in buildings for eid in entity["evidence_ids"]}
    records = []
    for row in snap.get("evidence", []):
        if row["evidence_id"] not in refs:
            continue
        feature = snap.get("cad_elements", {}).get(row.get("candidate_id")) or {}
        # The adopted geometry is stored on the building. Keep the source's
        # original flag and proposed repair alongside it, never rewrite it.
        review = feature.get("building_review", {})
        records.append(
            {
                **{
                    key: row[key]
                    for key in (
                        "evidence_id",
                        "source_version_id",
                        "locator",
                        "quote",
                        "candidate_id",
                        "import_result_id",
                    )
                    if key in row
                },
                **{
                    key: feature[key]
                    for key in (
                        "entity_type",
                        "handle",
                        "path",
                        "closed",
                        "source_anchor",
                    )
                    if key in feature
                },
                **(
                    {
                        "building_review": {
                            key: review[key]
                            for key in (
                                "numbers",
                                "floors",
                                "number_evidence_ids",
                                "floor_evidence_ids",
                                "closure",
                                "zone_decision",
                                "duplicate_count",
                            )
                            if key in review
                        }
                    }
                    if review
                    else {}
                ),
            }
        )
    return sorted(records, key=lambda a: a["evidence_id"])


def glb(snap, facades, site=None, *, lines=None, exterior=None):
    """Encode the approved CAD design only, independent of the transient view."""
    scene = snap["docs"]["scene"]
    context = snap["context"]
    revision = context["scene_revision_id"]
    manifest = snap["detail_manifest"]
    annex = site["layers"].get("annex") if site else None
    if annex or "annex" in manifest:
        from . import route_plan, site_street, site_surfaces
        from .detail_annex import appearance
        from .site_editions import ANNEX_VIEW
        from .site_equipment import complete

        if (
            not annex
            or annex.get("edition") != ANNEX_VIEW
            or not complete(site["layers"])
            or not site_street.complete(site["layers"])
            or not site_surfaces.complete(site["layers"])
            or not route_plan.complete(site["layers"])
        ):
            raise Problem(
                503,
                "SITE_PLAN_VERSION",
                "부대시설 판독기와 발급 워커의 버전을 확인하세요.",
            )

        if (
            manifest.get("annex_appearance") != appearance()
            or manifest.get("annex")
            != {
                "edition": ANNEX_VIEW,
                "binding_sha256": site.get("binding_sha256"),
                "origins": annex.get("origins"),
            }
            or site["drawings"] != manifest.get("source_versions")
            or site.get("review_context_id") != context["review_context_id"]
        ):
            raise Problem(
                409, "SNAPSHOT_MISMATCH", "부대시설 원문과 출력 판본이 다릅니다."
            )
    if (
        manifest["generator"] != GENERATOR
        or manifest["scene_revision_id"] != revision
        or scene["scene_revision_id"] != revision
        or facades["scene_revision_id"] != revision
        or (lines is not None) != ("building_lines" in manifest)
        or (exterior is not None) != ("exterior" in manifest)
        or (
            "plan_encoding" in manifest
            and (lines is None or manifest["plan_encoding"] != PLAN_ENCODING)
        )
        or (
            "wall_edition" in manifest
            and (not lines or manifest["wall_edition"] != wall_review.EDITION)
        )
        or (
            lines is not None
            and any(
                b.get("wall_review", {}).get("edition") != manifest.get("wall_edition")
                for b in lines["buildings"]
                if b.get("source") or "wall_review" in b
            )
        )
        or (
            exterior is not None
            and (
                not lines
                or not site
                or exterior["project_id"] != snap["project_id"]
                or exterior["scene_revision_id"] != revision
                or exterior["review_context_id"] != context["review_context_id"]
                or exterior["binding_sha256"] != site.get("binding_sha256")
                or exterior["edition"] != manifest["exterior"]["edition"]
                or exterior["drawings"] != site["drawings"][:2]
            )
        )
        or (
            lines is not None
            and (
                lines["scene_revision_id"] != revision
                or lines["edition"] != manifest["building_lines"]["edition"]
                or lines["project_id"] != snap["project_id"]
            )
        )
        or (site is not None and site["scene_revision_id"] != revision)
        or (site is None) != (manifest.get("site_sha256") is None)
    ):
        raise Problem(
            409, "SNAPSHOT_MISMATCH", "상세 출력의 원문과 장면 판본이 다릅니다."
        )
    items = {
        e["entity_id"]: e
        for e in scene["entities"]
        if e.get("cad_class") == "building"
        and e["kind"] == "building"
        and e["geometry"]["type"] == "polygon"
        and not e.get("derived_mesh_asset_id")
    }
    if not items:
        raise Problem(422, "DETAIL_BUILDING_REQUIRED", "검토한 CAD 건물이 없습니다.")
    if not items.keys() <= {b["entity_id"] for b in facades["buildings"]}:
        raise Problem(409, "SNAPSHOT_MISMATCH", "건물과 외관 판독의 대상이 다릅니다.")
    x0, y0, x1, y1 = export_geometry.extent(items.values())
    metadata = {
        "scene_revision_id": revision,
        "review_context_id": context["review_context_id"],
        "frame_version_id": scene.get("frame_version_id"),
        "detail_manifest": manifest,
        "unit": "m",
        "axes": "[project_x - origin_x, height, origin_y - project_y]",
        "source_anchors": _anchors(snap, items.values()),
        "display_assumptions": [
            "Review model only. Use adopted storey assumptions and a relative zero datum when no surveyed elevation is known.",
            "Architectural finishes, glazing, railings, growth forms and facility silhouettes are illustrative.",
            "Roof axes follow placed plan outlines. Posts, slats, materials and vertical dimensions are display assumptions, not scheduled quantities.",
            "Ground labels are not a terrain survey. No lighting, tree comparisons or temporary view controls are baked.",
        ],
        "site": None,
    }
    doc = Document(GENERATOR, [(x0 + x1) / 2, (y0 + y1) / 2], metadata)
    try:
        doc.scene["extras"]["buildings"] = [_building(doc, e) for e in items.values()]
        stacks = {
            (b["entity_id"], s["band_id"], s["piece_id"]): s
            for b in (lines or {}).get("buildings", [])
            for s in b.get("wall_review", {}).get("stacks", [])
        }
        add_facades(doc, facades["buildings"], items, stacks=stacks)
        if site is not None:
            layers = site["layers"]
            coverage = detail_routes.ExteriorIndex(exterior if annex else None)
            require_budget(len(layers["trees"]) + len(layers["fixtures"]) <= 15000)
            doc.scene["extras"]["site"] = {
                **{k: site[k] for k in ("calibration_id", "matrix", "drawings")},
                "layers": {
                    k: v for k, v in layers.items() if k not in ("trees", "annex")
                },
                "held_trees": trees(doc, layers),
                **add_ground(doc, layers, coverage),
            }
            fixtures(doc, layers)
            if annex:
                from .detail_annex import add_annex

                add_annex(doc, annex)
                detail_routes.issue(doc, annex["routes"], coverage)
        unavailable = set()
        if lines is not None:
            if items.keys() != {b["entity_id"] for b in lines["buildings"]}:
                raise Problem(409, "SNAPSHOT_MISMATCH", "원선과 출력 건물이 다릅니다.")
            if not any(b["paths"] for b in lines["buildings"]):
                raise Problem(
                    422,
                    "NO_PLAN_LINES",
                    "이 판본에 내보낼 수 있는 건물 원선이 없습니다.",
                )
            unavailable = add_lines(doc, items, lines)
        if exterior is not None:
            from .detail_exterior import add_exterior

            add_exterior(doc, exterior, lines, unavailable=unavailable)
        return doc.encode()
    except (GEOSException, OverflowError, ValueError) as exc:
        raise Problem(
            422,
            "INVALID_GEOMETRY",
            "상세 출력에서 저장 정밀도와 원문 경계를 확인하세요.",
        ) from exc
