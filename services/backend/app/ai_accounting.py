"""Durable dispatch fence and shared Claude credit ledger. All monetary values are USD."""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from psycopg.types.json import Jsonb

from .store import Problem, connect


class ProviderError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


ENGINE = {"anthropic": "anthropic_messages", "openai": "openai_responses"}
dispatch = ContextVar("studio_ai_dispatch", default=None)
MILLION = Decimal(1_000_000)


def selection():
    kind = os.getenv("AI_PROVIDER", "").strip().lower() or "openai"
    if kind not in ENGINE:
        raise ProviderError("AI_PROVIDER_UNSUPPORTED")
    return kind, os.getenv(kind.upper() + "_MODEL", "").strip() or None


def configured_provider():
    try:
        return selection()
    except ProviderError as exc:
        raise Problem(503, exc.code, "Check the configured AI provider.") from None


def money(name):
    try:
        value = Decimal(os.environ[name])
        if (
            not value.is_finite()
            or value < 0
            or value.as_tuple().exponent < -9
            or value > 1_000_000
        ):
            raise ValueError
        return value
    except (KeyError, InvalidOperation, ValueError):
        raise ProviderError("AI_BUDGET_NOT_CONFIGURED") from None


def policy(model):
    now = datetime.now(timezone.utc)
    if os.getenv("ANTHROPIC_SPEND_APPROVED") != "true":
        raise ProviderError("AI_SPEND_NOT_APPROVED")
    if not model or model != os.getenv("ANTHROPIC_MODEL"):
        raise ProviderError("AI_MODEL_NOT_ALLOWED")
    try:
        until = os.environ["ANTHROPIC_APPROVAL_UNTIL"]
        if len(until) == 10:
            expired = now.date() > date.fromisoformat(until)
        else:
            deadline = datetime.fromisoformat(until)
            if deadline.tzinfo is None:
                raise ValueError("Approval timestamp requires a UTC offset.")
            expired = now >= deadline
        as_of = date.fromisoformat(os.environ["ANTHROPIC_PRICE_DATE"])
    except (KeyError, ValueError):
        raise ProviderError("AI_BUDGET_NOT_CONFIGURED") from None
    if expired or as_of > now.date():
        raise ProviderError("AI_APPROVAL_EXPIRED")
    limit = min(
        Decimal(35),
        money("ANTHROPIC_VERIFIED_CREDIT_USD"),
        money("ANTHROPIC_TEAM_LIMIT_USD"),
    )
    keep = money("ANTHROPIC_KEEP_USD")
    inp, out = (
        money("ANTHROPIC_INPUT_USD_PER_MTOK"),
        money("ANTHROPIC_OUTPUT_USD_PER_MTOK"),
    )
    if min(keep, inp, out) <= 0:
        raise ProviderError("AI_BUDGET_NOT_CONFIGURED")
    return max(limit - keep, Decimal(0)), {
        "model": model,
        "as_of": str(as_of),
        "input_per_million": str(inp),
        "output_per_million": str(out),
        "currency": "USD",
    }


@contextmanager
def job_dispatch(job, fingerprint, check):
    token = dispatch.set((job, fingerprint, check))
    try:
        yield
    finally:
        dispatch.reset(token)


def totals(db):
    row = db.execute("""SELECT COALESCE(sum(cost_usd),0) AS spent,
        COALESCE(sum(reserved_usd) FILTER (WHERE state IN ('reserved','unresolved')),0) AS held
        FROM ai_usage_runs WHERE provider='anthropic'""").fetchone()
    return row["spent"], row["held"]


def usage_numbers(raw, prefix=""):
    """Persist measured counters only, never arbitrary content from an HTTP response."""
    import re

    result = {}
    for key, value in raw.items() if isinstance(raw, dict) else ():
        if not re.fullmatch(r"[a-z_0-9]{1,60}", key) or len(prefix) > 140:
            continue
        name = prefix + key
        if type(value) is int and 0 <= value < 2**53:
            result[name] = value
        elif isinstance(value, dict):
            result.update(usage_numbers(value, name + "."))
    return result


