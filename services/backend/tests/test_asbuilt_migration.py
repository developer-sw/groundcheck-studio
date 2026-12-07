"""AT-31. Upgrade a populated P3 schema without altering its existing tables."""

import json
from uuid import uuid4

from psycopg import sql

from services.backend.app import commands
from services.backend.app.store import ROOT, connect, seed_bundle


def test_additive_012_keeps_row_contents_and_supports_older_command_engine():
    migrations = ROOT / "services/backend/migrations"
    namespace = "at31_" + uuid4().hex
    bundle = json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))
    change = json.loads((ROOT / "fixtures/change_set.json").read_text(encoding="utf8"))
    project = bundle["project"]["project_id"]
    with connect() as db, db.transaction(force_rollback=True):
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(namespace)))
        db.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(sql.Identifier(namespace)))
        for path in sorted(migrations.glob("*.sql")):
            if int(path.name.split("_")[0]) <= 11:
                db.execute(path.read_text(encoding="utf8"))
        assert seed_bundle(db, bundle)
        commands.create(db, project, change)
        preview = commands.preview(db, project, change["change_set_id"], "local-editor")
        body = {
            k: preview[k]
            for k in ("preview_id", "candidate_sha256", "payload_sha256", "base_review_context_id")
        }
        receipt = commands.apply(
            db,
            project,
            "local-editor",
            "branch_main",
            change["change_set_id"],
            '"1"',
            {**body, "acknowledged_finding_ids": []},
        )
        tables = [
            r["tablename"]
            for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname=%s", (namespace,))
        ]

        def snapshot():
            return {
                name: db.execute(
                    sql.SQL("SELECT md5(to_jsonb(r)::text) AS h FROM {} r ORDER BY h").format(
                        sql.Identifier(name)
                    )
                ).fetchall()
                for name in tables
            }

        before = snapshot()
        db.execute((migrations / "012_field_as_built.sql").read_text(encoding="utf8"))
        assert snapshot() == before
        assert (
            db.execute("SELECT active_review_context_id FROM branches").fetchone()[
                "active_review_context_id"
            ]
            == receipt["review_context_id"]
        )
        assert db.execute("SELECT count(*) AS n FROM as_built_runs").fetchone()["n"] == 0
