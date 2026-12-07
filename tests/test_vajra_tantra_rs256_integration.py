"""
Isolated RS256 integration tests for VAJRA–MasterDB and TANTRA capability flow.

Uses freshly generated test-only 2048-bit RSA key pairs (never production keys)
and isolated SQLite storage to verify Ganesh's TANTRA JWT & Dataset Authorization
contract:
  - Algorithm: RS256
  - Issuer: tantra-sarathi
  - Audience: masterdb
  - Roles: ["ecosystem-reader"]
  - Valid sub, exp, iat, and jti claims
"""
from datetime import datetime, timedelta, timezone
import hashlib
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt
import pytest

import main
from services.vajra.models import AuditProvenanceRequest, PermissionOptOutRequest, PermissionState
from services.vajra.security import pseudonymize_subject
from services.vajra.service import VajraRepositoryService


def _generate_rsa_keypair() -> tuple[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv_pem, pub_pem


def _sign_rs256_jwt(
    private_key_pem: str,
    *,
    sub: str = "tantra-sarathi-reader",
    iss: str = "tantra-sarathi",
    aud: str = "masterdb",
    roles: object = None,
    include_roles: bool = True,
    exp_offset_seconds: int = 3600,
    iat_offset_seconds: int = 0,
    jti: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, object] = {
        "sub": sub,
        "iss": iss,
        "aud": aud,
        "exp": int((now + timedelta(seconds=exp_offset_seconds)).timestamp()),
        "iat": int((now + timedelta(seconds=iat_offset_seconds)).timestamp()),
        "jti": jti or f"jti-{uuid.uuid4().hex}",
    }
    if include_roles:
        payload["roles"] = ["ecosystem-reader"] if roles is None else roles
    return jwt.encode(payload, private_key_pem, algorithm="RS256")


@pytest.fixture
def rs256_env(monkeypatch, tmp_path):
    """Configure an isolated test-only RS256 key pair, TANTRA contract env, and VAJRA DB."""
    priv_pem, pub_pem = _generate_rsa_keypair()
    other_priv_pem, _ = _generate_rsa_keypair()

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("AUTH_ISSUER", "tantra-sarathi")
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "masterdb")
    monkeypatch.setenv("AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER", "TANTRA")
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-unused-prod-startup-guard-32ch!")

    prev_pubkey = getattr(main.auth_service, "_public_key_pem", None)
    main.auth_service._public_key_pem = None

    db_path = tmp_path / "vajra_rs256_integration.db"
    vajra_svc = VajraRepositoryService(database_url=f"sqlite:///{db_path}")
    prev_vajra = getattr(main.app.state, "vajra_service", None)
    main.app.state.vajra_service = vajra_svc

    yield {
        "client": TestClient(main.app),
        "priv_pem": priv_pem,
        "pub_pem": pub_pem,
        "other_priv_pem": other_priv_pem,
        "vajra_svc": vajra_svc,
    }

    main.app.state.vajra_service = prev_vajra
    main.auth_service._public_key_pem = prev_pubkey


# ---------------------------------------------------------------------------
# 1. Positive RS256 Integration Tests: VAJRA Intelligence Endpoints
# ---------------------------------------------------------------------------

def test_rs256_vajra_intelligence_events_and_permission_status(rs256_env):
    client = rs256_env["client"]
    vajra_svc = rs256_env["vajra_svc"]
    subject = pseudonymize_subject("rs256-vajra-subject-01")
    digest = hashlib.sha256(b"rs256-vajra-event-01").hexdigest()

    vajra_svc.upsert_permission(
        PermissionOptOutRequest(
            subject=subject,
            requester="tantra-sarathi-reader",
            scope="events:read",
            state=PermissionState.GRANT,
            trace_id="tr-rs256-perm-1",
            evidence_ref=f"sha256:{digest}",
        )
    )
    vajra_svc.record_audit_provenance(
        AuditProvenanceRequest(
            trace_id="tr-rs256-audit-1",
            request_id="req-rs256-audit-1",
            capability_id="cap-vajra",
            dataset_id="vajra.transactions",
            action="tx_committed",
            actor="tantra-sarathi-reader",
            content_digest=digest,
            record_count=1,
            status="completed",
        )
    )

    token = _sign_rs256_jwt(rs256_env["priv_pem"])
    headers = {"Authorization": f"Bearer {token}"}

    events_resp = client.get(
        "/vajra/intelligence/events",
        headers=headers,
        params={"subject": subject, "scope": "events:read"},
    )
    assert events_resp.status_code == 200, events_resp.text
    events_body = events_resp.json()
    assert len(events_body["events"]) >= 1
    assert events_body["events"][0]["trace_id"] == "tr-rs256-audit-1"

    status_resp = client.get(
        "/vajra/intelligence/permissions/status",
        headers=headers,
        params={"subject": subject, "scope": "events:read"},
    )
    assert status_resp.status_code == 200, status_resp.text
    status_body = status_resp.json()
    assert status_body["allowed"] is True
    assert status_body["state"] == "GRANT"


# ---------------------------------------------------------------------------
# 2. Positive RS256 Integration Test: Complete 4-Step TANTRA Capability Flow
# ---------------------------------------------------------------------------

