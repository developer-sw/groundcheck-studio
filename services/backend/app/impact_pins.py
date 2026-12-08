"""Resolve a project-scoped preview and immutable business/spatial inputs for one comparison."""

from . import commands, spatial_jobs
from .foundation_refs import document
from .store import Problem, digest, read_one, scene


def authorize(db, project, actor, pins):
    spatial_jobs.authorize_run(
        db, project, actor, pins["candidate_review_context_id"], pins["base_review_context_id"]
    )
    authorize_business_manifest(db, project, pins["source_manifest_version_id"])


def authorize_business_manifest(db, project, manifest_id):
    excluded = db.execute(
        """
        SELECT 1 FROM projects p JOIN source_manifests m USING(project_id)
        JOIN source_versions s ON s.project_id=m.project_id AND m.document->'source_version_ids' ? s.id
        WHERE p.project_id=%s AND m.id=%s AND p.document->>'data_policy'='synthetic_only'
          AND s.document->>'synthetic'='false' LIMIT 1""",
        (project, manifest_id),
    ).fetchone()
    if excluded:
        raise Problem(
            403, "SOURCE_POLICY_DENIED", "This project policy excludes a business source."
        )


def spatial_documents(db, project, pins):
    requested = [
        (pins["base_quantity_run_id"], "base_quantity"),
        (pins["candidate_quantity_run_id"], "candidate_quantity"),
        *((run_id, "spatial_check") for run_id in pins["check_run_ids"]),
        *((run_id, "physical_analysis") for run_id in pins["analysis_run_ids"]),
    ]
    base, candidate = pins["base_review_context_id"], pins["candidate_review_context_id"]
    found = {}
    for identifier, role in requested:
        row = read_one(db, "spatial_runs", "id", project, identifier)
        if identifier in found or row["branch_id"] != pins["branch_id"]:
            raise Problem(
                422, "INVALID_RUN_REFERENCE", "Select distinct calculations from this branch."
            )
        if role == "base_quantity":
            valid = (row["kind"], row["context_id"], row["baseline_id"]) == ("quantity", base, None)
        elif role == "candidate_quantity":
            valid = (row["kind"], row["context_id"], row["baseline_id"]) == (
                "quantity",
                candidate,
                base,
            )
        else:
            valid = (
                row["kind"] == role
                and row["context_id"] in (base, candidate)
                and row["baseline_id"] in (None, base)
            )
        if not valid:
            raise Problem(
                422,
                "INCOMPATIBLE_CALCULATION",
                "A calculation uses a different context, role or baseline.",
            )
        result = read_one(db, "spatial_results", "run_id", project, identifier)["document"]
        found[identifier] = (role, result)
    return found


def validate_scenario(db, project, basis, scenario):
    if not scenario:
        return
    inputs = document(db, project, "economic_input_versions", basis["input_version_id"])
    ref = scenario.get("procurement_ref")
    if ref is not None and not any(row["item_ref"] == ref for row in inputs["procurement"]):
        raise Problem(
            422,
            "INVALID_PROCUREMENT_REFERENCE",
            "Select the order row from this project and input version.",
        )
    lines = {row["line_id"] for row in inputs["cost_lines"]}
    for field in (
        "before_line_ids",
        "after_line_ids",
        "extra_line_ids",
        "cost_components",
        "amount_bases",
    ):
        if set(scenario.get(field, ())) - lines:
            raise Problem(
                422, "INVALID_COST_REFERENCE", "Use cost lines in the selected economic input."
            )
    task_ids = {task["task_id"] for task in inputs["schedule"]["tasks"]}
    if set(scenario.get("task_delay_days", ())) - task_ids:
        raise Problem(422, "INVALID_TASK_REFERENCE", "Select tasks from the pinned schedule.")


