"""Anthropic Messages adapter. No redirects, SDK retries, tools or implicit provider fallback."""

import json
import os
import re
from decimal import Decimal
from urllib.parse import quote

import httpx
from jsonschema import Draft202012Validator

from . import ai_accounting as ledger
from .ai_accounting import ProviderError
from .store import digest

BASE = "https://api.anthropic.com/v1"


def status_code(status):
    return {
        401: "AI_AUTH_FAILED",
        403: "AI_MODEL_NOT_ALLOWED",
        404: "AI_MODEL_NOT_ALLOWED",
        429: "AI_RATE_LIMITED",
        400: "AI_REQUEST_REJECTED",
    }.get(status, "AI_PROVIDER_ERROR")


def envelope(response):
    try:
        result = response.json()
        if isinstance(result, dict):
            return result
    except ValueError:
        pass
    raise ProviderError("AI_INVALID_OUTPUT")


def safe_id(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value):
        return value
    return None


def tokens(value):
    return type(value) is int and 0 <= value < 2**53


def zero_counters(value):
    if isinstance(value, dict):
        return all(zero_counters(item) for item in value.values())
    return value is None or (tokens(value) and value == 0)


def standard_usage(raw):
    if not isinstance(raw, dict) or not all(
        tokens(raw.get(k)) for k in ("input_tokens", "output_tokens")
    ):
        return False
    if raw.get("service_tier") not in (None, "standard") or raw.get("speed") not in (
        None,
        "standard",
    ):
        return False
    if raw.get("inference_geo") not in (None, "global"):
        return False
    details = raw.get("output_tokens_details")
    if details is not None:
        if not isinstance(details, dict):
            return False
        # Messages bills output_tokens inclusively. Only this documented subset
        # may be nonzero without a separate price.
        thinking = details.get("thinking_tokens")
        if not tokens(thinking) or thinking > raw["output_tokens"]:
            return False
        if any(
            not zero_counters(v) for k, v in details.items() if k != "thinking_tokens"
        ):
            return False
    metadata = {
        "input_tokens",
        "output_tokens",
        "output_tokens_details",
        "service_tier",
        "speed",
        "inference_geo",
    }
    return all(
        zero_counters(value) for key, value in raw.items() if key not in metadata
    )


def answer_text(parts):
    """Extract the sole structured answer from a tool-free Messages response."""
    if not isinstance(parts, list):
        raise TypeError
    answer = None
    for part in parts:
        match part:
            case {"type": "text", "text": str() as text} if answer is None:
                answer = text
            case {"type": "thinking", "thinking": str(), "signature": str()}:
                continue
            case {"type": "redacted_thinking", "data": str()}:
                continue
            case _:
                raise ValueError
    if answer is None:
        raise ValueError
    return answer


def reject_non_json_number(_):
    raise ValueError


def structured(model, instructions, data, schema, max_output):
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not key or not model:
        raise ProviderError("AI_NOT_CONFIGURED")
    _, price = ledger.policy(model)
    if not safe_id(model):
        raise ProviderError("AI_MODEL_NOT_ALLOWED")
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    ids = None
    try:
        with httpx.Client(
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(45, connect=8),
        ) as client:
            discovery = client.get(
                BASE + "/models/" + quote(model, safe=""), headers=headers
            )
            if not discovery.is_success:
                raise ProviderError(status_code(discovery.status_code))
            info = envelope(discovery)
            capabilities = info.get("capabilities")
            structured_output = (
                capabilities.get("structured_outputs")
                if isinstance(capabilities, dict)
                else None
            )
            if (
                info.get("id") != model
                or not isinstance(structured_output, dict)
                or structured_output.get("supported") is not True
                or not tokens(info.get("max_input_tokens"))
                or info["max_input_tokens"] == 0
                or not tokens(info.get("max_tokens"))
                or info["max_tokens"] == 0
            ):
                raise ProviderError("AI_MODEL_NOT_ALLOWED")
            limit = min(max_output, info["max_tokens"])
            payload = {
                "model": model,
                "max_tokens": limit,
                "system": instructions,
                "service_tier": "standard_only",
                "messages": [
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)}
                ],
                "output_config": {"format": {"type": "json_schema", "schema": schema}},
            }
            # Reserve the published input-window maximum including hidden schema instructions.
            maximum = (
                info["max_input_tokens"] * Decimal(price["input_per_million"])
                + limit * Decimal(price["output_per_million"])
            ) / ledger.MILLION
            ids = ledger.reserve(
                "anthropic", model, maximum, price, wire_hash=digest(payload)
            )
            response = client.post(BASE + "/messages", headers=headers, json=payload)
    except httpx.RequestError as exc:
        code = (
            "AI_TIMEOUT"
            if isinstance(exc, httpx.TimeoutException)
            else "AI_CONNECTION_FAILED"
        )
        ledger.settle(ids, "unresolved", code=code)
        raise ProviderError(code) from None
    rid = safe_id(response.headers.get("request-id"))
    if not response.is_success:
        code = status_code(response.status_code)
        state = (
            "released"
            if response.status_code in (400, 401, 403, 404, 429)
            else "unresolved"
        )
        ledger.settle(
            ids,
            state,
            cost=Decimal(0) if state == "released" else None,
            code=code,
            request_id=rid,
        )
        raise ProviderError(code)
    try:
        body = envelope(response)
    except ProviderError:
        ledger.settle(ids, "unresolved", code="AI_INVALID_OUTPUT", request_id=rid)
        raise
    actual = safe_id(body.get("model"))
    raw = body.get("usage")
    usage = ledger.usage_numbers(raw)
    complete = actual == model and standard_usage(raw)
    cost = None
    if complete:
        cost = (
            raw["input_tokens"] * Decimal(price["input_per_million"])
            + raw["output_tokens"] * Decimal(price["output_per_million"])
        ) / ledger.MILLION
    ledger.settle(
        ids,
        "estimated" if complete else "unresolved",
        model=actual,
        usage=usage,
        cost=cost,
        request_id=rid,
        code=None if complete else "AI_ACCOUNTING_PENDING",
    )
    if not complete:
        raise ProviderError("AI_ACCOUNTING_PENDING")
    if body.get("stop_reason") == "refusal":
        raise ProviderError("AI_REFUSED")
    if body.get("stop_reason") != "end_turn":
        raise ProviderError("AI_INCOMPLETE")
    try:
        result = json.loads(
            answer_text(body["content"]), parse_constant=reject_non_json_number
        )
        if not Draft202012Validator(schema).is_valid(result):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise ProviderError("AI_INVALID_OUTPUT") from None
    return result, actual
