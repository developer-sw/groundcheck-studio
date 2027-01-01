"""Snapshot reviewed sources, then run fenced requirement extraction jobs."""

import re
from contextlib import contextmanager
from threading import Event, Thread
from uuid import uuid4

from psycopg import Error as DatabaseError
from psycopg.types.json import Jsonb

from . import ai_accounting
from .access import authorize
from .adapters import CURRENT_VERSIONS
from .store import Problem, checked, connect, digest, read_one

ROLES = ("owner", "editor", "reviewer")
KIND = "requirement_extraction"


def permitted_sources(db, project, actor, ids, mode):
    row = db.execute(
        "SELECT document FROM projects WHERE project_id=%s FOR SHARE", (project,)
    ).fetchone()
    if not row or authorize(db, project, actor) not in ROLES:
        raise Problem(403, "FORBIDDEN", "Extraction requires project review permission.")
    if row["document"]["archived"]:
        raise Problem(409, "PROJECT_ARCHIVED", "Restore the archived project before extracting.")
    policy = row["document"]["data_policy"]
    sources = [read_one(db, "source_versions", "id", project, sid)["document"] for sid in ids]
    if policy == "synthetic_only" and any(not s["synthetic"] for s in sources):
        raise Problem(403, "SOURCE_POLICY_DENIED", "Project policy excludes this source.")
    if mode == "live" and (
        policy != "external_ai_allowed"
        or any(s.get("data_policy") != "external_ai_allowed" for s in sources)
    ):
        raise Problem(
            403, "EXTERNAL_AI_DENIED", "Both the project and each source must allow external AI."
        )
    return sources


def snapshot_entries(db, project, sources):
    # Recalibrations and parser upgrades can generate several copies of a quote.
    # Pin evidence from one completed import per source. Imported evidence has an
    # immutable link to its candidate; earlier seeded notes can have direct anchors.
    entries = []
    for source in sources:
        sid = source["source_version_id"]
        version = CURRENT_VERSIONS.get(source["kind"])
        latest = db.execute(
            """SELECT i.job_id,i.adapter_version FROM import_inputs i
               JOIN import_attempts a USING(project_id,job_id)
               WHERE i.project_id=%s AND i.source_id=%s AND a.state='succeeded'
               ORDER BY (i.adapter_version=%s) DESC, a.finished_at DESC NULLS LAST, i.job_id DESC
               LIMIT 1""",
            (project, sid, version),
        ).fetchone()
        if latest and version is not None and latest["adapter_version"] != version:
            raise Problem(
                409, "SOURCE_REIMPORT_REQUIRED",
                f"Reimport source {sid} with the current {source['kind'].upper()} adapter (v{version}) before extraction.",
            )
        rows = db.execute(
            """
            SELECT e.document, c.document->'feature'->'attributes'->'headers' AS headers
            FROM evidence e LEFT JOIN import_candidates c ON c.project_id=e.project_id
                AND c.id=e.document->>'candidate_id'
            WHERE e.project_id=%s AND e.source_version_id=%s
                AND nullif(trim(e.document->>'quote'),'') IS NOT NULL
                AND (e.document->>'import_result_id') IS NOT DISTINCT FROM %s
            ORDER BY (e.document->>'page')::integer NULLS LAST, e.document->>'locator',e.id
            """,
            (project, sid, latest["job_id"] if latest else None),
        )
        for row in rows:
            anchor = row["document"]
            entries.append(
                {
                    key: anchor[key]
                    for key in (
                        "evidence_id",
                        "source_version_id",
                        "quote",
                        "page",
                        "locator",
                        "locator_type",
                    )
                }
                | {"source_sha256": source["sha256"]}
                | ({"headers": row["headers"]} if anchor["locator_type"]=="csv_row" and row["headers"] else {})
            )
    return entries


