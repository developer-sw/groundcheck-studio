"""Run as python -m services.backend.app.manage migrate|seed."""

import argparse
import hashlib
import json

from .store import ROOT, connect, seed_bundle


def migrate(db):
    db.execute("SELECT pg_advisory_xact_lock(472192753)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS migration_log (name text PRIMARY KEY, sha256 text NOT NULL)"
    )
    for path in sorted((ROOT / "services/backend/migrations").glob("*.sql")):
        sql = path.read_text(encoding="utf8")
        checksum = hashlib.sha256(sql.encode()).hexdigest()
        previous = db.execute(
            "SELECT sha256 FROM migration_log WHERE name=%s", (path.name,)
        ).fetchone()
        if previous:
            if previous["sha256"] != checksum:
                raise RuntimeError(f"Changed migration: {path.name}")
            continue
        db.execute(sql)
        db.execute("INSERT INTO migration_log VALUES (%s,%s)", (path.name, checksum))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["migrate", "seed", "seed-physical"])
    parser.add_argument("--project-id", default="project_physical_demo")
    args = parser.parse_args()
    with connect() as db:
        if args.operation == "migrate":
            migrate(db)
        elif args.operation == "seed-physical":
            from .physical_fixture import seed_study

            created = seed_study(db, args.project_id)
            print("Created physical study." if created else "Physical study project already exists.")
        else:
            created = seed_bundle(
                db, json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))
            )
            print("Seeded synthetic project." if created else "Synthetic project already exists.")


if __name__ == "__main__":
    main()
