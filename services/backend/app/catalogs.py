"""Immutable catalog resources and compatible, branch-scoped context activation."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from .editing import CATALOG_KINDS, validate_catalog_item
from .rule_inputs import compatible_pack, compatible_thresholds
from .store import Problem, branch_document, checked, insert_row, read_one, scene


def evidence_ids(document):
    if isinstance(document, dict):
        yield from document.get("evidence_ids", [])
        for value in document.values():
            yield from evidence_ids(value)
    elif isinstance(document, list):
        for item in document:
            yield from evidence_ids(item)


def validate_catalog(catalog, evidence):
    checked("CatalogVersion", catalog)
    items = {}
    for item in catalog["items"]:
        item_id = item["catalog_item_id"]
        if item_id in items:
            raise Problem(422, "DUPLICATE_CATALOG_ITEM", "Catalog item IDs must be unique.")
        validate_catalog_item(item, evidence)
        if item["mesh_asset_id"] is not None:
            raise Problem(
                422,
                "UNSUPPORTED_ASSET",
                "Catalog mesh references require a verified project asset.",
            )
        items[item_id] = item
    return items


def create_catalog(db, project, document):
    checked("CatalogVersion", document)
    if document["project_id"] != project:
        raise Problem(422, "CROSS_PROJECT_REFERENCE", "Catalog belongs to a different project.")
    evidence = {
        r["id"] for r in db.execute("SELECT id FROM evidence WHERE project_id=%s", (project,))
    }
    validate_catalog(document, evidence)
    saved = db.execute(
        "INSERT INTO catalogs(project_id,id,document) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id",
        (project, document["catalog_version_id"], Jsonb(document)),
    ).fetchone()
    if not saved:
        raise Problem(
            409,
            "CATALOG_VERSION_EXISTS",
            "A catalog with this immutable version ID already exists.",
        )
    return document


def compatible_versions(db, project, body):
    current = scene(db, project, body["scene_revision_id"])
    versions = {}
    for table, field, name in (
        ("requirement_sets", "requirement_set_version_id", "RequirementSet"),
        ("rule_packs", "rule_pack_version_id", "RulePack"),
        ("catalogs", "catalog_version_id", "CatalogVersion"),
        ("source_manifests", "source_manifest_version_id", "SourceManifest"),
        ("analysis_profiles", "analysis_profile_version_id", "AnalysisProfile"),
    ):
        version = checked(name, read_one(db, table, "id", project, body[field])["document"])
        if version["project_id"] != project or version[field] != body[field]:
            raise Problem(
                422,
                "CROSS_PROJECT_REFERENCE",
                "Version content must match its project and identifier.",
            )
        versions[name] = version
    from .physical_profiles import validate_active

    manifest = versions["SourceManifest"]
    validate_active(versions["AnalysisProfile"], current, manifest)
    if current["frame_version_id"] != manifest["frame_version_id"]:
        raise Problem(422, "FRAME_MISMATCH", "Scene and source manifest must use the same frame.")
    sources = set(manifest["source_version_ids"])
    available = db.execute(
        "SELECT id FROM source_versions WHERE project_id=%s AND id=ANY(%s)",
        (project, list(sources)),
    )
    if sources != {row["id"] for row in available}:
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "The source manifest contains missing sources."
        )
    evidence = {
        r["id"]
        for r in db.execute(
            "SELECT id FROM evidence WHERE project_id=%s AND source_version_id=ANY(%s)",
            (project, list(sources)),
        )
    }
    if set(evidence_ids([current, versions])) - evidence:
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "Evidence must be pinned by the source manifest."
        )
    items = validate_catalog(versions["CatalogVersion"], evidence)
    entities = {e["entity_id"]: e for e in current["entities"]}
    compatible_pack(versions["RulePack"], entities, items)
    for entity in entities.values():
        item_id = entity["catalog_item_id"]
        if item_id is not None and (
            item_id not in items or entity["kind"] not in CATALOG_KINDS[items[item_id]["kind"]]
        ):
            raise Problem(
                422, "CATALOG_ITEM_IN_USE", "The catalog must include the placed object's item."
            )
    requirement_set = versions["RequirementSet"]
    requirements = requirement_set["requirements"]
    for requirement in requirements:
        if set(requirement["scope_entity_ids"]) - entities.keys():
            raise Problem(
                422, "CROSS_PROJECT_REFERENCE", "Requirement scope refers to an absent object."
            )
        if requirement["status"] != "accepted":
            continue
        scope_kinds = {entities[target]["kind"] for target in requirement["scope_entity_ids"]}
        for rule in versions["RulePack"]["rules"]:
            if scope_kinds and not scope_kinds.intersection(rule["scope_kinds"]):
                continue
            rule_targets = set(rule.get("scope_entity_ids", []))
            if (rule_targets and requirement["scope_entity_ids"]
                and rule_targets.isdisjoint(requirement["scope_entity_ids"])):
                continue
            compatible_thresholds(requirement, rule, reviewed="review_ids" in requirement_set)


def activate(db, project, branch_id, etag, body):
    from .site_lineage import inherit
    from .store import editable_branch

    editable_branch(db, project, branch_id)
    branch = read_one(db, "branches", "branch_id", project, branch_id)
    if etag is None:
        raise Problem(428, "ETAG_REQUIRED", "Send the branch ETag.")
    if etag != '"{}"'.format(branch["branch_version"]):
        raise Problem(412, "ETAG_MISMATCH", "Another edit changed the branch.")
    checked("ActivateContext", body)
    if (body["base_review_context_id"], body["scene_revision_id"]) != (
        branch["active_review_context_id"],
        branch["head_revision_id"],
    ):
        raise Problem(
            409, "CONTEXT_CONFLICT", "Reload the current branch before activating a context."
        )
    previous = read_one(
        db, "contexts", "review_context_id", project, body["base_review_context_id"]
    )
    versions = {k: v for k, v in body.items() if k != "base_review_context_id"}
    if all(previous[k] == v for k, v in versions.items()):
        return branch_document(branch)
    compatible_versions(db, project, body)
    context = checked(
        "ReviewContext", {**versions, "project_id": project, "review_context_id": str(uuid4())}
    )
    insert_row(db, "contexts", context)
    updated = db.execute(
        """UPDATE branches SET active_review_context_id=%s, branch_version=branch_version+1
           WHERE project_id=%s AND branch_id=%s AND branch_version=%s RETURNING *""",
        (context["review_context_id"], project, branch_id, branch["branch_version"]),
    ).fetchone()
    if not updated:
        raise Problem(412, "ETAG_MISMATCH", "Another edit changed the branch.")
    inherit(
        db,
        project,
        (branch_id, branch["active_review_context_id"]),
        (branch_id, context["review_context_id"]),
    )
    return branch_document(updated)
