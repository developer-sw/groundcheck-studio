"""Immutable constrained alternatives. Only an explicit, reviewed Apply advances the branch."""

from contextlib import contextmanager
from decimal import Decimal
from time import monotonic
from uuid import uuid4

from psycopg.errors import QueryCanceled
from psycopg.types.json import Jsonb

from . import commands, generation_inputs, spatial_jobs
from .requirements_extractions import LeaseLost, keep_lease
from .store import Problem, checked, connect, digest, insert_row, read_one, scene

KIND = "alternative_generation"


def enqueue(db, p, actor, request, etag):
    from .alternative_engine import PROFILES
    from .alternative_metrics import compare, default_weights

    checked("CreateGeneration", request)
    if not request["objective_profile_ids"] or set(
        request["objective_profile_ids"]
    ) - set(PROFILES):
        raise Problem(
            422,
            "GENERATION_OBJECTIVE",
            "Choose at least one registered objective profile.",
        )
    if "work_area" not in request or "movable_entity_ids" not in request:
        raise Problem(
            422,
            "WORK_SCOPE_REQUIRED",
            "Select a finite work area and its changeable objects.",
        )
    request = {"branch_id": "branch_main", "search_radius_m": 1.0, **request}
    if "weights" not in request:
        request["weights"] = default_weights(request["objective_profile_ids"])
    compare([], request["weights"])
    pins, docs = generation_inputs.capture(db, p, request, etag)
    fp = checked(
        "RunFingerprint",
        {
            "engine": "groundcheck.alternative_generation",
            "engine_version": generation_inputs.VERSION,
            "schema_version": "1.1",
            "model_id": None,
            "prompt_version": None,
            "execution_mode": "local_rules",
            "input_sha256": generation_inputs.input_hash(p, request, pins, docs),
        },
    )
    jid = str(uuid4())
    run = {
        "project_id": p,
        "id": jid,
        "branch_id": request["branch_id"],
        "context_id": request["review_context_id"],
        "basis_id": pins["impact_basis_version_id"],
        "actor": actor,
        "pins": pins,
        "request": request,
        "fingerprint": fp,
    }
    generation_inputs.authorize_run(db, p, run)
    insert_row(
        db,
        "jobs",
        {
            "project_id": p,
            "job_id": jid,
            "kind": KIND,
            "review_context_id": run["context_id"],
            "status": "queued",
        },
    )
    insert_row(
        db,
        "generation_runs",
        {
            **run,
            "pins": Jsonb(pins),
            "request": Jsonb(request),
            "fingerprint": Jsonb(fp),
        },
    )
    return job_view(db, p, jid)


def job_view(db, p, jid, *, cancelled=False):
    if not cancelled:
        generation_inputs.authorize_read(db, p, jid)
    job = read_one(db, "jobs", "job_id", p, jid)
    run = read_one(db, "generation_runs", "id", p, jid)
    done = job["status"] == "succeeded"
    return checked(
        "Job",
        {
            "project_id": p,
            "job_id": jid,
            "type": KIND,
            "status": job["status"],
            "review_context_id": run["context_id"],
            "attempt": max(1, job["attempt"]),
            "progress_stage": job["status"],
            "result_id": jid if done else None,
            "result_type": "generation_result" if done else None,
            "error_code": job["error_code"],
            "input_sha256": run["fingerprint"]["input_sha256"],
        },
    )


def alternatives(db, p, jid):
    return [
        r["document"]
        for r in db.execute(
            "SELECT document FROM generation_alternatives WHERE project_id=%s AND run_id=%s ORDER BY sequence",
            (p, jid),
        )
    ]


def heads(items):
    parents = {item["parent_id"] for item in items}
    return [item for item in items if item["alternative_id"] not in parents]


def comparison(db, p, jid, items, weights):
    from . import alternative_metrics

    value = checked(
        "GenerationComparison",
        {
            "comparison_id": str(uuid4()),
            "generation_run_id": jid,
            "weights": weights,
            "scales": alternative_metrics.scales_for(heads(items)),
            "scores": alternative_metrics.compare(heads(items), weights),
        },
    )
    insert_row(
        db,
        "generation_comparisons",
        {
            "project_id": p,
            "run_id": jid,
            "id": value["comparison_id"],
            "document": Jsonb(value),
        },
    )
    return value


