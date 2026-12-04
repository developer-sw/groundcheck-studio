"""Validate an API access token. Project membership is checked separately per request."""
import hashlib
import json
import os
from functools import lru_cache
from typing import Annotated
from urllib.parse import urlsplit

import jwt
from fastapi import Header

from .store import Problem

LOCAL_IDENTITIES = {"local-editor", "local-reviewer", "local-viewer"}


@lru_cache(maxsize=4)
def signing_keys(url):
    return jwt.PyJWKClient(url, timeout=4, lifespan=300)


def unauthorized():
    return Problem(401, "UNAUTHENTICATED", "A valid API access token is required.")


def identity(authorization: Annotated[str | None, Header()] = None):
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 16384:
        raise unauthorized()
    if token in LOCAL_IDENTITIES:
        if os.getenv("APP_ENV") == "development" and os.getenv("DEV_AUTH_ENABLED") == "true":
            return token
        raise unauthorized()

    issuer = os.getenv("OIDC_ISSUER", "")
    audience = os.getenv("OIDC_AUDIENCE", "")
    jwks = os.getenv("OIDC_JWKS_URL", "")
    if not issuer or not audience or not jwks:
        raise unauthorized()
    if audience == os.getenv("OIDC_CLIENT_ID"):
        raise Problem(503, "OIDC_CONFIGURATION", "Configure a distinct API resource audience.")
    if any(urlsplit(url).scheme != "https" or not urlsplit(url).hostname for url in (issuer, jwks)):
        raise Problem(503, "OIDC_CONFIGURATION", "Configure HTTPS issuer and JWKS URLs.")
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise unauthorized()
        key = signing_keys(jwks).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token, key.key, algorithms=["RS256"], audience=audience, issuer=issuer,
            options={"require": ["iss", "sub", "aud", "exp", "iat"]},
        )
        if not claims["sub"] or claims.get("token_use", "access") != "access":
            raise unauthorized()
    except jwt.PyJWKClientConnectionError as exc:
        raise Problem(503, "OIDC_UNAVAILABLE", "Cannot reach the configured signing keys.") from exc
    except jwt.PyJWTError as exc:
        raise unauthorized() from exc
    # Stable domain ID, independent of email/display name and safe for contract path parameters.
    principal = json.dumps([issuer, claims["sub"]], ensure_ascii=False, separators=(",", ":"))
    return "oidc:" + hashlib.sha256(principal.encode()).hexdigest()
