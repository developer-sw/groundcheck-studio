"""AT-31: migrate an already edited v1 database inside a rolled-back transaction."""

import json
from uuid import uuid4

from psycopg import sql
from psycopg.types.json import Jsonb

from services.backend.app import commands
from services.backend.app.store import ROOT, branch_document, checked, connect, digest, seed_bundle


def row_hashes(db, tables):
    """Compare actual stored rows, including PostGIS geometry and historic receipts."""
    result = {}
    for table in tables:
        query = sql.SQL(
            """SELECT md5((to_jsonb(r) - 'active_impact_basis_version_id')::text) AS hash
               FROM {} r ORDER BY hash"""
        ).format(sql.Identifier(table))
        result[table] = [r["hash"] for r in db.execute(query)]
    return result


def test_009_preserves_edited_008_database():
    migrations = ROOT / "services/backend/migrations"
    bundle = json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))
    change = json.loads((ROOT / "fixtures/change_set.json").read_text(encoding="utf8"))
    project = bundle["project"]["project_id"]
    actor = "local-editor"
    namespace = "at31_" + uuid4().hex
    with connect() as db, db.transaction(force_rollback=True):
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(namespace)))
        db.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(sql.Identifier(namespace)))
        for path in sorted(migrations.glob("00[1-8]_*.sql")):
            db.execute(path.read_text(encoding="utf8"))
        assert seed_bundle(db, bundle)
        commands.create(db, project, change)
        preview = commands.preview(db, project, change["change_set_id"], actor)
        body = {k: preview[k] for k in (
            "preview_id", "payload_sha256", "candidate_sha256", "base_review_context_id"
        )}
        body["acknowledged_finding_ids"] = []
        receipt = commands.apply(db, project, actor, "branch_main", change["change_set_id"], '"1"', body)
        checked("CommandReceipt", receipt)
        db.execute(
            "INSERT INTO command_receipts VALUES (%s,%s,'apply','pre-migration',%s,%s)",
            (project, actor, digest(body), Jsonb(receipt)),
        )
        tables = [r["tablename"] for r in db.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = %s ORDER BY tablename", (namespace,)
        )]
        before = row_hashes(db, tables)
        previous_branch = checked("Branch", db.execute("SELECT * FROM branches").fetchone())
        db.execute((migrations / "009_impact_foundation.sql").read_text(encoding="utf8"))
        assert row_hashes(db, tables) == before
        current = db.execute("SELECT * FROM branches").fetchone()
        assert current["active_impact_basis_version_id"] is None
        assert branch_document(current) == previous_branch
        assert db.execute("SELECT response FROM command_receipts").fetchone()["response"] == receipt


def test_011_preserves_p2_ledger_and_existing_scene():
    migrations = ROOT / "services/backend/migrations"
    bundle = json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))
    namespace = "at31_" + uuid4().hex
    with connect() as db, db.transaction(force_rollback=True):
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(namespace)))
        db.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(sql.Identifier(namespace)))
        for path in sorted(migrations.glob("*.sql")):
            if int(path.name.split("_")[0]) <= 10:
                db.execute(path.read_text(encoding="utf8"))
        assert seed_bundle(db, bundle)
        project = bundle["project"]["project_id"]
        context = bundle["review_context"]["review_context_id"]
        db.execute("INSERT INTO jobs(project_id,job_id,review_context_id,kind,status) VALUES (%s,'old',%s,'requirement_extraction','failed')",
                   (project, context))
        db.execute("""INSERT INTO ai_usage_runs(project_id,job_id,provider,requested_model,input_sha256,
                   wire_sha256,state,reserved_usd) VALUES (%s,'old','anthropic','test-model',%s,%s,'unresolved',0.25)""",
                   (project, "a"*64, "b"*64))
        tables = [r["tablename"] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname=%s", (namespace,))]
        def snapshot():
            return {name: db.execute(sql.SQL("SELECT md5(to_jsonb(t)::text) AS h FROM {} t ORDER BY h")
                                     .format(sql.Identifier(name))).fetchall() for name in tables}
        before = snapshot()
        db.execute((migrations / "011_change_impact.sql").read_text(encoding="utf8"))
        assert snapshot() == before
        assert db.execute("SELECT count(*) AS n FROM change_impact_results").fetchone()["n"] == 0
