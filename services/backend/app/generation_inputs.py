"""Capture only the immutable versions used by this generation and authorize both ends of the job."""

from . import commands, impact_pins, spatial_jobs
from .access import authorize
from .alternative_engine import VERSION, work_region
from .foundation_refs import document
from .store import Problem, digest, editable_branch, finite, read_one

READ_POLICY = """NOT EXISTS (
    SELECT 1 FROM projects policy JOIN source_versions s ON s.project_id=policy.project_id
    WHERE policy.project_id=r.project_id AND policy.document->>'data_policy'='synthetic_only'
      AND s.document->>'synthetic'='false' AND (
        EXISTS (SELECT 1 FROM source_manifests m WHERE m.project_id=r.project_id
                AND m.id IN (r.pins->'base_context'->>'source_manifest_version_id',r.pins->>'business_manifest_id')
                AND m.document->'source_version_ids' ? s.id)
        OR EXISTS (SELECT 1 FROM jsonb_array_elements(r.pins->'cad_sources') d
                   WHERE d->>'source_version_id'=s.id)
        OR EXISTS (SELECT 1 FROM cad_conversions c WHERE c.project_id=r.project_id AND c.original_id=s.id
                   AND r.pins->'cad_conversions' @> jsonb_build_array(jsonb_build_object('conversion_id',c.id)))
      )
)"""


def authorize_read(db, p, jid):
    row = db.execute(
        f"SELECT {READ_POLICY} AS allowed FROM generation_runs r WHERE r.project_id=%s AND r.id=%s",
        (p, jid),
    ).fetchone()
    if not row:
        raise Problem(
            404, "RESOURCE_NOT_FOUND", "Generation not found in this project."
        )
    if not row["allowed"]:
        raise Problem(
            403,
            "SOURCE_POLICY_DENIED",
            "The current project policy excludes the generation's sources.",
        )


def authorize_resource(db, p, kind, identifier):
    """Cover direct reads of an evaluated scene as well as its generation result."""
    lookup = {
        "branch": "SELECT run_id FROM generation_alternatives WHERE project_id=%s AND id=%s",
        "change": "SELECT run_id FROM generation_alternatives WHERE project_id=%s AND change_set_id=%s",
        "scene": """SELECT a.run_id FROM previews v JOIN generation_alternatives a USING(project_id,preview_id)
                    WHERE v.project_id=%s AND v.candidate_scene_id=%s""",
        "context": """SELECT a.run_id FROM previews v JOIN generation_alternatives a USING(project_id,preview_id)
                      WHERE v.project_id=%s AND v.candidate_context_id=%s""",
    }
    row = db.execute(lookup[kind], (p, identifier)).fetchone()
    if row:
        authorize_read(db, p, row["run_id"])


def etag_matches(branch, etag):
    if etag is None:
        raise Problem(428, "ETAG_REQUIRED", "Send the branch ETag shown in the Studio.")
    if etag != f'"{branch["branch_version"]}"':
        raise Problem(
            412, "ETAG_MISMATCH", "Reload the latest branch before continuing."
        )


def authorize_run(db, project, run):
    spatial_jobs.authorize_run(db, project, run["actor"], run["context_id"], None)
    authorize(db, project, run["actor"], write=True)
    business_manifest = run["pins"]["business_manifest_id"]
    if business_manifest:
        impact_pins.authorize_business_manifest(db, project, business_manifest)
    if run["pins"]["algorithm_version"] != VERSION:
        raise Problem(
            409, "ENGINE_VERSION_CHANGED", "Start a generation with the current solver."
        )


def current(branch, run):
    return (
        branch["branch_version"] == run["pins"]["branch_version"]
        and branch["head_revision_id"]
        == run["pins"]["base_context"]["scene_revision_id"]
        and branch["active_review_context_id"] == run["context_id"]
        and branch["active_impact_basis_version_id"] == run["basis_id"]
    )


def validate_selection(body, docs):
    area = body["work_area"]
    if (
        not all(finite(v) for v in area)
        or area[0] >= area[2]
        or area[1] >= area[3]
        or not finite(body["search_radius_m"])
        or body["search_radius_m"] <= 0
    ):
        raise Problem(
            422,
            "INVALID_WORK_AREA",
            "Set a finite area and positive search radius in metres.",
        )
    entities = {e["entity_id"]: e for e in docs["scene"]["entities"]}
    work_region(body,entities)
    movable = set(body["movable_entity_ids"])
    selected = movable.union(body["locked_entity_ids"])
    if selected - entities.keys():
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "Select objects from the base scene only."
        )
    for option in (
        *body.get("property_options", []),
        *body.get("economic_scenarios", []),
    ):
        if option["entity_id"] not in movable:
            raise Problem(
                422,
                "INVALID_ALTERNATIVE_SCOPE",
                "The option needs a selected movable object.",
            )