def enqueue(db, project, actor, body):
    from . import requirements_provider as provider

    checked("ExtractRequest", body)
    mode = body.get("mode", "live")
    ids = body["source_version_ids"]
    if not ids:
        raise Problem(422, "SOURCE_REQUIRED", "Select at least one source version.")
    sources = permitted_sources(db, project, actor, ids, mode)
    branch = read_one(db, "branches", "branch_id", project, "branch_main")
    if branch["active_review_context_id"] != body["base_review_context_id"]:
        raise Problem(
            409, "CONTEXT_CONFLICT", "Reload the active review context before extracting."
        )
    entries = snapshot_entries(db, project, sources)
    request = {**body, "mode": mode}
    engine, model = ai_accounting.configured_provider() if mode == "live" else ("openai", None)
    engines = {"live": ai_accounting.ENGINE[engine], "replay": "fixture_replay", "manual": "manual"}
    fingerprint = checked(
        "RunFingerprint",
        {
            "engine": engines[mode],
            "engine_version": provider.FIXTURE_VERSION
            if mode == "replay"
            else provider.ENGINE_VERSION,
            "schema_version": provider.SCHEMA_VERSION,
            "model_id": model,
            "prompt_version": provider.PROMPT_VERSION if mode == "live" else None,
            "input_sha256": digest(
                {
                    "request": request,
                    "sources": [[s["source_version_id"], s["sha256"]] for s in sources],
                    "evidence": entries,
                }
            ),
            "execution_mode": mode,
        },
    )
    jid = str(uuid4())
    db.execute(
        "INSERT INTO jobs(project_id,job_id,kind,status,review_context_id) VALUES (%s,%s,%s,'queued',%s)",
        (project, jid, KIND, body["base_review_context_id"]),
    )
    db.execute(
        """INSERT INTO extraction_runs(project_id,id,request,inputs,fingerprint,actor)
           VALUES(%s,%s,%s,%s,%s,%s)""",
        (project, jid, Jsonb(request), Jsonb(entries), Jsonb(fingerprint), actor),
    )
    return job_view(db, project, jid)


def job_view(db, project, jid):
    job = db.execute(
        """SELECT j.*,r.request,r.fingerprint FROM jobs j JOIN extraction_runs r
           ON j.project_id=r.project_id AND j.job_id=r.id WHERE j.project_id=%s AND j.job_id=%s""",
        (project, jid),
    ).fetchone()
    if not job:
        raise Problem(404, "RESOURCE_NOT_FOUND", "Extraction run not found in this project.")
    mode = job["request"]["mode"]
    done = job["status"] == "succeeded"
    return checked(
        "Job",
        {
            "project_id": project,
            "job_id": jid,
            "type": KIND,
            "status": job["status"],
            "review_context_id": job["review_context_id"],
            "attempt": max(1, job["attempt"]),
            "progress_stage": mode if job["status"] == "running" else job["status"],
            "result_type": "requirement_extraction_result" if done else None,
            "result_id": jid if done else None,
            "error_code": job["error_code"],
            "extraction_mode": mode,
            "model_id": job["fingerprint"]["model_id"],
            "instructions": job["request"]["instructions"],
            "source_version_ids": job["request"]["source_version_ids"],
            "input_sha256": job["fingerprint"]["input_sha256"],
        },
    )


class LeaseLost(Exception):
    pass


def renew(job):
    with connect() as db:
        renewed = db.execute(
            """UPDATE jobs SET lease_until=clock_timestamp()+interval '60 seconds'
               WHERE project_id=%s AND job_id=%s AND status='running' AND lease_token=%s
                 AND lease_until>clock_timestamp()""",
            (job["project_id"], job["job_id"], job["lease_token"]),
        ).rowcount
    if not renewed:
        raise LeaseLost()


@contextmanager
def keep_lease(job):
    renew(job)
    done = Event()
    lost = Event()

    def heartbeat():
        while not done.wait(10):
            try:
                renew(job)
            except (LeaseLost, DatabaseError):
                lost.set()
                return

    thread = Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        yield
        if lost.is_set():
            raise LeaseLost()
    finally:
        done.set()
        thread.join()


