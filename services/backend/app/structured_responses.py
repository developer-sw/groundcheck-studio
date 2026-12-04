"""Shared, credential-bound HTTPS transport for schema-constrained model responses."""

import json
import os

import httpx
from jsonschema import Draft202012Validator

RESPONSES_URL = "https://api.openai.com/v1/responses"


class ProviderError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def request_structured(model, instructions, data, name, schema, *, max_output_tokens):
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
    try:
        # The destination is fixed; credentials must not follow an HTTP redirect.
        with httpx.Client(
            follow_redirects=False, trust_env=False, timeout=httpx.Timeout(45, connect=8)
        ) as client:
            response = client.post(
                RESPONSES_URL, json=payload, headers={"Authorization": f"Bearer {secret}"}
            )
    except httpx.TimeoutException:
        raise ProviderError("AI_TIMEOUT") from None
    except httpx.RequestError:
        raise ProviderError("AI_CONNECTION_FAILED") from None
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
        raise ProviderError("AI_INVALID_OUTPUT") from None
    return output, actual_model