def layout_signature(base, candidate, changed):
    from .alternative_engine import geometry

    def quantity(value):
        if type(value) in (int, float):
            # JSON 2 and 2.0 denote the same measurement. Keep text values
            # distinct and avoid rounding close, genuinely different coordinates.
            return {"number": str(Decimal(str(value)).normalize()) if value else "0"}
        return value

    def material(entity):
        return {
            "geometry": geometry(entity).normalize().wkb_hex,
            "properties": {
                prop["key"]: [quantity(prop["value"]), prop["unit"], prop["state"]]
                for prop in entity["properties"]
            },
        }

    ids = set(changed)
    before = {
        e["entity_id"]: material(e) for e in base["entities"] if e["entity_id"] in ids
    }
    after = {
        e["entity_id"]: material(e)
        for e in candidate["entities"]
        if e["entity_id"] in ids
    }
    delta = {eid: value for eid, value in after.items() if before.get(eid) != value}
    if not delta:
        raise Problem(
            422,
            "EMPTY_CHANGE",
            "The proposal leaves the layout and design properties unchanged.",
        )
    return digest(
        {"base_scene_revision_id": base["scene_revision_id"], "changes": delta}
    )


def save_candidate(db, p, run, base, plan, *, parent_id=None, prior_layouts=None):
    from . import alternative_engine, alternative_metrics, site_lineage

    change = checked(
        "ChangeSet",
        {
            "change_set_id": str(uuid4()),
            "project_id": p,
            "branch_id": run["branch_id"],
            "base_review_context_id": run["context_id"],
            "base_scene_revision_id": base["scene_revision_id"],
            "origin": "generation",
            "reason": plan["objective_profile_id"],
            "evidence_ids": plan.get("evidence_ids", []),
            "commands": plan["commands"],
        },
    )
    commands.store_change(db, p, change)
    preview = commands.preview_snapshot(db, p, change, run["actor"])
    candidate = scene(db, p, preview["candidate_scene_revision_id"])
    requirements = read_one(
        db,
        "requirement_sets",
        "id",
        p,
        run["pins"]["base_context"]["requirement_set_version_id"],
    )["document"]
    alternative_engine.validate_scope(
        db, p, run["request"], base, candidate, requirement_set=requirements
    )
    layout = layout_signature(base, candidate, preview["changed_entity_ids"])
    if prior_layouts is not None and layout in prior_layouts:
        raise Problem(
            409,
            "DUPLICATE_LAYOUT",
            "A candidate already has this layout and design specification.",
        )
    result = alternative_metrics.assess(
        db,
        p,
        run["branch_id"],
        run["actor"],
        run["request"],
        preview,
        run["basis_id"],
        branch_version=run["pins"]["branch_version"],
    )
    item = checked(
        "GenerationAlternative",
        {
            "alternative_id": str(uuid4()),
            "parent_id": parent_id,
            "objective_profile_id": plan["objective_profile_id"],
            "change_set_id": change["change_set_id"],
            "commands": change["commands"],
            "layout_sha256": layout,
            "preview": preview,
            **result,
        },
    )
    insert_row(
        db,
        "branches",
        {
            "project_id": p,
            "branch_id": item["alternative_id"],
            "name": item["objective_profile_id"],
            "head_revision_id": preview["candidate_scene_revision_id"],
            "active_review_context_id": preview["candidate_review_context_id"],
            "active_impact_basis_version_id": run["basis_id"],
            "branch_version": 1,
        },
    )
    site_lineage.inherit(
        db,
        p,
        (run["branch_id"], run["context_id"]),
        (item["alternative_id"], preview["candidate_review_context_id"]),
    )
    insert_row(
        db,
        "generation_alternatives",
        {
            "project_id": p,
            "run_id": run["id"],
            "id": item["alternative_id"],
            "parent_id": parent_id,
            "change_set_id": change["change_set_id"],
            "preview_id": preview["preview_id"],
            "document": Jsonb(item),
        },
    )
    return item


class RejectedTrial(Exception):
    """Roll back a known violation before inspecting more layouts."""


class SearchDeadline(Exception):
    pass


@contextmanager
def trial(db, deadline, database_limit_ms):
    remaining_ms = int((deadline - monotonic()) * 1_000)
    if remaining_ms <= 0:
        raise SearchDeadline()
    timeout = (
        min(remaining_ms, database_limit_ms) if database_limit_ms else remaining_ms
    )
    with db.transaction():
        db.execute("SELECT set_config('statement_timeout', %s, true)", (str(timeout),))
        yield
        if monotonic() >= deadline:
            raise SearchDeadline()
        db.execute(
            "SELECT set_config('statement_timeout', %s, true)",
            (str(database_limit_ms),),
        )


