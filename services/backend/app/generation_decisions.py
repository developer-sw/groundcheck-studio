"""Retain every comparison and amendment; guard the ordinary ChangeSet approval route."""

from . import generation_inputs, generation_jobs
from .store import Problem, checked, read_one, scene


def _active_version(db, p, item, run, actor):
    generation_inputs.authorize_read(db, p, run["id"])
    branch = read_one(db, "branches", "branch_id", p, run["branch_id"])
    if not generation_inputs.current(branch, run):
        raise Problem(
            409,
            "GENERATION_STALE",
            "Run the solver again on the active scene and business basis.",
        )
    superseded = db.execute(
        "SELECT 1 FROM generation_alternatives WHERE project_id=%s AND run_id=%s AND parent_id=%s",
        (p, run["id"], item["alternative_id"]),
    ).fetchone()
    if superseded:
        raise Problem(
            409,
            "ALTERNATIVE_SUPERSEDED",
            "Review the newest version of this alternative.",
        )
    generation_inputs.authorize_run(db, p, {**run, "actor": actor})
    return branch


def reviewed_preview(db, p, actor, change):
    alt = read_one(
        db, "generation_alternatives", "change_set_id", p, change["change_set_id"]
    )
    run = read_one(db, "generation_runs", "id", p, alt["run_id"])
    item = alt["document"]
    _active_version(db, p, item, run, actor)
    if item["constraint_status"] == "violated":
        raise Problem(
            409,
            "ALTERNATIVE_INFEASIBLE",
            "Resolve the failed mandatory conditions before applying.",
        )
    return item["preview"]


def revise(db, p, jid, aid, actor, body, etag):
    checked("ReviseAlternative", body)
    run = read_one(db, "generation_runs", "id", p, jid)
    alt = db.execute(
        "SELECT document FROM generation_alternatives WHERE project_id=%s AND run_id=%s AND id=%s",
        (p, jid, aid),
    ).fetchone()
    if not alt:
        raise Problem(
            404, "RESOURCE_NOT_FOUND", "Alternative not found in this generation."
        )
    alt = alt["document"]
    branch = _active_version(db, p, alt, run, actor)
    generation_inputs.etag_matches(branch, etag)
    # Reviewed source mapping, locks and entities cannot be replaced by editing a solver proposal.
    for cmd in body["commands"]:
        if cmd["type"] not in {"translate_entity", "set_property", "replace_geometry"}:
            raise Problem(
                422,
                "ALTERNATIVE_COMMAND_DENIED",
                "Amend geometry or properties of an allowed object.",
            )
        if (
            cmd["entity_id"] not in run["request"]["movable_entity_ids"]
            or cmd["entity_id"] in run["request"]["locked_entity_ids"]
        ):
            raise Problem(
                422,
                "ALTERNATIVE_SCOPE",
                "The requested object must be editable inside the work area.",
            )
    base = scene(db, p, run["pins"]["base_context"]["scene_revision_id"])
    change = read_one(db, "change_sets", "change_set_id", p, alt["change_set_id"])[
        "document"
    ]
    layouts = {
        r["layout"]
        for r in db.execute(
            """SELECT a.document->>'layout_sha256' AS layout FROM generation_alternatives a
           WHERE a.project_id=%s AND a.run_id=%s AND NOT EXISTS (
             SELECT 1 FROM generation_alternatives child WHERE child.project_id=a.project_id
             AND child.run_id=a.run_id AND child.parent_id=a.id)""",
            (p, jid),
        )
    }
    generation_jobs.save_candidate(
        db,
        p,
        {**run, "actor": actor},
        base,
        {
            "objective_profile_id": alt["objective_profile_id"],
            "commands": body["commands"],
            "evidence_ids": change["evidence_ids"],
        },
        parent_id=aid,
        prior_layouts=layouts,
    )
    # A changed candidate is evaluated in its own immutable context. Previous comparisons
    # keep both their score and the precise alternative versions they evaluated.
    last = db.execute(
        """SELECT document FROM generation_comparisons WHERE project_id=%s AND run_id=%s
           ORDER BY sequence DESC LIMIT 1""",
        (p, jid),
    ).fetchone()
    generation_jobs.comparison(
        db,
        p,
        jid,
        generation_jobs.alternatives(db, p, jid),
        last["document"]["weights"],
    )
    return generation_jobs.result_view(db, p, jid)


def reweight(db, p, jid, actor, body):
    generation_inputs.authorize_read(db, p, jid)
    checked("CompareGeneration", body)
    run = read_one(db, "generation_runs", "id", p, jid)
    generation_inputs.authorize_run(db, p, {**run, "actor": actor})
    if not db.execute(
        "SELECT 1 FROM generation_outcomes WHERE project_id=%s AND run_id=%s", (p, jid)
    ).fetchone():
        raise Problem(
            409,
            "RESULT_NOT_READY",
            "Wait for the completed generation before comparing it.",
        )
    return generation_jobs.comparison(
        db, p, jid, generation_jobs.alternatives(db, p, jid), body["weights"]
    )
