"""Read-only plan evidence, scoped to an immutable source placement and scene."""

import hashlib
import json
from collections import defaultdict
from functools import lru_cache

from . import (
    cad_facades,
    cad_store,
    cad_units,
    facade_review,
    import_jobs,
    source_objects,
    wall_review,
)
from .adapters import INSTANCE_READERS
from .building_height import resolve_building
from .building_line_geometry import MAX_EDGES, MAX_PAIRS, analyze, placed_path
from .cad_height_lines import EvidenceLimit
from .import_review import stable
from .parse_cache import ParseCache
from .review_snapshot import source_access
from .store import Problem, checked, digest, scene

EDITION = "cad-plan-lines-v2"
_views = ParseCache(budget=12 * 1024 * 1024, limit=8)


@lru_cache(maxsize=4)
def _read(
    project, source, sha, storage_key, reader, definitions, edition, outlines=None
):
    # Cache only immutable source coordinates in this layer. Recheck source
    # access before looking up a placed and versioned result in _views.
    data = source_objects.get_blob(storage_key)
    if hashlib.sha256(data).hexdigest() != sha:
        raise Problem(503, "STORAGE_INTEGRITY", "Source hash mismatch.")
    try:
        return import_jobs.parse_isolated(
            None,
            "building_lines",
            data,
            reader,
            definitions=definitions
            if outlines is None
            else {"blocks": definitions, "outlines": outlines},
        )
    except ValueError as exc:
        raise Problem(
            422, "INVALID_GEOMETRY", "도면의 원선 판독을 완료하지 못했습니다."
        ) from exc


def lineage(db, project, source_ids):
    """A conversion identifies files. It does not attest to every native handle."""
    result = defaultdict(list)
    if source_ids:
        for row in db.execute(
            """SELECT c.derived_id, c.id, c.original_id, s.document->>'sha256' AS sha
                 FROM cad_conversions c
                 JOIN source_versions s ON s.project_id=c.project_id AND s.id=c.original_id
                WHERE c.project_id=%s AND c.derived_id=ANY(%s) ORDER BY c.id""",
            (project, sorted(source_ids)),
        ):
            result[row["derived_id"]].append(
                {
                    "conversion_id": row["id"],
                    "source_version_id": row["original_id"],
                    "sha256": row["sha"],
                }
            )
    source_access(
        db, project, {v["source_version_id"] for a in result.values() for v in a}
    )
    return dict(result)


def _choose(entity, bands, placements):
    # Never match by local handle alone. An array or several buildings can
    # legitimately refer to the very same definition and the same stroke.
    proof = (entity.get("height_zones") or {}).get("proposal", {}).get("insert")
    if proof:
        choices = [
            i
            for i in placements
            if i["insert_path"] == proof["insert_path"]
            and i["definition_id"] == proof["definition_id"]
        ]
    else:
        primary = [b for b in bands if b["floors"]] or bands
        refs = {(b["insert_handle"], b["definition_id"]) for b in primary}
        choices = [
            i
            for i in placements
            if (i["handle"], i["definition_id"]) in refs
            and any(
                cad_facades.band_id(entity["entity_id"], i, b["handle"]) == b["band_id"]
                for b in primary
            )
        ]
    if len(choices) != 1 or not cad_facades._usable(choices[0]["transform"]):
        return None
    return choices[0]


def _provenance(ref, insert, block, asset_sha, originals):
    info = ref["result"]
    factor = info["metres_per_unit"]
    return {
        "space": "model",
        "source_version_id": ref["sid"],
        "source_sha256": ref["source"]["sha256"],
        "asset_sha256": asset_sha,
        "import_result_id": ref["job"],
        "anchor_id": stable(ref["job"], "anchor", insert["key"]),
        "reader_version": info["adapter_version"],
        "outline_handle": ref["handle"],
        "insert_path": insert["insert_path"],
        "definition_id": insert["definition_id"],
        "block_handle": block["block"],
        "transform": insert["transform"],
        "calibration_id": info["calibration_version_id"],
        "matrix": ref["calibration"]["matrix_row_major"]
        if ref["calibration"]
        else [
            factor,
            0,
            0,
            0,
            factor,
            0,
            0,
            0,
            1,
        ],
        "originals": originals,
    }