def publish(db, job, run, candidates, warnings, actual_model):
    from .worker import finish

    project, jid = job["project_id"], job["job_id"]
    req = run["request"]
    permitted_sources(db, project, run["actor"], req["source_version_ids"], req["mode"])
    fingerprint = checked(
        "RunFingerprint", {**run["fingerprint"], "model_id": actual_model}
    )
    if req["mode"] == "live":
        from .requirement_grounding import classify
        from .requirements_provider import ground_targets
        from .store import scene

        ctx = read_one(
            db, "contexts", "review_context_id", project, job["review_context_id"]
        )
        entities = scene(db, project, ctx["scene_revision_id"])["entities"]
        ground_targets(candidates, entities)
        entries = run["inputs"]
        classify(candidates, entries, entities, req["instructions"], warnings)
    result = checked(
        "RequirementExtractionResult",
        {
            "extraction_run_id": jid,
            "base_review_context_id": job["review_context_id"],
            "source_version_ids": req["source_version_ids"],
            "fingerprint": fingerprint,
            "requirement_candidate_ids": [c["requirement_candidate_id"] for c in candidates],
            "warnings": warnings,
        },
    )
    allowed = {e["evidence_id"] for e in run["inputs"]}
    for candidate in candidates:
        checked("RequirementCandidate", candidate)
        ref = candidate["evidence_ids"]
        if (
            not ref
            or not set(ref).issubset(allowed)
            or set(candidate["requirement"]["evidence_ids"]) != set(ref)
        ):
            raise Problem(
                422,
                "INVALID_EXTRACTION_EVIDENCE",
                "Candidate evidence differs from the selected sources.",
            )
        db.execute(
            "INSERT INTO requirement_candidates(project_id,id,run_id,document) VALUES(%s,%s,%s,%s)",
            (project, candidate["requirement_candidate_id"], jid, Jsonb(candidate)),
        )
    if not finish(db, job, "succeeded"):
        raise LeaseLost()
    db.execute(
        "UPDATE extraction_runs SET result=%s,fingerprint=%s WHERE project_id=%s AND id=%s",
        (Jsonb(result), Jsonb(fingerprint), project, jid),
    )


def run_job(job):
    from . import requirements_provider as provider
    from .worker import finish

    project, jid = job["project_id"], job["job_id"]
    try:
        with keep_lease(job):
            with connect() as db:
                run = read_one(db, "extraction_runs", "id", project, jid)
                req, entries = run["request"], run["inputs"]
                mode = req["mode"]
                if mode == "replay" and run["fingerprint"]["engine_version"] != provider.FIXTURE_VERSION:
                    raise Problem(409, "REPLAY_VERSION_MISMATCH", "Review the installed response fixture before starting a new run.")
                if set(req["source_version_ids"]) != {e["source_version_id"] for e in entries}:
                    raise Problem(422, "NO_SOURCE_TEXT", "One or more sources lack located text.")
                renew(job)
                permitted_sources(db, project, run["actor"], req["source_version_ids"], mode)
            # Release project and membership locks before contacting the provider. The heartbeat
            # continues independently; publish rechecks permissions and the lease atomically.
            def before_send(db):
                permitted_sources(db, project, run["actor"], req["source_version_ids"], mode)

            with ai_accounting.job_dispatch(job, run["fingerprint"], before_send):
                rows, model = provider.extract(
                    mode, run["fingerprint"]["model_id"], entries, req["instructions"]
                )
            candidates, warnings = provider.make_candidates(jid, entries, rows)
            if mode == "live" and not candidates:
                from .requirement_grounding import rejection_warning

                warnings.append(rejection_warning(entries, rows))
            with connect() as db:
                publish(db, job, run, candidates, warnings, model)
    except LeaseLost:
        return
    except Exception as exc:  # noqa: BLE001 -- isolate provider failures and redact private input.
        # Raw transport, prompt and provider output can contain private source text.
        code = exc.code if isinstance(exc, (Problem, provider.ProviderError)) else ""
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,64}", code):
            code = "EXTRACTION_FAILED"
        with connect() as db:
            finish(db, job, "failed", code)
