"""PostGIS integration tests use a disposable schema per test."""
import json
import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from services.backend.app.api import app
from services.backend.app.manage import migrate
from services.backend.app.store import ROOT, connect, seed_bundle


@pytest.fixture(autouse=True)
def isolated_provider_settings(monkeypatch):
    # Tests install their own mock transports and synthetic approval settings.
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_MODEL", "ANTHROPIC_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AI_PROVIDER", "openai")
    monkeypatch.setenv("ANTHROPIC_SPEND_APPROVED", "false")


@pytest.fixture
def client(monkeypatch):
    # Keep passwords out of connection strings rendered by pytest on connection failures.
    params = conninfo_to_dict(os.environ["DATABASE_URL"])
    if "password" in params:
        monkeypatch.setenv("PGPASSWORD", params.pop("password"))
    url = make_conninfo(**params)
    bundle = json.loads((ROOT / "fixtures/demo_bundle.json").read_text(encoding="utf8"))
    schema_name = "scene_test_" + uuid4().hex
    schema = sql.Identifier(schema_name)
    with psycopg.connect(url) as db:
        db.execute("CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public")
        db.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
    try:
        monkeypatch.setenv(
            "DATABASE_URL", make_conninfo(url, options=f"-c search_path={schema_name},public")
        )
        monkeypatch.setenv("APP_ENV", "development")
        monkeypatch.setenv("DEV_AUTH_ENABLED", "true")
        with connect() as db:
            migrate(db)
            assert seed_bundle(db, bundle)
            assert not seed_bundle(db, bundle)
            migrate(db)
        with TestClient(app, headers={"Authorization": "Bearer local-editor"}) as session:
            yield session
    finally:
        with psycopg.connect(url) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
