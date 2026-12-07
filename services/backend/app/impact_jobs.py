"""Leased local calculation against pinned inputs; freshness never overwrites history."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import impact_pins, spatial_jobs
from .foundation_refs import References, document
from .requirements_extractions import LeaseLost, keep_lease
from .store import Problem, checked, connect, digest, insert_row, read_one

KIND = "change_impact"
ENGINE = "groundcheck.change_impact"
VERSION = "1.0"


def enqueue(db, p, actor, body, etag):
    checked("CreateChangeImpactRun", body)
    pins, reports = impact_pins.resolve(db, p, body, etag)
    impact_pins.authorize(db, p, actor, pins)
    scenario = body.get("economic_scenario")
    fp = checked(
        "RunFingerprint",
        dict(
            engine=ENGINE,
            engine_version=VERSION,
            schema_version="1.0",
            model_id=None,
            prompt_version=None,
            execution_mode="local_rules",
            input_sha256=digest({"project_id": p, "pins": pins, "scenario": scenario}),
        ),
    )
    jid = str(uuid4())
    insert_row(
        db,
        "jobs",
        dict(
            project_id=p,
            job_id=jid,
            review_context_id=pins["candidate_review_context_id"],
            kind=KIND,
            status="queued",
        ),
    )
    insert_row(
        db,
        "change_impact_runs",
        dict(
            project_id=p,
            id=jid,
            actor=actor,
            branch_id=pins["branch_id"],
            base_context_id=pins["base_review_context_id"],
            candidate_context_id=pins["candidate_review_context_id"],
            basis_id=pins["impact_basis_version_id"],
            preview_id=pins["preview_id"],
            pins=Jsonb(pins),
            scenario=Jsonb(scenario) if scenario is not None else None,
            fingerprint=Jsonb(fp),
        ),
    )
    for spatial_id, (role, _) in reports.items():
        insert_row(
            db,
            "change_impact_spatial_refs",
            dict(project_id=p, run_id=jid, spatial_id=spatial_id, role=role),
        )
    return job_view(db, p, jid)


def job_view(db, p, jid):
    job = read_one(db, "jobs", "job_id", p, jid)
    run = read_one(db, "change_impact_runs", "id", p, jid)
    done = job["status"] == "succeeded"
    return checked(
        "Job",
        dict(
            project_id=p,
            job_id=jid,
            type=KIND,
            status=job["status"],
            review_context_id=run["candidate_context_id"],
            attempt=max(job["attempt"], 1),
            progress_stage=job["status"],
            result_id=jid if done else None,
            result_type="change_impact_run" if done else None,
            error_code=job["error_code"],
            input_sha256=run["fingerprint"]["input_sha256"],
        ),
    )


def calculate(db, p, run):
    from . import impact_economics, impact_graph

    pins = run["pins"]
    reports = impact_pins.spatial_documents(db, p, pins)
    if {k: digest(v[1]) for k, v in reports.items()} != pins["spatial_result_hashes"]:
        raise Problem(409, "SNAPSHOT_MISMATCH", "A pinned calculation changed.")
    base = read_one(db, "contexts", "review_context_id", p, run["base_context_id"])
    candidate = read_one(db, "contexts", "review_context_id", p, run["candidate_context_id"])
    preview = read_one(db, "previews", "preview_id", p, run["preview_id"])["document"]
    basis = document(db, p, "impact_basis_versions", run["basis_id"])
    graph = document(db, p, "dependency_graph_versions", basis["graph_version_id"])
    inputs = document(db, p, "economic_input_versions", basis["input_version_id"])
    report = impact_graph.analyze(
        db,
        p,
        base,
        candidate,
        preview,
        basis,
        graph,
        inputs,
        record_ids=list(pins["landscape_records"]),
        check_runs=[report for role, report in reports.values() if role == spatial_jobs.CHECK],
    )
    refs = References(db, p, manifest_id=basis["source_manifest_version_id"])
    identifiers = {
        v["provenance_id"]
        for rows in (inputs["cost_lines"], inputs["procurement"], inputs["schedule"]["tasks"])
        for v in rows
        if v.get("provenance_id")
    }
    provenance = {}
    for identifier in identifiers:
        source = refs.provenance(identifier)
        attestation = refs.csv_row(source["source"])
        provenance[identifier] = {
            **source,
            "source_attestation": attestation[1] if attestation else {},
        }
    amounts = impact_economics.compute(
        inputs,
        provenance,
        run["scenario"],
        reports[pins["base_quantity_run_id"]][1],
        reports[pins["candidate_quantity_run_id"]][1],
        report,
    )
    return checked("ImpactOutcome", {"graph": report, **amounts})


def run_job(job):
    from .worker import finish

    p, jid = job["project_id"], job["job_id"]
    try:
        with keep_lease(job):
            with connect() as db:
                run = read_one(db, "change_impact_runs", "id", p, jid)
                if run["fingerprint"]["engine_version"] != VERSION:
                    raise Problem(
                        409, "ENGINE_VERSION_CHANGED", "Run again with the current engine."
                    )
                impact_pins.authorize(db, p, run["actor"], run["pins"])
            with connect() as db:
                result = calculate(db, p, run)
            with connect() as db:
                impact_pins.authorize(db, p, run["actor"], run["pins"])
                if not finish(db, job, "succeeded"):
                    raise LeaseLost()
                insert_row(
                    db,
                    "change_impact_results",
                    dict(project_id=p, run_id=jid, document=Jsonb(result)),
                )
    except LeaseLost:
        return
    except Exception as exc:
        with connect() as db:
            finish(
                db,
                job,
                "failed",
                exc.code if isinstance(exc, Problem) else "IMPACT_CALCULATION_FAILED",
            )


def result_view(db, p, jid, branch=None):
    run = read_one(db, "change_impact_runs", "id", p, jid)
    result = db.execute(
        "SELECT document FROM change_impact_results WHERE project_id=%s AND run_id=%s", (p, jid)
    ).fetchone()
    if result is None:
        raise Problem(409, "RESULT_NOT_READY", "Read the calculation job for its status.")
    branch = branch or read_one(db, "branches", "branch_id", p, run["branch_id"])
    cid, version = branch["active_review_context_id"], branch["branch_version"]
    old = run["pins"]["branch_version"]
    state = "stale"
    if branch["active_impact_basis_version_id"] == run["basis_id"]:
        if cid == run["candidate_context_id"] and version == old + 1:
            state = "current"
        elif cid == run["base_context_id"] and version == old:
            origin = spatial_jobs.preview_origin(
                db, p, run["branch_id"], run["candidate_context_id"]
            )
            if origin and origin["usable"]:
                state = "candidate"
    return checked(
        "ChangeImpactRun",
        dict(
            run_id=jid,
            project_id=p,
            branch_id=run["branch_id"],
            requested_by=run["actor"],
            created_at=run["created_at"].isoformat(),
            freshness=state,
            pins=run["pins"],
            fingerprint=run["fingerprint"],
            economic_scenario=run["scenario"],
            **result["document"],
        ),
    )


def history(db, p, bid, cursor, limit):
    branch = read_one(db, "branches", "branch_id", p, bid)
    position = None
    if cursor:
        last = read_one(db, "change_impact_runs", "id", p, cursor)
        if last["branch_id"] != bid:
            raise Problem(422, "INVALID_CURSOR", "Use a cursor from this branch.")
        position = last["sequence"]
    rows = db.execute(
        """SELECT r.id FROM change_impact_runs r JOIN change_impact_results s
        ON r.project_id=s.project_id AND r.id=s.run_id
        WHERE r.project_id=%s AND r.branch_id=%s AND (%s::bigint IS NULL OR r.sequence<%s)
        ORDER BY r.sequence DESC LIMIT %s""",
        (p, bid, position, position, limit + 1),
    ).fetchall()
    return {
        "items": [result_view(db, p, r["id"], branch) for r in rows[:limit]],
        "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
    }