def resolve(db, p, body, etag, *, generation_branch=None):
    preview = read_one(db, "previews", "preview_id", p, body["preview_id"])["document"]
    change = read_one(db, "change_sets", "change_set_id", p, body["change_set_id"])["document"]
    if generation_branch is None:
        branch = commands.current_base(db, p, change)
    else:
        branch = generation_branch
        if (
            change["origin"] != "generation"
            or branch["branch_id"] != change["branch_id"]
            or branch["head_revision_id"] != change["base_scene_revision_id"]
            or branch["active_review_context_id"] != change["base_review_context_id"]
        ):
            raise Problem(409, "CONTEXT_CONFLICT", "A solver calculation requires its pinned base.")
    if etag is None:
        raise Problem(428, "ETAG_REQUIRED", "Send the branch ETag reviewed in the Studio.")
    if etag != f'"{branch["branch_version"]}"':
        raise Problem(412, "ETAG_MISMATCH", "The reviewed branch has advanced.")
    for key in (
        "change_set_id",
        "base_review_context_id",
        "candidate_review_context_id",
        "payload_sha256",
        "candidate_sha256",
    ):
        if body[key] != preview[key]:
            raise Problem(
                409, "STALE_PREVIEW", "Use the hashes and contexts from the selected preview."
            )
    if branch["active_impact_basis_version_id"] != body["impact_basis_version_id"]:
        raise Problem(409, "STALE_IMPACT_BASIS", "Review the currently active business basis.")
    basis = document(db, p, "impact_basis_versions", body["impact_basis_version_id"])
    validate_scenario(db, p, basis, body.get("economic_scenario"))
    graph = document(db, p, "dependency_graph_versions", basis["graph_version_id"])
    base = read_one(db, "contexts", "review_context_id", p, body["base_review_context_id"])
    candidate = read_one(
        db, "contexts", "review_context_id", p, body["candidate_review_context_id"]
    )
    graph_context = read_one(db, "contexts", "review_context_id", p, graph["review_context_id"])
    origin = spatial_jobs.preview_origin(db, p, branch["branch_id"], candidate["review_context_id"])
    if not origin or not origin["usable"]:
        raise Problem(409, "PROPOSAL_SUPERSEDED", "Select the newest reviewed proposal.")
    if any(
        base[k] != graph_context[k] or base[k] != candidate[k]
        for k in base
        if k.endswith("_version_id")
    ):
        raise Problem(
            409,
            "GRAPH_CONTEXT_MISMATCH",
            "Review the graph against the current requirements and source versions.",
        )
    ancestry = db.execute(
        """WITH RECURSIVE ancestry(id) AS (
        VALUES (%s::text) UNION SELECT s.parent_revision_id FROM scenes s JOIN ancestry a ON a.id=s.scene_revision_id
        WHERE s.project_id=%s AND s.parent_revision_id IS NOT NULL)
        SELECT 1 FROM ancestry WHERE id=%s""",
        (base["scene_revision_id"], p, graph_context["scene_revision_id"]),
    ).fetchone()
    if not ancestry or graph["status"] != "published":
        raise Problem(
            409, "GRAPH_CONTEXT_MISMATCH", "Select a reviewed graph on the base scene's ancestry."
        )
    candidate_scene = scene(db, p, candidate["scene_revision_id"])
    if (
        digest(change) != body["payload_sha256"]
        or commands.candidate_hash(candidate, candidate_scene) != body["candidate_sha256"]
    ):
        raise Problem(409, "STALE_PREVIEW", "The candidate differs from its reviewed preview.")
    pins = {k: v for k, v in body.items() if k != "economic_scenario"}
    pins.update(
        branch_id=branch["branch_id"],
        branch_version=branch["branch_version"],
        base_scene_revision_id=base["scene_revision_id"],
        candidate_scene_revision_id=candidate["scene_revision_id"],
        base_scene_sha256=commands.candidate_hash(base, scene(db, p, base["scene_revision_id"])),
        source_manifest_version_id=basis["source_manifest_version_id"],
        graph_version_id=basis["graph_version_id"],
        graph_context_id=graph["review_context_id"],
        input_version_id=basis["input_version_id"],
        basis_sha256=basis["sha256"],
        graph_sha256=basis["graph_sha256"],
        economic_input_sha256=basis["input_sha256"],
        manifest_sha256=basis["manifest_sha256"],
        check_run_ids=body.get("check_run_ids", []),
        analysis_run_ids=body.get("analysis_run_ids", []),
    )
    material = db.execute(
        "SELECT id,sha256 FROM landscape_records WHERE project_id=%s AND context_id=%s ORDER BY id",
        (p, graph["review_context_id"]),
    ).fetchall()
    pins["landscape_records"] = {r["id"]: r["sha256"] for r in material}
    reports = spatial_documents(db, p, pins)
    pins["spatial_result_hashes"] = {k: digest(v[1]) for k, v in reports.items()}
    return pins, reports
