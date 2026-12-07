"""Shared, credential-bound HTTPS transport for schema-constrained model responses."""

import json
import os

import httpx
from jsonschema import Draft202012Validator
from . import ai_accounting as ledger
from .ai_accounting import ProviderError
from .store import digest

RESPONSES_URL = "https://api.openai.com/v1/responses"


def request_structured(model, instructions, data, name, schema, *, max_output_tokens):
    context = ledger.dispatch.get()
    kind, configured_model = ledger.selection()
    if context and (context[1]["engine"] != ledger.ENGINE[kind] or model != configured_model):
        raise ProviderError("AI_PROVIDER_CHANGED")
    if kind == "anthropic":
        from .claude_messages import structured
        return structured(model, instructions, data, schema, max_output_tokens)
    secret = os.getenv("OPENAI_API_KEY", "").strip()
    if not secret or not model or not model.strip():
        raise ProviderError("AI_NOT_CONFIGURED")
    payload = {
        "model": model,
        "instructions": instructions,
        "input": json.dumps(data, ensure_ascii=False),
        "text": {
            "format": {
                "type": "json_schema",
                "name": name,
                "strict": True,
                "schema": schema,
            }
        },
        "store": False,
        "max_output_tokens": max_output_tokens,
    }
    ids = ledger.reserve("openai", model, wire_hash=digest(payload))
    try:
        # The destination is fixed; credentials must not follow an HTTP redirect.
        with httpx.Client(
            follow_redirects=False, trust_env=False, timeout=httpx.Timeout(45, connect=8)
        ) as client:
            response = client.post(
                RESPONSES_URL, json=payload, headers={"Authorization": f"Bearer {secret}"}
            )
    except httpx.TimeoutException:
        ledger.settle(ids, "unresolved", code="AI_TIMEOUT")
        raise ProviderError("AI_TIMEOUT") from None
    except httpx.RequestError:
        ledger.settle(ids, "unresolved", code="AI_CONNECTION_FAILED")
        raise ProviderError("AI_CONNECTION_FAILED") from None
    if not response.is_success:
        ledger.settle(ids, "released" if response.status_code in (400,401,403,404,429) else "unresolved",
                      code="AI_PROVIDER_ERROR")
    if response.status_code in (401, 403):
        raise ProviderError("AI_AUTH_FAILED")
    if response.status_code == 429:
        raise ProviderError("AI_RATE_LIMITED")
    if not response.is_success:
        raise ProviderError("AI_PROVIDER_ERROR")
    try:
        envelope = response.json()
        if not isinstance(envelope, dict):
            raise TypeError
        from .claude_messages import safe_id
        ledger.settle(ids, "unpriced", model=safe_id(envelope.get("model")),
                      usage=ledger.usage_numbers(envelope.get("usage")),
                      request_id=safe_id(response.headers.get("x-request-id")))
        if envelope.get("status") == "incomplete":
            raise ProviderError("AI_INCOMPLETE")
        if envelope.get("status") != "completed":
            raise ProviderError("AI_PROVIDER_ERROR")
        actual_model = envelope["model"]
        if not isinstance(actual_model, str) or not actual_model.strip():
            raise ValueError
        parts = [
            part
            for item in envelope["output"]
            if item["type"] == "message" and item.get("role") == "assistant"
            for part in item["content"]
        ]
        if any(part["type"] == "refusal" for part in parts):
            raise ProviderError("AI_REFUSED")
        texts = [part["text"] for part in parts if part["type"] == "output_text"]
        if len(texts) != 1:
            raise ValueError
        output = json.loads(texts[0])
        if not Draft202012Validator(schema).is_valid(output):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        ledger.settle(ids, "unresolved", code="AI_INVALID_OUTPUT")
        raise ProviderError("AI_INVALID_OUTPUT") from None
    return output, actual_model