def calculate(db, p, run):
    from .alternative_engine import plans
    from .spatial_rules import evaluate

    docs = spatial_jobs.inputs(db, p, run["context_id"], None)
    base = docs["scene"]
    if (
        commands.candidate_hash(docs["context"], base)
        != run["pins"]["base_scene_sha256"]
    ):
        raise Problem(
            409, "SNAPSHOT_MISMATCH", "The pinned base no longer matches its digest."
        )
    request = run["request"]
    if run["fingerprint"]["schema_version"] == "1.1":
        pins = {**run["pins"], **generation_inputs.cad_inputs(db, p, docs)}
        if (
            generation_inputs.input_hash(p, request, pins, docs)
            != run["fingerprint"]["input_sha256"]
        ):
            raise Problem(
                409,
                "SNAPSHOT_MISMATCH",
                "A pinned source, rule, catalog or analysis input changed.",
            )
    deadline = monotonic() + request["time_limit_seconds"]
    proposed, warnings = plans(db, p, request, docs)
    database_limit = db.execute(
        "SELECT setting::integer AS ms FROM pg_settings WHERE name='statement_timeout'"
    ).fetchone()["ms"]
    timeout_warning = "탐색 시간 한도에 도달했습니다. 계산을 마친 후보를 보존합니다."
    items = []
    rejected = []
    unmet = set()
    tried_layouts = set()
    for plan in proposed:
        if not db.execute(
            """SELECT 1 FROM jobs WHERE project_id=%s AND job_id=%s AND status='running'
               AND lease_token=%s AND lease_until>clock_timestamp()""",
            (p, run["id"], run["lease_token"]),
        ).fetchone():
            raise LeaseLost()
        try:
            with trial(db, deadline, database_limit):
                item = save_candidate(
                    db, p, run, base, plan, prior_layouts=tried_layouts
                )
                tried_layouts.add(item["layout_sha256"])
                if item["constraint_status"] == "violated":
                    rejected.append(plan)
                    unmet.update(item["unmet_requirement_ids"])
                    warnings.extend(item["warnings"])
                    raise RejectedTrial()
        except RejectedTrial:
            continue
        except (SearchDeadline, QueryCanceled):
            warnings.append(timeout_warning)
            break
        except Problem as exc:
            # A bad geometric trial must not publish partial edits. Integrity, policy
            # and service errors apply to the whole run and must remain visible.
            if exc.code not in {
                "LOCKED_ENTITY",
                "EMPTY_CHANGE",
                "INVALID_GEOMETRY",
                "INVALID_TOPOLOGY",
                "GENERATION_SCOPE",
                "GENERATION_BOUNDARY",
                "GENERATION_RADIUS",
                "UNSUPPORTED_ASSET",
                "DUPLICATE_LAYOUT",
            }:
                raise
            warnings.append(
                f"{plan['objective_profile_id']}: {exc.code} · {exc.message}"
            )
            continue
        items.append(item)
        if len(items) >= request["requested_count"]:
            break
    if not items and rejected and monotonic() < deadline:
        # Retain one unapprovable diagnostic, with all its findings and evidence,
        # rather than filling the requested quota with known violations.
        try:
            with trial(db, deadline, database_limit):
                diagnostic = save_candidate(db, p, run, base, rejected[0])
            items.append(diagnostic)
        except (SearchDeadline, QueryCanceled):
            warnings.append(timeout_warning)
    if len(items) < request["requested_count"]:
        warnings.append(
            "지정한 작업 구역·반경·시간 안에서 요청한 수의 서로 다른 유효 후보를 찾지 못했습니다."
        )
    movable = set(request["movable_entity_ids"]) - set(request["locked_entity_ids"])
    fixed_scope = not any(
        e["entity_id"] in movable and not e["locked"] for e in base["entities"]
    )
    if not items and fixed_scope:
        findings = evaluate(
            db,
            p,
            docs["context"],
            base,
            docs["requirement_set"],
            docs["rule_pack"],
            docs["catalog"],
        )
        unmet.update(
            rid
            for f in findings
            if f["enforcement"] == "hard" and f["outcome"] == "fail"
            for rid in f["requirement_ids"]
        )
    insert_row(
        db,
        "generation_outcomes",
        {
            "project_id": p,
            "run_id": run["id"],
            "warnings": Jsonb(list(dict.fromkeys(warnings))),
            "fixed_scope": fixed_scope,
            "unmet_requirement_ids": Jsonb(sorted(unmet) if not items else []),
        },
    )
    comparison(db, p, run["id"], items, request.get("weights", {}))


