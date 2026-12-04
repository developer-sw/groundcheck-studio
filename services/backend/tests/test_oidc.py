"""Exercise the production verifier using a test issuer and an in-memory JWKS transport."""
import io
import json
import time
from urllib.error import URLError

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from services.backend.app.auth import identity, signing_keys
from services.backend.app.store import Problem


@pytest.fixture
def issuer(monkeypatch):
    issuer_url = "https://issuer.example.test/tenant"
    jwks_url = issuer_url + "/keys"
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("OIDC_ISSUER", issuer_url)
    monkeypatch.setenv("OIDC_JWKS_URL", jwks_url)
    monkeypatch.setenv("OIDC_AUDIENCE", "groundcheck-api")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwks = {"keys": [{**public, "kid": "fixture", "use": "sig", "alg": "RS256"}]}

    class Transport:
        def open(self, request, timeout):
            assert request.full_url == jwks_url
            return io.BytesIO(json.dumps(jwks).encode())

    signing_keys.cache_clear()
    monkeypatch.setattr("urllib.request.build_opener", lambda *handlers: Transport())
    now = int(time.time())

    def issue(*, signing_key=key, kid="fixture", **changes):
        claims = {"iss": issuer_url, "sub": "alice", "aud": "groundcheck-api",
                  "iat": now, "exp": now + 300, **changes}
        return "Bearer " + jwt.encode(claims, signing_key, algorithm="RS256", headers={"kid": kid})

    yield issue
    signing_keys.cache_clear()


def test_verified_subject_is_stable_and_scoped_to_issuer(issuer):
    actor = identity(issuer())
    assert actor.startswith("oidc:")
    assert identity(issuer(email="other@example.test", roles=["owner"])) == actor
    assert identity(issuer(sub="another-person")) != actor


def test_untrusted_or_expired_access_is_rejected(issuer):
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for token in (issuer(aud="studio-browser"), issuer(iss="https://other.example.test"),
                  issuer(exp=int(time.time()) - 1), issuer(signing_key=other_key),
                  issuer(token_use="id"), issuer(kid="missing"), "Bearer local-editor"):
        with pytest.raises(Problem) as exc:
            identity(token)
        assert exc.value.status == 401


def test_unreachable_jwks_is_a_service_error(issuer, monkeypatch):
    def offline(*_):
        raise URLError("Test provider unavailable")

    monkeypatch.setattr("urllib.request.build_opener", offline)
    with pytest.raises(Problem) as exc:
        identity(issuer())
    assert (exc.value.status, exc.value.code) == (503, "OIDC_UNAVAILABLE")


def test_signed_session_and_project_membership_are_independent(client, issuer):
    headers = {"Authorization": issuer(roles=["owner"]), "Idempotency-Key": "oidc-project-creation"}
    assert client.get("/api/v1/projects/project_demo", headers=headers).status_code == 403
    created = client.post("/api/v1/projects", headers=headers,
                          json={"name": "Issuer test", "data_policy": "synthetic_only"})
    assert created.status_code == 201
    path = "/api/v1/projects/" + created.json()["project_id"] + "/membership"
    assert client.get(path, headers=headers).json()["role"] == "owner"
    assert client.get(path, headers={"Authorization": issuer(sub="another", roles=["owner"])}).status_code == 403
