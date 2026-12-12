"""Tests for /production/verify Swagger OpenAPI Bearer configuration, header extraction, and RS256 validation."""
import base64
import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Dict, Tuple

from dotenv import dotenv_values

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

import main
from api.production import router as production_router
from security.middleware import (
    ReplayMitigationTable,
    RS256JWTVerifier,
    SecurityMiddleware,
)
from services.crypto_audit_emitter import CryptoAuditEmitter


def _generate_rsa_keypair() -> Tuple[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return private_pem, public_pem


@pytest.fixture
def rsa_keys() -> Tuple[str, str]:
    return _generate_rsa_keypair()


@pytest.fixture
def other_rsa_keys() -> Tuple[str, str]:
    return _generate_rsa_keypair()


@pytest.fixture
def prod_test_client(rsa_keys: Tuple[str, str]) -> TestClient:
    _, pub_pem = rsa_keys
    app = FastAPI()
    verifier = RS256JWTVerifier(public_key_pem=pub_pem)
    app.state.verifier = verifier
    app.state.audit_emitter = CryptoAuditEmitter()
    app.add_middleware(
        SecurityMiddleware,
        verifier=verifier,
        replay_table=ReplayMitigationTable(),
    )
    app.include_router(production_router)
    return TestClient(app)


def _sign_rs256(
    priv_pem: str,
    *,
    sub: str = "tantra-sarathi-reader",
    iss: str = "tantra-sarathi",
    aud: str = "masterdb",
    jti: str = "jti-prod-verify-1",
    exp_offset: int = 300,
    roles=None,
) -> str:
    now = int(time.time())
    payload: Dict[str, object] = {
        "sub": sub,
        "roles": roles if roles is not None else ["operator"],
        "iss": iss,
        "aud": aud,
        "jti": jti,
        "iat": now,
        "exp": now + exp_offset,
    }
    return jwt.encode(payload, priv_pem, algorithm="RS256")


def test_openapi_spec_declares_http_bearer_for_production_routes() -> None:
    spec = main.app.openapi()
    schemes = spec.get("components", {}).get("securitySchemes", {})
    assert "HTTPBearer" in schemes
    assert schemes["HTTPBearer"]["type"] == "http"
    assert schemes["HTTPBearer"]["scheme"] == "bearer"

    for path, method in (
        ("/production/verify", "post"),
        ("/production/audit", "get"),
        ("/production/health", "get"),
    ):
        operation = spec["paths"][path][method]
        assert {"HTTPBearer": []} in operation.get("security", []), (
            f"Expected HTTPBearer security requirement on {method.upper()} {path}"
        )


def test_production_verify_missing_authorization_header_returns_401(
    prod_test_client: TestClient, rsa_keys: Tuple[str, str]
) -> None:
    priv_pem, _ = rsa_keys
    body_token = _sign_rs256(priv_pem, jti="jti-body-only")
    resp = prod_test_client.post("/production/verify", json={"token": body_token})
    assert resp.status_code == 401
    assert resp.json()["error"]["message"] == "Missing bearer token."


@pytest.mark.parametrize(
    "auth_header",
    [
        "Bearer",
        "Bearer ",
        "Bearer   ",
        "Token some-token",
        "Basic dXNlcjpwYXNz",
        "raw-jwt-without-scheme",
    ],
)
def test_production_verify_malformed_bearer_header_returns_401(
    prod_test_client: TestClient, rsa_keys: Tuple[str, str], auth_header: str
) -> None:
    priv_pem, _ = rsa_keys
    body_token = _sign_rs256(priv_pem, jti="jti-malformed-header")
    resp = prod_test_client.post(
        "/production/verify",
        json={"token": body_token},
        headers={"Authorization": auth_header},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "auth_error"


def test_production_verify_rejects_invalid_signature(
    prod_test_client: TestClient,
    rsa_keys: Tuple[str, str],
    other_rsa_keys: Tuple[str, str],
) -> None:
    priv_pem, _ = rsa_keys
    wrong_priv_pem, _ = other_rsa_keys
    bad_sig_token = _sign_rs256(wrong_priv_pem, jti="jti-wrong-key")
    good_token = _sign_rs256(priv_pem, jti="jti-good-header")

    # Wrong signature in Authorization header
    resp_header = prod_test_client.post(
        "/production/verify",
        json={"token": good_token},
        headers={"Authorization": f"Bearer {bad_sig_token}"},
    )
    assert resp_header.status_code == 401

    # Wrong signature in body token
    resp_body = prod_test_client.post(
        "/production/verify",
        json={"token": bad_sig_token},
        headers={"Authorization": f"Bearer {good_token}"},
    )
    assert resp_body.status_code == 401


def test_production_verify_rejects_expired_jwt(
    prod_test_client: TestClient, rsa_keys: Tuple[str, str]
) -> None:
    priv_pem, _ = rsa_keys
    expired_token = _sign_rs256(priv_pem, jti="jti-expired", exp_offset=-60)
    resp = prod_test_client.post(
        "/production/verify",
        json={"token": expired_token},
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert resp.status_code == 401
    assert "expired" in resp.json()["error"]["message"].lower()


def test_production_verify_rejects_incorrect_issuer(
    prod_test_client: TestClient, rsa_keys: Tuple[str, str]
) -> None:
    priv_pem, _ = rsa_keys
    bad_issuer_token = _sign_rs256(
        priv_pem, iss="untrusted-issuer", jti="jti-bad-iss"
    )
    resp = prod_test_client.post(
        "/production/verify",
        json={"token": bad_issuer_token},
        headers={"Authorization": f"Bearer {bad_issuer_token}"},
    )
    assert resp.status_code == 401
    assert "issuer" in resp.json()["error"]["message"].lower()


def test_production_verify_rejects_test_fixture_issuer_in_production(
    monkeypatch, rsa_keys: Tuple[str, str]
) -> None:
    priv_pem, pub_pem = rsa_keys
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)
    verifier = RS256JWTVerifier()
    app = FastAPI()
    app.state.verifier = verifier
    app.add_middleware(
        SecurityMiddleware, verifier=verifier, replay_table=ReplayMitigationTable()
    )
    app.include_router(production_router)
    client = TestClient(app)

    test_fixture_token = _sign_rs256(
        priv_pem, iss="masterdb-test-fixture", jti="jti-fixture-prod"
    )
    resp = client.post(
        "/production/verify",
        json={"token": test_fixture_token},
        headers={"Authorization": f"Bearer {test_fixture_token}"},
    )
    assert resp.status_code == 401
    assert "prohibited" in resp.json()["error"]["message"].lower()


def test_production_verify_rejects_incorrect_audience(
    prod_test_client: TestClient, rsa_keys: Tuple[str, str]
) -> None:
    priv_pem, _ = rsa_keys
    bad_aud_token = _sign_rs256(
        priv_pem, aud="wrong-audience", jti="jti-bad-aud"
    )
    resp = prod_test_client.post(
        "/production/verify",
        json={"token": bad_aud_token},
        headers={"Authorization": f"Bearer {bad_aud_token}"},
    )
    assert resp.status_code == 401
    assert "audience" in resp.json()["error"]["message"].lower()


@pytest.mark.parametrize("alg", ["HS256", "HS384", "none"])
def test_production_verify_rejects_non_rs256_algorithm(
    prod_test_client: TestClient, rsa_keys: Tuple[str, str], alg: str
) -> None:
    _, pub_pem = rsa_keys
    now = int(time.time())
    payload = {
        "sub": "attacker",
        "iss": "tantra-sarathi",
        "aud": "masterdb",
        "jti": f"jti-alg-{alg}",
        "exp": now + 300,
    }
    if alg == "none":
        forged = jwt.encode(payload, key=None, algorithm="none")
    elif alg == "HS256":
        # Construct a raw HS256 key-confusion token signed with the RSA public key bytes
        def _b64u(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

        header_b64 = _b64u(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
        payload_b64 = _b64u(json.dumps(payload).encode("utf-8"))
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        sig = hmac.new(pub_pem.encode("utf-8"), signing_input, hashlib.sha256).digest()
        forged = f"{header_b64}.{payload_b64}.{_b64u(sig)}"
    else:
        forged = jwt.encode(
            payload,
            "test-only-hs384-secret-value-48chars-long-enough!",
            algorithm=alg,
        )
    resp = prod_test_client.post(
        "/production/verify",
        json={"token": forged},
        headers={"Authorization": f"Bearer {forged}"},
    )
    assert resp.status_code == 401


def test_production_verify_accepts_valid_rs256_jwt_with_iss_and_aud(
    prod_test_client: TestClient, rsa_keys: Tuple[str, str]
) -> None:
    priv_pem, _ = rsa_keys
    header_token = _sign_rs256(
        priv_pem,
        sub="tantra-sarathi-reader",
        iss="tantra-sarathi",
        aud="masterdb",
        jti="jti-valid-header",
        roles=["operator"],
    )
    body_token = _sign_rs256(
        priv_pem,
        sub="tantra-sarathi-reader",
        iss="tantra-sarathi",
        aud="masterdb",
        jti="jti-valid-body",
        roles=["operator"],
    )
    resp = prod_test_client.post(
        "/production/verify",
        json={"token": body_token},
        headers={"Authorization": f"Bearer {header_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["valid"] is True
    assert data["actor"] == "tantra-sarathi-reader"
    assert data["roles"] == ["operator"]
    assert data["jti"] == "jti-valid-body"


def test_unauthorized_requests_cannot_access_protected_production_endpoints(
    prod_test_client: TestClient,
) -> None:
    for method, path in (
        ("GET", "/production/health"),
        ("GET", "/production/audit"),
    ):
        resp = prod_test_client.request(method, path)
        assert resp.status_code == 401


def test_dev_env_admin_and_non_admin_token_provisioning(monkeypatch) -> None:
    env_path = Path(__file__).resolve().parent.parent / ".env.dev"
    if not env_path.exists():
        pytest.skip(".env.dev not present")
    dev_cfg = dotenv_values(env_path)
    for k, v in dev_cfg.items():
        if v is not None:
            monkeypatch.setenv(k, v)

    main.auth_service = main.AuthService()
    client = TestClient(main.app)

    # 1. Admin actor with ADMIN_PASSWORD gets bhiv-admin/admin roles
    admin_resp = client.post(
        "/auth/token",
        json={"actor": "dev-admin", "password": dev_cfg["ADMIN_PASSWORD"]},
    )
    assert admin_resp.status_code == 200
    admin_data = admin_resp.json()
    assert "bhiv-admin" in admin_data["roles"]
    assert "admin" in admin_data["roles"]

    # Admin token can access admin/scoped endpoints
    assert (
        client.get(
            "/admin/configuration",
            headers={"Authorization": f"Bearer {admin_data['access_token']}"},
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/capabilities",
            headers={"Authorization": f"Bearer {admin_data['access_token']}"},
        ).status_code
        == 200
    )

    # 2. Standard password for dev-admin cannot escalate to admin roles
    non_esc_resp = client.post(
        "/auth/token",
        json={"actor": "dev-admin", "password": dev_cfg["AUTH_PASSWORD"]},
    )
    assert non_esc_resp.status_code == 200
    assert "bhiv-admin" not in non_esc_resp.json()["roles"]
    assert "admin" not in non_esc_resp.json()["roles"]

    # 3. Non-admin actor ignores spoofed caller roles and is denied admin/scoped endpoints
    user_resp = client.post(
        "/auth/token",
        json={
            "actor": "kavy.changela",
            "password": dev_cfg["AUTH_PASSWORD"],
            "roles": ["bhiv-admin", "admin"],
        },
    )
    assert user_resp.status_code == 200
    user_data = user_resp.json()
    assert user_data["roles"] == ["viewer", "dashboard-viewer"]

    assert (
        client.get(
            "/admin/configuration",
            headers={"Authorization": f"Bearer {user_data['access_token']}"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/packages/register",
            json={
                "dataset_id": "ds-dev-nonadmin-1",
                "dataset_version": "1.0.0",
                "schema_version": "1.0",
                "board": "test",
                "medium": "text",
                "language": "en",
                "owner": "kavy.changela",
            },
            headers={"Authorization": f"Bearer {user_data['access_token']}"},
        ).status_code
        == 403
    )

    # 4. Unlisted actor rejected with 401
    unlisted_resp = client.post(
        "/auth/token",
        json={"actor": "unlisted-actor", "password": dev_cfg["ADMIN_PASSWORD"]},
    )
    assert unlisted_resp.status_code == 401