def test_rs256_complete_tantra_capability_authorization_flow(rs256_env):
    client = rs256_env["client"]
    token = _sign_rs256_jwt(rs256_env["priv_pem"])
    headers = {"Authorization": f"Bearer {token}"}

    # Step 1: GET /tantra/capabilities
    caps_resp = client.get("/tantra/capabilities", headers=headers)
    assert caps_resp.status_code == 200, caps_resp.text
    cap_ids = [c["capability_id"] for c in caps_resp.json()]
    assert "cap-mangrove-monitoring" in cap_ids

    # Step 2: GET /tantra/capabilities/{capability_id}/contract
    contract_resp = client.get(
        "/tantra/capabilities/cap-mangrove-monitoring/contract",
        headers=headers,
    )
    assert contract_resp.status_code == 200, contract_resp.text
    contract_body = contract_resp.json()
    assert contract_body["capability_id"] == "cap-mangrove-monitoring"
    assert "ecosystem-reader" in contract_body["authorization_requirements"]["required_roles"]

    # Step 3: POST /tantra/access/request
    access_resp = client.post(
        "/tantra/access/request",
        headers=headers,
        json={
            "application_id": "TANTRA",
            "capability_id": "cap-mangrove-monitoring",
            "purpose": "environmental_monitoring",
        },
    )
    assert access_resp.status_code == 200, access_resp.text
    grant = access_resp.json()
    assert grant["authorized"] is True
    assert grant["application_id"] == "TANTRA"
    assert grant["access_token"].startswith("grant-")

    # Step 4: POST /tantra/capabilities/{capability_id}/retrieve
    retrieve_resp = client.post(
        "/tantra/capabilities/cap-mangrove-monitoring/retrieve",
        headers=headers,
        json={
            "application_id": "TANTRA",
            "access_token": grant["access_token"],
            "request_id": grant["request_id"],
            "query_params": {"region": "sundarbans"},
        },
    )
    assert retrieve_resp.status_code == 200, retrieve_resp.text
    retrieve_body = retrieve_resp.json()
    assert retrieve_body["capability"]["capability_id"] == "cap-mangrove-monitoring"
    assert retrieve_body["data"] is not None


# ---------------------------------------------------------------------------
# 3. Negative Tests
# ---------------------------------------------------------------------------

def test_rs256_rejects_wrong_issuer(rs256_env):
    client = rs256_env["client"]
    token = _sign_rs256_jwt(rs256_env["priv_pem"], iss="untrusted-issuer")
    resp = client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_rs256_rejects_wrong_audience(rs256_env):
    client = rs256_env["client"]
    token = _sign_rs256_jwt(rs256_env["priv_pem"], aud="wrong-audience")
    resp = client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_rs256_rejects_expired_jwt(rs256_env):
    client = rs256_env["client"]
    token = _sign_rs256_jwt(rs256_env["priv_pem"], exp_offset_seconds=-600, iat_offset_seconds=-1200)
    resp = client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_rs256_rejects_invalid_rsa_signature(rs256_env):
    client = rs256_env["client"]
    # Signed with a different RSA private key
    wrong_key_token = _sign_rs256_jwt(rs256_env["other_priv_pem"])
    resp1 = client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {wrong_key_token}"})
    assert resp1.status_code == 401

    # Tampered signature bytes
    valid_token = _sign_rs256_jwt(rs256_env["priv_pem"])
    tampered_token = valid_token[:-10] + ("abcdefghij" if valid_token[-10:] != "abcdefghij" else "0123456789")
    resp2 = client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {tampered_token}"})
    assert resp2.status_code == 401


def test_rs256_rejects_missing_empty_or_unauthorized_roles(rs256_env):
    client = rs256_env["client"]

    missing_roles_token = _sign_rs256_jwt(rs256_env["priv_pem"], include_roles=False)
    assert client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {missing_roles_token}"}).status_code == 401

    empty_roles_token = _sign_rs256_jwt(rs256_env["priv_pem"], roles=[])
    assert client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {empty_roles_token}"}).status_code == 401

    unpermitted_role_token = _sign_rs256_jwt(rs256_env["priv_pem"], roles=["unprivileged-role"])
    access_resp = client.post(
        "/tantra/access/request",
        headers={"Authorization": f"Bearer {unpermitted_role_token}"},
        json={
            "application_id": "TANTRA",
            "capability_id": "cap-mangrove-monitoring",
            "purpose": "environmental_monitoring",
        },
    )
    assert access_resp.status_code == 403


def test_rs256_rejects_failed_application_entitlement(rs256_env):
    client = rs256_env["client"]
    token = _sign_rs256_jwt(rs256_env["priv_pem"])
    resp = client.post(
        "/tantra/access/request",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "application_id": "UNENTITLED_APP",
            "capability_id": "cap-mangrove-monitoring",
            "purpose": "environmental_monitoring",
        },
    )
    assert resp.status_code == 403


def test_rejects_unsupported_signing_algorithms(rs256_env):
    client = rs256_env["client"]
    now = datetime.now(timezone.utc)
    base_payload = {
        "sub": "tantra-sarathi-reader",
        "iss": "tantra-sarathi",
        "aud": "masterdb",
        "roles": ["ecosystem-reader"],
        "exp": int((now + timedelta(hours=1)).timestamp()),
        "iat": int(now.timestamp()),
        "jti": f"jti-{uuid.uuid4().hex}",
    }

    # HS256 must be rejected in production mode
    hs256_token = jwt.encode(base_payload, "test-only-hs256-secret-value-32chars!", algorithm="HS256")
    assert client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {hs256_token}"}).status_code == 401

    # Unsupported algorithm HS384 must be rejected
    hs384_token = jwt.encode(base_payload, "test-only-hs384-secret-value-48chars-long-enough!", algorithm="HS384")
    assert client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {hs384_token}"}).status_code == 401
