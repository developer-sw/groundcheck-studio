from typing import Annotated

from fastapi import Depends, Header
from psycopg.types.json import Jsonb
from pydantic import JsonValue, RootModel

from .auth import identity
from .store import Problem, connect, digest


class Document(RootModel[dict[str, JsonValue]]):
    """JSON envelope. The canonical Draft 2020-12 schema validates each domain DTO."""


Actor = Annotated[str, Depends(identity)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=120)]


def authorize(db, project, actor, write=False, manage=False):
    member = db.execute(
        "SELECT role FROM memberships WHERE project_id=%s AND user_id=%s FOR SHARE",
        (project, actor),
    ).fetchone()
    role = member["role"] if member else None
    if (
        not role
        or (manage and role != "owner")
        or (write and role not in ("editor", "owner"))
    ):
        raise Problem(403, "FORBIDDEN", "Insufficient project permissions.")
    return role


def mutate(
    project, actor, key, operation, payload, action, *, manage=False, roles=None, authorize_replay=None
):
    with connect() as db:
        # Serialize this project's short commands. Both the dedup lookup and the branch CAS
        # see the preceding transaction's commit under PostgreSQL READ COMMITTED.
        record = db.execute(
            "SELECT document FROM projects WHERE project_id=%s FOR NO KEY UPDATE", (project,)
        ).fetchone()
        role = authorize(db, project, actor, write=roles is None, manage=manage)
        if roles is not None and role not in roles:
            raise Problem(
                403, "FORBIDDEN", "Your project role cannot perform this operation."
            )
        if roles is not None and record["document"].get("archived"):
            raise Problem(
                409, "PROJECT_ARCHIVED", "Reopen this project before making changes."
            )
        fingerprint = digest(payload)
        prior = db.execute(
            """SELECT request_sha256,response FROM command_receipts
                              WHERE project_id=%s AND actor=%s AND operation=%s AND key=%s""",
            (project, actor, operation, key),
        ).fetchone()
        if prior:
            if prior["request_sha256"] != fingerprint:
                raise Problem(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    "This key already identifies a different request.",
                )
            if authorize_replay is not None:
                authorize_replay(db, prior["response"])
            return prior["response"]
        result = action(db)
        db.execute(
            "INSERT INTO command_receipts VALUES (%s,%s,%s,%s,%s,%s)",
            (project, actor, operation, key, fingerprint, Jsonb(result)),
        )
    return result
