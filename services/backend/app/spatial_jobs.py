"""Run local checks and quantities against immutable inputs; freshness is a read-time projection."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from . import catalogs, physical_profiles
from .access import authorize
from .cad_registration import cad_scene
from .requirements_extractions import LeaseLost, keep_lease
from .rule_inputs import linked_objects, quantity_policy
from .store import Problem, checked, connect, digest, insert_row, read_one, scene

ROLES = ("owner", "editor", "reviewer")
CHECK, QUANTITY, PHYSICAL = "spatial_check", "quantity", "physical_analysis"
SCHEMA = {CHECK: "CheckRun", QUANTITY: "QuantityResult", PHYSICAL: "AnalysisRun"}
ENGINE = {
    CHECK: "groundcheck.spatial_rules",
    QUANTITY: "groundcheck.spatial_quantities",
    PHYSICAL: "groundcheck.physical",
}


def engine_version(db, analyzer, *, cad=False):
    version = db.execute("SELECT PostGIS_Lib_Version() AS v").fetchone()["v"]
    revision = "1.1" if analyzer in (None, "shadow_screening") else "1.0"
    if cad:
        revision = "1.3" if analyzer == "shadow_screening" else "1.2"
    return revision + "+postgis." + version


def preview_origin(db, p, bid, cid):
    return db.execute(
        """SELECT c.base_review_context_id,NOT EXISTS(
             SELECT 1 FROM scene_proposals s JOIN scene_proposals child
             ON child.project_id=s.project_id AND child.parent_id=s.id
             WHERE s.project_id=c.project_id AND s.change_set_id=c.change_set_id)
           AND NOT EXISTS (
             SELECT 1 FROM generation_alternatives a JOIN generation_alternatives child
             ON child.project_id=a.project_id AND child.run_id=a.run_id AND child.parent_id=a.id
             WHERE a.project_id=c.project_id AND a.change_set_id=c.change_set_id) AS usable
           FROM previews v JOIN change_sets c USING(project_id,change_set_id)
           WHERE v.project_id=%s AND c.branch_id=%s AND v.candidate_context_id=%s""",
        (p, bid, cid),
    ).fetchone()


def require_context(db, p, bid, cid):
    context = read_one(db, "contexts", "review_context_id", p, cid)
    if not db.execute(
        "SELECT 1 FROM branch_review_contexts WHERE project_id=%s AND branch_id=%s AND context_id=%s",
        (p, bid, cid),
    ).fetchone() and not preview_origin(db, p, bid, cid):
        raise Problem(
            422,
            "CONTEXT_BRANCH_MISMATCH",
            "Review inputs belong to a different branch.",
        )
    return context


def freshness(db, p, branch, cid):
    if branch["active_review_context_id"] == cid:
        return "current"
    origin = preview_origin(db, p, branch["branch_id"], cid)
    if (
        origin
        and origin["usable"]
        and origin["base_review_context_id"] == branch["active_review_context_id"]
    ):
        return "candidate"
    return "stale"


def conversion_basis(db, p, cid, baseline):
    # A conversion audit can be registered after an otherwise immutable scene.
    # Limit the lookup to documents in the two snapshots being compared.
    return [
        (r["derived_id"], r["id"], r["native"])
        for r in db.execute(
            """SELECT c.id,c.derived_id,c.document->>'source_unit' AS native
               FROM cad_conversions c WHERE c.project_id=%s AND EXISTS (
                 SELECT 1 FROM contexts x JOIN source_manifests m
                   ON m.project_id=x.project_id AND m.id=x.source_manifest_version_id
                 WHERE x.project_id=c.project_id AND x.review_context_id=ANY(%s)
                   AND m.document->'source_version_ids' ? c.derived_id)
               ORDER BY c.derived_id,c.id""",
            (p, [cid, baseline] if baseline else [cid]),
        )
    ]


def inputs(db, p, cid, baseline, analyzer=None):
    context = read_one(db, "contexts", "review_context_id", p, cid)
    current = scene(db, p, context["scene_revision_id"])
    docs = {"context": context, "scene": current}
    for field, table in (
        ("requirement_set", "requirement_sets"),
        ("rule_pack", "rule_packs"),
        ("catalog", "catalogs"),
        ("analysis_profile", "analysis_profiles"),
        ("source_manifest", "source_manifests"),
    ):
        docs[field] = read_one(db, table, "id", p, context[field + "_version_id"])[
            "document"
        ]
    docs["frame"] = read_one(db, "frames", "id", p, current["frame_version_id"])[
        "document"
    ]
    docs["source_hashes"] = [
        [r["id"], r["document"]["sha256"]]
        for r in db.execute(
            "SELECT id,document FROM source_versions WHERE project_id=%s AND id=ANY(%s) ORDER BY id",
            (p, docs["source_manifest"]["source_version_ids"]),
        )
    ]
    if baseline:
        base = read_one(db, "contexts", "review_context_id", p, baseline)
        docs["baseline_context"] = base
        docs["baseline_scene"] = scene(db, p, base["scene_revision_id"])
        docs["baseline_catalog"] = read_one(
            db, "catalogs", "id", p, base["catalog_version_id"]
        )["document"]
        docs["baseline_rule_pack"] = read_one(
            db, "rule_packs", "id", p, base["rule_pack_version_id"]
        )["document"]
    if conversions := conversion_basis(db, p, cid, baseline):
        docs["cad_unit_declarations"] = conversions
    if analyzer:
        physical_profiles.enrich(db, p, docs, analyzer)
    return docs


def authorize_run(db, p, actor, cid, baseline):
    project = db.execute(
        "SELECT document FROM projects WHERE project_id=%s FOR SHARE", (p,)
    ).fetchone()
    if authorize(db, p, actor) not in ROLES:
        raise Problem(403, "FORBIDDEN", "Your role cannot run project calculations.")
    if project["document"]["archived"]:
        raise Problem(
            409, "PROJECT_ARCHIVED", "Reopen the project before running calculations."
        )
    if (
        project["document"]["data_policy"] == "synthetic_only"
        and db.execute(
            """SELECT 1 FROM contexts c JOIN source_manifests m
           ON m.project_id=c.project_id AND m.id=c.source_manifest_version_id
           JOIN source_versions s ON s.project_id=m.project_id AND m.document->'source_version_ids' ? s.id
           WHERE c.project_id=%s AND c.review_context_id=ANY(%s) AND s.document->>'synthetic'='false' LIMIT 1""",
            (p, [cid, baseline] if baseline else [cid]),
        ).fetchone()
    ):
        raise Problem(
            403, "SOURCE_POLICY_DENIED", "The project policy excludes these inputs."
        )


def enqueue(db, p, actor, body, kind):
    checked("CreateAnalysis" if kind == PHYSICAL else "CreateCheck", body)
    analyzer = body.get("analyzer_key")
    bid = body.get("branch_id", "branch_main")
    read_one(db, "branches", "branch_id", p, bid)
    cid, base = body["review_context_id"], body.get("baseline_review_context_id")
    require_context(db, p, bid, cid)
    if base:
        require_context(db, p, bid, base)
    authorize_run(db, p, actor, cid, base)
    docs = inputs(db, p, cid, base, analyzer)
    cad = cad_scene(docs["scene"]) or cad_scene(docs.get("baseline_scene"))
    fingerprint = checked(
        "RunFingerprint",
        {
            "engine": ENGINE[kind] + "." + analyzer if analyzer else ENGINE[kind],
            "engine_version": engine_version(db, analyzer, cad=cad),
            "schema_version": "1.1" if cad else "1.0",
            "model_id": None,
            "prompt_version": None,
            "input_sha256": digest(docs),
            "execution_mode": "local_rules",
        },
    )
    jid = str(uuid4())
    insert_row(
        db,
        "jobs",
        {
            "project_id": p,
            "job_id": jid,
            "kind": kind,
            "status": "queued",
            "review_context_id": cid,
        },
    )
    insert_row(
        db,
        "spatial_runs",
        {
            "project_id": p,
            "id": jid,
            "kind": kind,
            "actor": actor,
            "branch_id": bid,
            "context_id": cid,
            "baseline_id": base,
            "analyzer_key": analyzer,
            "fingerprint": Jsonb(fingerprint),
        },
    )
    return job_view(db, p, jid)


def job_view(db, p, jid):
    job = read_one(db, "jobs", "job_id", p, jid)
    run = read_one(db, "spatial_runs", "id", p, jid)
    done = job["status"] == "succeeded"
    return checked(
        "Job",
        {
            "project_id": p,
            "job_id": jid,
            "type": job["kind"],
            "status": job["status"],
            "review_context_id": run["context_id"],
            "attempt": max(1, job["attempt"]),
            "progress_stage": job["status"],
            "result_id": jid if done else None,
            "result_type": {
                CHECK: "check_run",
                QUANTITY: "quantity_result",
                PHYSICAL: "analysis_run",
            }[run["kind"]]
            if done
            else None,
            "error_code": job["error_code"],
            "input_sha256": run["fingerprint"]["input_sha256"],
        },
    )


def compute(db, p, run, docs):
    from . import spatial_quantities, spatial_rules

    ctx, current, cat = docs["context"], docs["scene"], docs["catalog"]
    common = {
        "review_context_id": run["context_id"],
        "context": ctx,
        "baseline_review_context_id": run["baseline_id"],
        "fingerprint": run["fingerprint"],
    }
    if run["kind"] == CHECK:
        findings = spatial_rules.evaluate(
            db, p, ctx, current, docs["requirement_set"], docs["rule_pack"], cat
        )
        ids = {e["entity_id"] for e in current["entities"]}
        reqs = {r["requirement_id"] for r in docs["requirement_set"]["requirements"]}
        if any(
            set(f["entity_ids"]) - ids or set(f.get("requirement_ids", ())) - reqs
            for f in findings
        ):
            raise Problem(
                422,
                "INVALID_FINDING_REFERENCE",
                "A finding lies outside its immutable context.",
            )
        if len({f["finding_id"] for f in findings}) != len(findings):
            raise Problem(
                422,
                "DUPLICATE_FINDING",
                "Finding identifiers must be unique within a run.",
            )
        content = {
            "check_run_id": run["id"],
            "status": "succeeded",
            "error_code": None,
            "findings": findings,
        }
    elif run["kind"] == PHYSICAL:
        common.pop("baseline_review_context_id")
        content = physical_profiles.calculate(db, p, run, docs)
    else:
        policy = quantity_policy(docs["rule_pack"])
        rows, metrics = spatial_quantities.compute(
            db,
            p,
            ctx,
            current,
            cat,
            docs.get("baseline_scene"),
            policy=policy,
            baseline_context=docs.get("baseline_context"),
            baseline_policy=quantity_policy(docs["baseline_rule_pack"])
            if "baseline_rule_pack" in docs
            else None,
        )
        content = {
            "quantity_run_id": run["id"],
            "rows": rows,
            "metrics": metrics,
            **policy,
        }
    result = {**common, **content}
    refs = set(catalogs.evidence_ids(content))
    if refs:
        contexts = [run["context_id"]]
        if run["kind"] == QUANTITY and run["baseline_id"]:
            contexts.append(run["baseline_id"])
        observed = {
            r["id"]
            for r in db.execute(
                """SELECT DISTINCT e.id FROM contexts c JOIN source_manifests m
               ON m.project_id=c.project_id AND m.id=c.source_manifest_version_id
               JOIN evidence e ON e.project_id=m.project_id AND m.document->'source_version_ids' ? e.source_version_id
               WHERE c.project_id=%s AND c.review_context_id=ANY(%s) AND e.id=ANY(%s)""",
                (p, contexts, list(refs)),
            )
        }
        if observed != refs:
            raise Problem(
                422,
                "INVALID_RESULT_EVIDENCE",
                "A result cites evidence outside its pinned source versions.",
            )
    # Read-time freshness reflects the active branch. Never persist or update a
    # shared latest-result pointer when workers finish out of order.
    checked(SCHEMA[run["kind"]], {**result, "freshness": "stale"})
    return result


def run_job(job):
    from .worker import finish

    p, jid = job["project_id"], job["job_id"]
    try:
        with keep_lease(job):
            with connect() as db:
                run = read_one(db, "spatial_runs", "id", p, jid)
                if run["fingerprint"]["engine_version"] != engine_version(
                    db,
                    run["analyzer_key"],
                    cad=run["fingerprint"]["schema_version"] == "1.1",
                ):
                    raise Problem(
                        409,
                        "ENGINE_VERSION_CHANGED",
                        "Start a new calculation with the installed engine.",
                    )
                authorize_run(
                    db, p, run["actor"], run["context_id"], run["baseline_id"]
                )
            # Do geometry calculations without holding the project/membership lock.
            with connect() as db:
                docs = inputs(
                    db, p, run["context_id"], run["baseline_id"], run["analyzer_key"]
                )
                if digest(docs) != run["fingerprint"]["input_sha256"]:
                    raise Problem(
                        409, "SNAPSHOT_MISMATCH", "Pinned input content changed."
                    )
                result = compute(db, p, run, docs)
            with connect() as db:
                authorize_run(
                    db, p, run["actor"], run["context_id"], run["baseline_id"]
                )
                if conversion_basis(
                    db, p, run["context_id"], run["baseline_id"]
                ) != docs.get("cad_unit_declarations", []):
                    raise Problem(
                        409, "SNAPSHOT_MISMATCH", "CAD conversion evidence changed."
                    )
                if not finish(db, job, "succeeded"):
                    raise LeaseLost()
                insert_row(
                    db,
                    "spatial_results",
                    {"project_id": p, "run_id": jid, "document": Jsonb(result)},
                )
    except LeaseLost:
        return
    except Exception as error:  # noqa: BLE001 -- isolate a failed calculation from other jobs.
        with connect() as db:
            finish(
                db,
                job,
                "failed",
                error.code
                if isinstance(error, Problem)
                else "SPATIAL_CALCULATION_FAILED",
            )


def result_view(db, p, kind, jid, branch=None, snapshot_hashes=None):
    run = read_one(db, "spatial_runs", "id", p, jid)
    if run["kind"] != kind:
        raise Problem(404, "RESOURCE_NOT_FOUND", "Calculation not found.")
    row = db.execute(
        "SELECT document FROM spatial_results WHERE project_id=%s AND run_id=%s",
        (p, jid),
    ).fetchone()
    if not row:
        raise Problem(
            409, "RESULT_NOT_READY", "Check the calculation job for its status."
        )
    branch = branch or read_one(db, "branches", "branch_id", p, run["branch_id"])
    state = freshness(db, p, branch, run["context_id"])
    if state != "stale":
        cache = snapshot_hashes if snapshot_hashes is not None else {}
        key = (run["context_id"], run["baseline_id"], run["analyzer_key"])
        if key not in cache:
            cache[key] = (
                digest(inputs(db, p, *key))
                if conversion_basis(db, p, key[0], key[1])
                else None
            )
        if cache[key] and cache[key] != run["fingerprint"]["input_sha256"]:
            state = "stale"
    return checked(
        SCHEMA[kind],
        {**row["document"], "freshness": state},
    )


def history(db, p, kind, bid, cursor, limit):
    branch = read_one(db, "branches", "branch_id", p, bid)
    before = None
    if cursor:
        run = read_one(db, "spatial_runs", "id", p, cursor)
        if (run["kind"], run["branch_id"]) != (kind, bid):
            raise Problem(
                422, "INVALID_CURSOR", "Select a cursor from this calculation history."
            )
        before = run["sequence"]
    rows = db.execute(
        """SELECT s.id FROM spatial_runs s JOIN spatial_results r ON s.project_id=r.project_id AND s.id=r.run_id
         WHERE s.project_id=%s AND s.branch_id=%s AND s.kind=%s AND (%s::bigint IS NULL OR s.sequence<%s)
         ORDER BY s.sequence DESC LIMIT %s""",
        (p, bid, kind, before, before, limit + 1),
    ).fetchall()
    snapshot_hashes = {}
    return {
        "items": [
            result_view(db, p, kind, r["id"], branch, snapshot_hashes)
            for r in rows[:limit]
        ],
        "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


def register_pack(db, p, doc):
    from . import spatial_rules

    checked("RulePack", doc)
    if doc["project_id"] != p:
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "The rule pack belongs to another project."
        )
    spatial_rules.validate_rule_pack(doc)
    objects = set(quantity_policy(doc)["excluded_entity_ids"]).union(
        *(linked_objects(rule) for rule in doc["rules"])
    )
    known_objects = {
        r["entity_id"]
        for r in db.execute(
            "SELECT DISTINCT entity_id FROM entity_versions WHERE project_id=%s AND entity_id=ANY(%s)",
            (p, list(objects)),
        )
    }
    item_ids = {
        param["value"]
        for rule in doc["rules"]
        for param in rule["parameters"]
        if param["key"] == "catalog_item_id" and param["state"] != "unknown"
    }
    known_items = {
        r["item_id"]
        for r in db.execute(
            """SELECT DISTINCT i->>'catalog_item_id' AS item_id FROM catalogs c
           CROSS JOIN LATERAL jsonb_array_elements(c.document->'items') i
           WHERE c.project_id=%s AND i->>'catalog_item_id'=ANY(%s)""",
            (p, list(item_ids)),
        )
    }
    if objects - known_objects or item_ids - known_items:
        raise Problem(
            422,
            "CROSS_PROJECT_REFERENCE",
            "A registered scope, zone or item does not belong to this project.",
        )
    refs = set(catalogs.evidence_ids(doc))
    available = {
        r["id"]
        for r in db.execute(
            "SELECT id FROM evidence WHERE project_id=%s AND id=ANY(%s)",
            (p, list(refs)),
        )
    }
    if refs != available:
        raise Problem(
            422, "CROSS_PROJECT_REFERENCE", "Rule evidence must belong to the project."
        )
    if not db.execute(
        """INSERT INTO rule_packs VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
        (p, doc["rule_pack_version_id"], Jsonb(doc)),
    ).fetchone():
        raise Problem(
            409, "RULE_PACK_EXISTS", "Choose a new immutable rule pack version ID."
        )
    return doc
