"""Import the built-in, hash-pinned P1 study into a new project in one transaction."""

import csv
import hashlib
import json
import re
from decimal import Decimal
from io import StringIO

from psycopg.types.json import Jsonb

from . import import_review, source_objects, workspace
from .access import authorize
from .adapters import CURRENT_VERSIONS, documents, dxf, tabular
from .store import ROOT, Problem, checked, digest, insert_row, seed_bundle

PACK = "landscape-support-v1"
FOLDER = ROOT / "fixtures/p1-landscape"
MIMES = {"csv": "text/csv", "pdf": "application/pdf", "dxf": "image/vnd.dxf"}


class PackSources:
    def __init__(self, project, manifest):
        self.files = {}
        self.items = {}
        self.anchors = {}
        self.csv = {}
        self.reports = {}
        for file in manifest["files"]:
            name = file["name"]
            data = (FOLDER / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != file["sha256"]:
                raise Problem(
                    422, "PACK_SOURCE_CHANGED", "The built-in source differs from its manifest."
                )
            kind = name.rsplit(".", 1)[1]
            if kind == "pdf":
                parsed = documents.parse(data, kind)
            elif kind == "dxf":
                parsed = dxf.parse(data)
            else:
                parsed = tabular.parse(data)
                self.csv[name] = list(
                    csv.DictReader(StringIO(data.decode("utf-8-sig"), newline=""))
                )
            key, sha = source_objects.put_blob(project, "originals", data)
            sid = import_review.stable(project, "pack-source", sha)
            source = checked(
                "SourceVersion",
                {
                    "project_id": project,
                    "source_version_id": sid,
                    "kind": kind,
                    "mime_type": MIMES[kind],
                    "name": name,
                    "size_bytes": len(data),
                    "storage_key": key,
                    "sha256": sha,
                    "synthetic": file["data_class"] != "public_reference",
                    "status": "processed",
                    "revision_label": manifest["edition"],
                    "data_policy": "external_ai_disabled",
                },
            )
            self.files[name] = source
            jid = import_review.stable(sid, "pack-import", CURRENT_VERSIONS[kind])
            self.reports[name] = (jid, parsed)
            for item in parsed["items"]:
                self.items[name, item["key"]] = item
                self.anchors[name, item["key"]] = import_review.source_anchor(source, jid, item)
            sample = file["sample"]
            item = self.items[name, sample["key"]]
            if (item["quote"], item["locator"]) != (sample["quote"], sample["locator"]):
                raise Problem(
                    422,
                    "PACK_LOCATOR_CHANGED",
                    "A source quote or location differs from the pinned original.",
                )

    def pin(self, name, key):
        src = self.files[name]
        return {
            "source_version_id": src["source_version_id"],
            "source_sha256": src["sha256"],
            "evidence_id": self.anchors[name, key]["evidence_id"],
        }

    def entity_source(self, key):
        return self.pin("planting-plan.dxf", key)["evidence_id"]

    def record_imports(self, db, project, context):
        anchors = {a["evidence_id"]: a for a in self.anchors.values()}
        for name, (jid, parsed) in self.reports.items():
            source = self.files[name]
            version = CURRENT_VERSIONS[source["kind"]]
            sid = source["source_version_id"]
            body = {
                "source_version_id": sid,
                "calibration_version_id": None,
                "mapping_profile_id": None,
            }
            insert_row(
                db,
                "jobs",
                {
                    "project_id": project,
                    "job_id": jid,
                    "review_context_id": context,
                    "kind": "source_import",
                    "status": "succeeded",
                    "attempt": 1,
                },
            )
            insert_row(
                db,
                "import_inputs",
                {
                    "project_id": project,
                    "job_id": jid,
                    "source_id": sid,
                    "request": Jsonb(body),
                    "fingerprint": digest({"adapter_version": version, "input": body}),
                    "adapter_version": version,
                    "stage": "review",
                },
            )
            import_review.publish(
                db,
                {"project_id": project, "job_id": jid, "review_context_id": context},
                parsed,
                seeded_anchors=anchors,
            )
            db.execute(
                """INSERT INTO import_attempts(project_id,job_id,attempt,state,finished_at)
                       VALUES (%s,%s,1,'succeeded',clock_timestamp())""",
                (project, jid),
            )


PLACEMENTS = [
    ("T-A", "36", "tree", "느티나무"),
    ("T-B", "38", "tree", "느티나무"),
    ("T-X", "3A", "tree", "수종 미확인"),
    ("S-A", "3C", "facility", "삼각 지주대 A"),
    ("S-B", "3E", "facility", "삼각 지주대 B"),
    ("S-X", "40", "facility", "규격 미확인 지주대"),
    ("F-1", "42", "facility", "휴게시설"),
    ("BED-1", "44", "planting_area", "식재 구역"),
    ("PAVE-1", "45", "path", "포장 구역"),
    ("PIPE-1", "46", "utility", "깊이 미확인 관로"),
]


def baseline(project, name, sources, initial_scene="revised"):
    bundle = workspace.starter_bundle(
        {
            "project_id": project,
            "name": name,
            "archived": False,
            "data_policy": "external_ai_disabled",
        }
    )
    bundle["sources"] = list(sources.files.values())
    bundle["evidence"] = list(sources.anchors.values())
    bundle["source_manifest"].update(
        source_version_ids=[s["source_version_id"] for s in bundle["sources"]],
        calibration_version_ids=[],
        mapping_profile_versions=[],
    )
    bundle["catalog"]["items"] = [
        {
            "catalog_item_id": "support-triad",
            "name": "삼각 지주대",
            "kind": "facility",
            "properties": [],
            "evidence_ids": [sources.pin("support-spec.pdf", "p1-native_text-4")["evidence_id"]],
            "mesh_asset_id": None,
        }
    ]
    entities = []
    for eid, handle, kind, label in PLACEMENTS:
        evidence = sources.entity_source(handle)
        entity = {
            "entity_id": eid,
            "kind": kind,
            "label": label,
            "type_schema_version": "1.0",
            "layer_id": sources.items["planting-plan.dxf", handle]["layer"],
            "geometry": sources.items["planting-plan.dxf", handle]["geometry"],
            "vertical": {
                "status": "unknown",
                "z_min_m": None,
                "z_max_m": None,
                "note": "현장 표고 미확인",
            },
            "properties": [],
            "catalog_item_id": "support-triad" if eid in ("S-A", "S-B") else None,
            "locked": False,
            "evidence_ids": [evidence],
            "canonical_geometry_asset": None,
            "derived_mesh_asset_id": None,
        }
        if eid in ("T-A", "T-B", "T-X"):
            row = sources.csv["planting-quantities.csv"][len(entities)]
            for col, key, field, scale in [
                (5, "root_collar_diameter_m", "root_collar_diameter_cm", 0.01),
                (6, "dbh_m", "dbh_cm", 0.01),
                (7, "height_m", "height_m", 1),
                (8, "canopy_radius_m", "canopy_radius_m", 1),
                (9, "rootball_depth_m", "rootball_depth_m", 1),
            ]:
                value = float(row[field]) * scale if row[field] else None
                prop_evidence = sources.pin(
                    "planting-quantities.csv", f"R{len(entities) + 2}C{col}"
                )["evidence_id"]
                if initial_scene == "draft" and eid == "T-A" and key == "root_collar_diameter_m":
                    # This starting scene represents the draft drawing; its accepted R2
                    # requirement and the immutable R2 quantity sheet stay independent.
                    anchor = sources.anchors["requirements-draft.pdf", "p1-native_text-4"]
                    match = re.fullmatch(r"T-A 느티나무의 근원직경은 (\d+(?:\.\d+)?)cm로 계획한다\.", anchor["quote"])
                    if not match:
                        raise Problem(422, "PACK_LOCATOR_CHANGED", "Check the original draft diameter.")
                    value = float(Decimal(match[1]) / 100)
                    prop_evidence = anchor["evidence_id"]
                entity["properties"].append(
                    {
                        "key": key,
                        "value": value,
                        "unit": "m",
                        "state": "unknown" if value is None else "known",
                        "evidence_ids": [prop_evidence],
                    }
                )
        entities.append(entity)
    bundle["scene"]["entities"] = entities
    approved = []
    for rid, target, key, quantity, unit, source_key in [
        ("criterion-collar", "T-A", "root_collar_diameter_m", 0.08, "m", "p1-native_text-4"),
        ("criterion-support", "S-A", "height_m", 1.2, "m", "p1-native_text-5"),
    ]:
        anchor = sources.anchors["requirements-approved.pdf", source_key]
        evidence = [anchor["evidence_id"]]
        approved.append(
            {
                "requirement_id": rid,
                "revision": 2,
                "text": anchor["quote"],
                "status": "accepted",
                "strength": "hard",
                "scope_entity_ids": [target],
                "values": [
                    {
                        "key": key,
                        "value": quantity,
                        "unit": unit,
                        "state": "known",
                        "evidence_ids": evidence,
                    }
                ],
                "evidence_ids": evidence,
                "supersedes_requirement_id": None,
                "review_note": "합성 프로젝트의 고정 승인안 R2",
            }
        )
    bundle["requirement_set"]["requirements"] = approved
    return bundle


def install(db, pack, actor, key, body):
    from .landscape_pack_inputs import inputs

    if pack != PACK:
        raise Problem(404, "PACK_NOT_FOUND", "Unknown built-in data pack.")
    checked("ImportP1DataPack", body)
    name = workspace.project_name(body["name"])
    workspace.register_account(db, actor)
    db.execute("SELECT user_id FROM accounts WHERE user_id=%s FOR UPDATE", (actor,))
    # HTTP header values cannot contain a newline. A raw CreateProject key
    # cannot collide with this operation in the shared creation receipt table.
    operation_key = f"POST /data-packs/{pack}/imports\n{key}"
    fingerprint = digest({"pack": pack, "body": body})
    prior = db.execute(
        "SELECT * FROM project_creations WHERE actor=%s AND key=%s", (actor, operation_key)
    ).fetchone()
    if prior:
        authorize(db, prior["project_id"], actor)
        if prior["request_sha256"] != fingerprint:
            raise Problem(
                409, "IDEMPOTENCY_PAYLOAD_MISMATCH", "Key belongs to a different pack request."
            )
        return prior["response"]
    # S3 writes precede PostgreSQL commit. A failed attempt can be retried
    # without accumulating new private object prefixes for the same request.
    project = import_review.stable("groundcheck:pack-import:v1", pack, actor, key)
    raw = (FOLDER / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    sources = PackSources(project, manifest)
    initial_scene = body.get("initial_scene", "revised")
    bundle = baseline(project, name, sources, initial_scene)
    seed_bundle(db, bundle, members=((actor, "owner"),))
    context = bundle["review_context"]
    sources.record_imports(db, project, context["review_context_id"])
    business = inputs(db, project, actor, manifest, sources, context)
    if initial_scene == "draft":
        from . import foundation_basis

        branch_id = bundle["branch"]["branch_id"]
        version = foundation_basis.active(db, project, branch_id)["branch_version"]
        foundation_basis.activate(
            db, project, actor, branch_id, f'"{version}"',
            {"impact_basis_version_id": business["impact_basis_version_id"]},
        )
    response = checked(
        "P1DataPack",
        {
            "project_id": project,
            "pack_id": pack,
            "manifest_sha256": hashlib.sha256(raw).hexdigest(),
            "source_manifest_version_id": context["source_manifest_version_id"],
            "review_context_id": context["review_context_id"],
            **business,
            "files": [
                {k: f[k] for k in ("name", "source_version_id", "sha256", "kind")}
                for f in sources.files.values()
            ],
        },
    )
    insert_row(
        db, "p1_data_packs", {"project_id": project, "id": pack, "document": Jsonb(response)}
    )
    insert_row(
        db,
        "project_creations",
        {
            "actor": actor,
            "key": operation_key,
            "request_sha256": fingerprint,
            "project_id": project,
            "response": Jsonb(response),
        },
    )
    return response