def _resolve(
    project,
    entities,
    buildings,
    groups,
    refs,
    pending,
    originals,
    assets,
    anchors,
    sheets=None,
):
    remaining = MAX_PAIRS
    review_budget = wall_review.Budget()
    points_left = 2 * MAX_EDGES
    for (sid, reader), ids in pending.items():
        raw, sha = assets[sid, reader]
        inserts = list(cad_facades.model_inserts(json.loads(raw)))
        placements = {}
        for eid in ids:
            choice = _choose(entities[eid], groups[eid], inserts)
            if not choice:
                buildings[eid]["warnings"].append(
                    "외곽과 일치하는 배치 경로를 하나로 특정하지 못했습니다."
                )
                continue
            placements[eid] = choice
        if not placements:
            continue
        source = refs[ids[0]]["source"]
        blocks = _read(
            project,
            sid,
            source["sha256"],
            source["storage_key"],
            reader,
            tuple(sorted({i["definition_id"] for i in placements.values()})),
            EDITION,
            tuple(
                sorted(
                    {refs[eid]["handle"] for eid in placements if refs[eid]["handle"]}
                )
            )
            if sheets is not None
            else None,
        )
        outlines = {}
        if sheets is not None:
            outlines = blocks["outlines"]
            blocks = blocks["blocks"]
        for eid, insert in placements.items():
            row = buildings[eid]
            block = blocks.get(insert["definition_id"])
            if not block:
                row["warnings"].append("일치하는 원본 정의가 없습니다.")
                continue
            if block["held"]:
                row["warnings"].append(
                    "일부 원선은 판독 보류입니다. " + ", ".join(block["held"])
                )
            ref = refs[eid]
            origin = _provenance(ref, insert, block, sha, originals.get(sid, []))
            row["source"] = origin
            row["floor_labels"] = facade_review.floor_labels(
                entities[eid], anchors, ref["job"], origin["matrix"]
            )
            identity = [
                project,
                eid,
                sid,
                source["sha256"],
                "model",
                insert["insert_path"],
                insert["definition_id"],
            ]
            paths = row["paths"]
            for path in block["paths"]:
                points_left -= sum(len(e["points"]) for e in path["edges"])
                if points_left < 0:
                    raise EvidenceLimit
                paths.append(
                    placed_path(path, identity, insert["transform"], origin["matrix"])
                )
            if len({p["id"] for p in paths}) != len(paths):
                raise Problem(
                    422, "INVALID_GEOMETRY", "동일한 원문 경로가 중복되었습니다."
                )
            bands = {
                b["handle"]: b
                for b in groups[eid]
                if cad_facades.band_id(eid, insert, b["handle"]) == b["band_id"]
            }
            remaining -= analyze(entities[eid], paths, bands, pair_budget=remaining)
            if sheets is not None:
                row["wall_review"] = wall_review.inspect(
                    row,
                    entities[eid],
                    sheets[eid],
                    outlines.get(ref["handle"]),
                    {b["band_id"]: b for b in bands.values()},
                    review_budget,
                )


def review(db, project, revision, facades=None, *, include_walls=False):
    entities = {
        e["entity_id"]: e
        for e in scene(db, project, revision, reuse_validation=True)["entities"]
        if e.get("cad_class") == "building"
        and e["kind"] == "building"
        and e["geometry"]["type"] == "polygon"
        and not e.get("derived_mesh_asset_id")
    }
    versions = {
        v["entity_id"]: str(v["version_id"])
        for v in db.execute(
            "SELECT entity_id,version_id FROM scene_entities WHERE project_id=%s AND scene_revision_id=%s",
            (project, revision),
        )
    }
    ids = {
        eid
        for e in entities.values()
        for eid in [
            *e["evidence_ids"][:1],
            *facade_review._floors(e).get("evidence_ids", []),
        ]
    }
    anchors = facade_review._anchors(db, project, ids) if ids else {}
    source_access(db, project, {a["sid"] for a in anchors.values()})
    held = cad_units.held_anchors(db, project, list(anchors))
    buildings, refs, pending = {}, {}, defaultdict(list)
    for eid, entity in entities.items():
        ref = anchors.get(entity["evidence_ids"][0]) if entity["evidence_ids"] else None
        base = (entity.get("height_zones") or {}).get("base_m")
        row = {
            "entity_id": eid,
            "version_id": versions[eid],
            "base_m": base
            if base is not None
            else resolve_building(entity)["base_m"] or 0,
            "warnings": [],
            "paths": [],
            "floor_labels": [],
        }
        buildings[eid] = row
        if not ref or ref["result"]["adapter_version"] not in INSTANCE_READERS:
            row["warnings"].append("이 판본에는 블록을 확인할 원본이 없습니다.")
        elif ref["id"] in held:
            row["warnings"].append(cad_units.HOLD)
        else:
            refs[eid] = ref
            pending[ref["sid"], ref["result"]["adapter_version"]].append(eid)
    # Cache only completed read-only API materializations. Do not trust or
    # cache authorization, unit decisions, lineage or the storage checksum.
    # Export workers independently resolve their pinned facade snapshot.
    originals = lineage(db, project, {r["sid"] for r in refs.values()})
    assets = {
        (sid, version): cad_store.load_definitions(db, project, sid, version)
        for sid, version in pending
    }
    key = None
    if facades is None:
        key = (
            EDITION,
            wall_review.EDITION if include_walls else None,
            project,
            revision,
            digest(
                [
                    entities,
                    versions,
                    anchors,
                    sorted(held),
                    originals,
                    sorted(
                        (sid, version, sha)
                        for (sid, version), (_, sha) in assets.items()
                    ),
                ]
            ),
        )
        prior, status = _views.read(key)
        if status == "hit":
            return prior
        facades = facade_review.review(db, project, revision)
    groups = {v["entity_id"]: v["bands"] for v in facades["buildings"]}
    try:
        _resolve(
            project,
            entities,
            buildings,
            groups,
            refs,
            pending,
            originals,
            assets,
            anchors,
            {b["entity_id"]: b for b in facades["buildings"]}
            if include_walls
            else None,
        )
    except EvidenceLimit as exc:
        raise Problem(
            422, "DXF_RESOURCE_LIMIT", "원선 대조 한도를 초과했습니다."
        ) from exc
    result = checked(
        "BuildingLineReview",
        {
            "edition": EDITION,
            "project_id": project,
            "scene_revision_id": revision,
            "buildings": list(buildings.values()),
        },
    )
    if key:
        _views.publish(key, _views.stage(key, result))
    return result