def reserve(provider, model, bound=Decimal(0), price=None, *, wire_hash):
    context = dispatch.get()
    if context is None:
        if provider == "anthropic":
            raise ProviderError("AI_JOB_REQUIRED")
        return None  # Existing OpenAI transport unit callers.
    job, fingerprint, check = context
    ids = (job["project_id"], job["job_id"])
    with connect() as db:
        db.execute("SELECT id FROM ai_budget_guard WHERE id=1 FOR UPDATE")
        check(db)
        if not db.execute(
            """SELECT 1 FROM jobs WHERE project_id=%s AND job_id=%s
            AND lease_token=%s AND status='running' AND lease_until>clock_timestamp() FOR SHARE""",
            (*ids, job["lease_token"]),
        ).fetchone():
            raise ProviderError("AI_LEASE_LOST")
        prior = db.execute(
            """SELECT job_id,state FROM ai_usage_runs
            WHERE project_id=%s AND (job_id=%s OR
                (input_sha256=%s AND provider=%s AND state IN ('reserved','unresolved')))""",
            (*ids, fingerprint["input_sha256"], provider),
        ).fetchall()
        # A legacy unbudgeted OpenAI run permits one explicitly requested recovery.
        # Claude never sends again for this input while any charge is unresolved.
        if any(r["job_id"] == ids[1] or r["state"] == "reserved" for r in prior) or len(
            prior
        ) >= (1 if provider == "anthropic" else 2):
            raise ProviderError("AI_ACCOUNTING_PENDING")
        if provider == "anthropic":
            limit, current = policy(model)
            if current != price or bound <= 0:
                raise ProviderError("AI_BUDGET_NOT_CONFIGURED")
            spent, held = totals(db)
            if bound + spent + held > limit:
                raise ProviderError("AI_BUDGET_EXHAUSTED")
        db.execute(
            """INSERT INTO ai_usage_runs
            (project_id,job_id,provider,requested_model,input_sha256,wire_sha256,state,reserved_usd,pricing)
            VALUES(%s,%s,%s,%s,%s,%s,'reserved',%s,%s)""",
            (
                *ids,
                provider,
                model,
                fingerprint["input_sha256"],
                wire_hash,
                bound,
                Jsonb(price) if price else None,
            ),
        )
    return ids


def settle(
    ids, state, *, model=None, usage=None, cost=None, code=None, request_id=None
):
    if ids is None:
        return
    with connect() as db:
        db.execute("SELECT id FROM ai_budget_guard WHERE id=1 FOR UPDATE")
        db.execute(
            """UPDATE ai_usage_runs SET state=%s,actual_model=%s,usage=%s,
            cost_usd=%s,error_code=%s,provider_request_id=%s,finished_at=clock_timestamp()
            WHERE project_id=%s AND job_id=%s AND state='reserved'""",
            (
                state,
                model,
                Jsonb(usage) if usage is not None else None,
                cost,
                code,
                request_id,
                *ids,
            ),
        )


def reconcile(project, job, amount, reference):
    if not amount.is_finite() or amount < 0 or not reference.strip():
        raise ValueError(
            "A confirmed nonnegative amount and billing reference are required."
        )
    with connect() as db:
        db.execute("SELECT id FROM ai_budget_guard WHERE id=1 FOR UPDATE")
        row = db.execute(
            """SELECT u.*,j.status FROM ai_usage_runs u JOIN jobs j USING(project_id,job_id)
            WHERE project_id=%s AND job_id=%s FOR UPDATE OF u""",
            (project, job),
        ).fetchone()
        if (
            row
            and row["state"] == "reconciled"
            and (row["cost_usd"], row["reconciliation_ref"]) == (amount, reference)
        ):
            return
        if (
            not row
            or row["status"] not in ("failed", "succeeded", "cancelled")
            or row["state"] not in ("reserved", "unresolved", "estimated", "unpriced")
        ):
            raise ValueError(
                "Select a terminal job with an unreconciled provider charge."
            )
        db.execute(
            """UPDATE ai_usage_runs SET state='reconciled',cost_usd=%s,reconciliation_ref=%s,
            finished_at=COALESCE(finished_at,clock_timestamp()) WHERE project_id=%s AND job_id=%s""",
            (amount, reference, project, job),
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Reconcile one terminal job with a verified provider billing record"
    )
    for arg in ("project", "job", "usd", "reference"):
        parser.add_argument(arg)
    args = parser.parse_args()
    reconcile(args.project, args.job, Decimal(args.usd), args.reference)
