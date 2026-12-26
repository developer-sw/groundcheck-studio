"""Write a standalone Compose file for the synthetic browser and PostGIS tests.

Run from a fresh worktree. Never read .env, overwrite an existing cluster
configuration, inherit cloud provider settings or start any services here.
"""

import secrets
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".local" / "gc01" / "compose.yaml"
PORTS = {"db": 28103, "objects": 28104, "api": 28105, "web": 28106}


def configuration():
    base = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf8"))
    services = base["services"]
    if set(services) != set(PORTS) | {"init", "worker"}:
        raise ValueError("Review new services before generating an isolated test stack.")
    password = secrets.token_hex(20)
    storage = {
        "S3_BUCKET": "gc01-qa",
        "AWS_ACCESS_KEY_ID": services["objects"]["environment"]["AWS_ACCESS_KEY_ID"],
        "AWS_SECRET_ACCESS_KEY": secrets.token_hex(20),
    }
    backend = {
        **storage,
        "S3_ENDPOINT": "http://objects:8333",
        "DATABASE_URL": f"postgresql://groundcheck:{password}@db:5432/gc01qa",
    }
    for name, spec in services.items():
        if name in PORTS:
            internal = spec["ports"][0].split(":")[-1]
            spec["ports"] = [f"127.0.0.1:{PORTS[name]}:{internal}"]
        if name in {"objects", "db"}:
            spec["image"] = f"gc01-{name}:qa"
        else:
            spec["image"] = "gc01-web:qa" if name == "web" else "gc01-backend:qa"
            spec["build"]["context"] = str(ROOT)
        if name == "db":
            spec["environment"] = {
                "POSTGRES_DB": "gc01qa",
                "POSTGRES_USER": "groundcheck",
                "POSTGRES_PASSWORD": password,
            }
            spec["healthcheck"]["test"][-1] = "gc01qa"
        elif name == "objects":
            spec["environment"] = storage
        elif name == "web":
            spec["environment"] = {
                "API_PROXY_TARGET": "http://api:8000",
                "APP_ENV": "development",
                "STUDIO_LOCAL_AUTH": "true",
            }
            spec["volumes"] = [f"{ROOT / 'apps/web/src'}:/studio/apps/web/src:ro"]
        else:
            spec["environment"] = backend.copy()
            if name == "api":
                spec["environment"].update(APP_ENV="development", DEV_AUTH_ENABLED="true")
            if name in {"api", "worker"}:
                spec["volumes"] = [
                    f"{ROOT / folder}:/studio/{folder}:ro" for folder in ("services/backend", "scripts")
                ]
    output = yaml.safe_dump({
        "name": "gc01-qa",
        "services": services,
        "volumes": {"pgdata": None, "objectdata": None},
    })
    if "${" in output:
        raise ValueError("Isolated QA must not depend on shell variables.")
    return output


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        raise SystemExit("GC-01 configuration already exists. Reuse it with its own volumes.")
    config = configuration()
    with OUT.open("x", encoding="utf8") as target:
        target.write(config)