def cad_inputs(db, project, docs):
    manifest = docs["source_manifest"]
    bundles = manifest.get("cad_bundle_ids", [])
    cals = set(manifest["calibration_version_ids"])
    sources = set(manifest["source_version_ids"])
    anchors = set()
    used_readers = set()
    for entity in docs["scene"]["entities"]:
        if entity.get("cad_instance") or entity.get("cad_class"):
            anchors.update(entity["evidence_ids"])
        if (
            entity.get("cad_instance")
            and entity["cad_instance"]["source_version_id"] not in sources
        ):
            raise Problem(
                422,
                "CAD_SOURCE_MISMATCH",
                "The CAD instance is outside the base source manifest.",
            )
    for row in db.execute(
        """SELECT DISTINCT e.source_version_id AS sid,(r.document->>'adapter_version')::int AS version
           FROM evidence e JOIN import_results r ON r.project_id=e.project_id AND r.id=e.document->>'import_result_id'
           WHERE e.project_id=%s AND e.id=ANY(%s) AND e.source_version_id=ANY(%s)""",
        (project, sorted(anchors), sorted(sources)),
    ):
        used_readers.add((row["sid"], row["version"]))
    conversion_ids = set()
    for row in db.execute(
        """SELECT m.source_id,m.conversion_id,m.calibration_id,(r.document->>'adapter_version')::int AS version
           FROM cad_bundle_members m JOIN import_results r ON r.project_id=m.project_id AND r.id=m.import_id
           WHERE m.project_id=%s AND m.bundle_id=ANY(%s)""",
        (project, bundles),
    ):
        sources.add(row["source_id"])
        used_readers.add((row["source_id"], row["version"]))
        if row["conversion_id"]:
            conversion_ids.add(row["conversion_id"])
        if row["calibration_id"]:
            cals.add(row["calibration_id"])
    bundle_data = []
    for bid in sorted(bundles):
        bundle = document(db, project, "cad_bundles", bid)
        cals.update(
            placement["calibration_version_id"]
            for placement in bundle["placements"]
            if placement.get("calibration_version_id")
        )
        bundle_data.append({"bundle_id": bid, "sha256": digest(bundle)})
    definitions = db.execute(
        """SELECT d.source_id AS source_version_id, s.document->>'sha256' AS sha256,
                  d.reader_version,d.sha256 AS definition_sha256
           FROM cad_definition_sets d JOIN source_versions s ON d.project_id=s.project_id AND d.source_id=s.id
           WHERE d.project_id=%s AND d.source_id=ANY(%s) ORDER BY d.source_id,d.reader_version""",
        (project, sorted(sources)),
    ).fetchall()
    return {
        "cad_sources": [
            d
            for d in definitions
            if (d["source_version_id"], d["reader_version"]) in used_readers
        ],
        "cad_bundles": bundle_data,
        "cad_conversions": [
            {
                "conversion_id": cid,
                "sha256": digest(document(db, project, "cad_conversions", cid)),
            }
            for cid in sorted(conversion_ids)
        ],
        "cad_calibrations": [
            {
                "calibration_version_id": cid,
                "sha256": digest(document(db, project, "calibrations", cid)),
            }
            for cid in sorted(cals)
        ],
    }


def capture(db, project, body, etag):
    editable_branch(db, project, body["branch_id"])
    branch = read_one(db, "branches", "branch_id", project, body["branch_id"])
    etag_matches(branch, etag)
    if branch["active_review_context_id"] != body["review_context_id"]:
        raise Problem(
            409, "CONTEXT_CONFLICT", "Choose the current base context of this branch."
        )
    docs = spatial_jobs.inputs(db, project, body["review_context_id"], None)
    validate_selection(body, docs)
    basis_id = branch["active_impact_basis_version_id"]
    basis = document(db, project, "impact_basis_versions", basis_id) if basis_id else {}
    graph_id = basis.get("graph_version_id")
    if graph_id:
        graph = document(db, project, "dependency_graph_versions", graph_id)
        ctx = read_one(
            db, "contexts", "review_context_id", project, graph["review_context_id"]
        )
        ancestor = db.execute(
            """WITH RECURSIVE ancestry(id) AS (
                 VALUES (%s::text) UNION SELECT s.parent_revision_id FROM scenes s JOIN ancestry a
                 ON a.id=s.scene_revision_id WHERE s.project_id=%s AND s.parent_revision_id IS NOT NULL)
               SELECT 1 FROM ancestry WHERE id=%s""",
            (branch["head_revision_id"], project, ctx["scene_revision_id"]),
        ).fetchone()
        if (
            not ancestor
            or graph["status"] != "published"
            or any(
                ctx[k] != docs["context"][k] for k in ctx if k.endswith("_version_id")
            )
        ):
            raise Problem(
                409,
                "GRAPH_CONTEXT_MISMATCH",
                "Publish a graph on the selected scene and sources.",
            )
    if body.get("economic_scenarios") and not basis:
        raise Problem(
            422,
            "IMPACT_BASIS_REQUIRED",
            "Choose a reviewed business basis for cost scenarios.",
        )
    bindings = set()
    for option in body.get("economic_scenarios", []):
        binding = (
            option["entity_id"],
            option["property_key"],
            option["property_value"],
        )
        if binding in bindings:
            raise Problem(
                422,
                "DUPLICATE_SCENARIO",
                "Select one cost scenario per property change.",
            )
        bindings.add(binding)
        impact_pins.validate_scenario(db, project, basis, option["scenario"])
    pins = {
        "branch_version": branch["branch_version"],
        "base_context": docs["context"],
        "base_scene_sha256": commands.candidate_hash(docs["context"], docs["scene"]),
        "impact_basis_version_id": basis_id,
        "graph_version_id": graph_id,
        "input_version_id": basis.get("input_version_id"),
        "business_manifest_id": basis.get("source_manifest_version_id"),
        "basis_sha256": basis.get("sha256"),
        "graph_sha256": basis.get("graph_sha256"),
        "input_sha256": basis.get("input_sha256"),
        "algorithm_version": VERSION,
        **cad_inputs(db, project, docs),
    }
    return pins, docs


def input_hash(project, request, pins, docs):
    return digest(
        {
            "project_id": project,
            "request": request,
            "pins": pins,
            "spatial_sha256": digest(docs),
        }
    )