def run_job(job):
    from .worker import finish

    p, jid = job["project_id"], job["job_id"]
    try:
        with keep_lease(job):
            with connect() as db:
                run = read_one(db, "generation_runs", "id", p, jid)
                generation_inputs.authorize_run(db, p, run)
                generation_inputs.authorize_read(db, p, jid)
            with connect() as db:
                calculate(db, p, {**run, "lease_token": job["lease_token"]})
                generation_inputs.authorize_run(db, p, run)
                generation_inputs.authorize_read(db, p, jid)
                if not finish(db, job, "succeeded"):
                    raise LeaseLost()
    except LeaseLost:
        return
    except Exception as error:  # noqa: BLE001 -- isolate one failed local calculation from the queue.
        with connect() as db:
            finish(
                db,
                job,
                "failed",
                error.code if isinstance(error, Problem) else "GENERATION_FAILED",
            )


def result_view(db, p, jid, branch=None):
    generation_inputs.authorize_read(db, p, jid)
    run = read_one(db, "generation_runs", "id", p, jid)
    job = read_one(db, "jobs", "job_id", p, jid)
    branch = branch or read_one(db, "branches", "branch_id", p, run["branch_id"])
    warnings = db.execute(
        "SELECT warnings,fixed_scope,unmet_requirement_ids FROM generation_outcomes WHERE project_id=%s AND run_id=%s",
        (p, jid),
    ).fetchone()
    compared = db.execute(
        """SELECT document FROM generation_comparisons WHERE project_id=%s AND run_id=%s
           ORDER BY sequence DESC LIMIT 1""",
        (p, jid),
    ).fetchone()
    comparison_ids = [
        r["id"]
        for r in db.execute(
            "SELECT id FROM generation_comparisons WHERE project_id=%s AND run_id=%s ORDER BY sequence",
            (p, jid),
        )
    ]
    items = alternatives(db, p, jid)
    latest = heads(items)
    statuses = {item["constraint_status"] for item in latest}
    solver = "unknown"
    if job["status"] == "failed":
        solver = "failed"
    elif "satisfied" in statuses:
        solver = "feasible"
    elif warnings and warnings["fixed_scope"]:
        # Exhausting a bounded search is not a proof of mathematical infeasibility.
        solver = "infeasible"
    return checked(
        "GenerationResult",
        {
            "project_id": p,
            "generation_run_id": jid,
            "branch_id": run["branch_id"],
            "review_context_id": run["context_id"],
            "status": job["status"],
            "freshness": "current"
            if generation_inputs.current(branch, run)
            else "stale",
            "solver_status": solver,
            "pins": run["pins"],
            "request": run["request"],
            "candidate_branch_ids": [item["alternative_id"] for item in latest],
            "candidate_change_set_ids": [item["change_set_id"] for item in latest],
            "alternatives": items,
            "comparison": compared["document"] if compared else None,
            "comparison_ids": comparison_ids,
            "attempt_history": [
                {**r, "recorded_at": r["recorded_at"].isoformat()}
                for r in db.execute(
                    """SELECT attempt,status,error_code,recorded_at FROM generation_attempt_events
                       WHERE project_id=%s AND run_id=%s ORDER BY sequence""",
                    (p, jid),
                )
            ],
            "unmet_requirement_ids": sorted(
                {rid for item in latest for rid in item["unmet_requirement_ids"]}
                | (set(warnings["unmet_requirement_ids"]) if warnings else set())
            ),
            "warnings": warnings["warnings"]
            if warnings
            else ([job["error_code"]] if job["error_code"] else []),
            "fingerprint": run["fingerprint"],
        },
    )


def history(db, p, bid, cursor, limit):
    branch = read_one(db, "branches", "branch_id", p, bid)
    before = None
    if cursor:
        last = read_one(db, "generation_runs", "id", p, cursor)
        if last["branch_id"] != bid:
            raise Problem(
                422, "INVALID_CURSOR", "Choose a generation from this branch."
            )
        before = last["sequence"]
    rows = db.execute(
        f"""SELECT r.id AS generation_run_id, r.branch_id,r.context_id AS review_context_id,j.status,
                  (r.pins->>'branch_version')::bigint AS branch_version,
                  CASE WHEN (r.pins->>'branch_version')::bigint=%s AND r.context_id=%s
                       AND r.basis_id IS NOT DISTINCT FROM %s::text THEN 'current' ELSE 'stale' END AS freshness
           FROM generation_runs r JOIN jobs j ON j.project_id=r.project_id AND j.job_id=r.id
           WHERE r.project_id=%s AND r.branch_id=%s AND {generation_inputs.READ_POLICY} AND (%s::bigint IS NULL OR r.sequence<%s)
           ORDER BY r.sequence DESC LIMIT %s""",
        (
            branch["branch_version"],
            branch["active_review_context_id"],
            branch["active_impact_basis_version_id"],
            p,
            bid,
            before,
            before,
            limit + 1,
        ),
    ).fetchall()
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1]["generation_run_id"]
        if len(rows) > limit
        else None,
    }
