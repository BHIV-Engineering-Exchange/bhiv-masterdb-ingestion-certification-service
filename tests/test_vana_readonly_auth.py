"""
Tests for Scoped Read-Only Bearer Token Access for VANA in MASTERDB.

Covers:
1. No Bearer token -> 401
2. Invalid token -> 401
3. Expired token -> 401
4. Valid VANA read-only token -> 200
5. Valid token without required scope -> 403
6. VANA token POST request to /capabilities -> 403
7. VANA token PUT request to /capabilities -> 403 or 405
8. VANA token DELETE request to /capabilities -> 403 or 405
9. VANA token accessing admin endpoint (/admin/configuration) -> 403
10. Revoked token -> 401
11. RBAC regression: ADMIN, FOREST_OFFICER, and FIELD_AGENT permissions.
"""
from datetime import datetime, timedelta, timezone
import uuid
import jwt
import pytest
from fastapi.testclient import TestClient

import main
from auth.models import AuthIdentity
from tests.identity_fixtures import (
    TEST_RSA_PRIVATE_KEY_PEM,
    TEST_RSA_PUBLIC_KEY_PEM,
    TEST_TOKEN_ISSUER,
    TEST_TOKEN_AUDIENCE,
    issue_fixed_test_token,
    issue_vana_test_token,
    get_test_token,
    get_test_auth_headers,
)


@pytest.fixture
def client():
    main.app.dependency_overrides.clear()
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


# =============================================================================
# 1. Core VANA Scoped Read-Only Token Tests (Table Acceptance Matrix)
# =============================================================================

def test_1_no_bearer_token_returns_401(client):
    """GET /capabilities without Bearer token must return HTTP 401 Unauthorized."""
    res = client.get("/capabilities")
    assert res.status_code == 401
    assert "DENY:MISSING_IDENTITY" in res.text or "not authenticated" in res.text.lower()


def test_2_invalid_token_returns_401(client):
    """GET /capabilities with malformed or tampered token must return HTTP 401 Unauthorized."""
    headers = {"Authorization": "Bearer invalid.bogus.jwt-token-value"}
    res = client.get("/capabilities", headers=headers)
    assert res.status_code == 401
    assert "DENY:INVALID_CREDENTIALS" in res.text or "invalid" in res.text.lower()


def test_3_expired_token_returns_401(client):
    """GET /capabilities with an expired token must return HTTP 401 Unauthorized."""
    # Issue a token that expired 10 minutes ago
    expired_token = issue_fixed_test_token(
        actor="vana-service",
        roles=["vana-service"],
        scopes=["masterdb:capabilities:read"],
        expiry_minutes=-10,
    )
    headers = {"Authorization": f"Bearer {expired_token}"}
    res = client.get("/capabilities", headers=headers)
    assert res.status_code == 401
    assert "expired" in res.text.lower()


def test_4_valid_vana_readonly_token_returns_200(client):
    """GET /capabilities with a valid VANA token possessing 'masterdb:capabilities:read' returns 200 OK."""
    token = issue_vana_test_token(
        actor="vana-service",
        scopes=["masterdb:capabilities:read"],
        roles=["vana-service"],
        expiry_minutes=60,
    )
    headers = {"Authorization": f"Bearer {token}"}
    res = client.get("/capabilities", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert isinstance(data, list)
    assert len(data) >= 1
    # Verify capability catalog is returned and no secrets are exposed
    for cap in data:
        assert "capability_id" in cap
        assert "password" not in cap
        assert "secret" not in cap


def test_5_valid_token_without_required_scope_returns_403(client):
    """GET /capabilities with a valid token lacking 'masterdb:capabilities:read' returns HTTP 403 Forbidden."""
    unscoped_token = issue_fixed_test_token(
        actor="unscoped-consumer",
        roles=["viewer"],
        scopes=["unrelated:other:scope"],
        expiry_minutes=60,
    )
    headers = {"Authorization": f"Bearer {unscoped_token}"}
    res = client.get("/capabilities", headers=headers)
    assert res.status_code == 403
    assert "DENY:INSUFFICIENT_SCOPE" in res.text or "scope" in res.text.lower()


def test_6_vana_token_post_request_rejected(client):
    """VANA read-only token attempting POST /capabilities is rejected (403 Forbidden)."""
    token = issue_vana_test_token(
        actor="vana-service",
        scopes=["masterdb:capabilities:read"],
        roles=["vana-service"],
    )
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "capability_id": "cap-malicious-attempt",
        "capability_name": "Unauthorized Mutation",
        "description": "Attempting to create entry",
        "dataset_id": "ds-test-001",
        "domain": "geospatial",
    }
    res = client.post("/capabilities", json=payload, headers=headers)
    assert res.status_code in (403, 405)


def test_7_vana_token_put_request_rejected(client):
    """VANA read-only token attempting PUT /capabilities is rejected (403 Forbidden or 405 Method Not Allowed)."""
    token = issue_vana_test_token(
        actor="vana-service",
        scopes=["masterdb:capabilities:read"],
        roles=["vana-service"],
    )
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"status": "ACTIVE"}
    res = client.put("/capabilities", json=payload, headers=headers)
    assert res.status_code in (403, 405)


def test_8_vana_token_delete_request_rejected(client):
    """VANA read-only token attempting DELETE /capabilities is rejected (403 Forbidden or 405 Method Not Allowed)."""
    token = issue_vana_test_token(
        actor="vana-service",
        scopes=["masterdb:capabilities:read"],
        roles=["vana-service"],
    )
    headers = {"Authorization": f"Bearer {token}"}
    res = client.delete("/capabilities", headers=headers)
    assert res.status_code in (403, 405)


def test_9_vana_token_accessing_admin_endpoint_returns_403(client):
    """VANA read-only token attempting to access administrative endpoint (/admin/configuration) returns 403."""
    token = issue_vana_test_token(
        actor="vana-service",
        scopes=["masterdb:capabilities:read"],
        roles=["vana-service"],
    )
    headers = {"Authorization": f"Bearer {token}"}
    res = client.get("/admin/configuration", headers=headers)
    assert res.status_code == 403
    assert "DENY:INSUFFICIENT_ROLE" in res.text or "forbidden" in res.text.lower()


def test_10_revoked_token_returns_401(client):
    """Revoked token cannot access GET /capabilities and returns HTTP 401 Unauthorized."""
    token_jti = f"jti-revocation-test-{uuid.uuid4().hex}"
    token = issue_vana_test_token(
        actor="vana-service",
        scopes=["masterdb:capabilities:read"],
        roles=["vana-service"],
        jti=token_jti,
    )
    headers = {"Authorization": f"Bearer {token}"}

    # First request: token is valid and unrevoked
    res_before = client.get("/capabilities", headers=headers)
    assert res_before.status_code == 200

    # Administrative revocation action
    main.auth_service.revoke_token(token_jti, reason="Revocation security test")

    # Second request: token is now authoritatively revoked and returns 401
    res_after = client.get("/capabilities", headers=headers)
    assert res_after.status_code == 401
    assert "revoked" in res_after.text.lower() or "DENY:INVALID_CREDENTIALS" in res_after.text


def test_10b_revoked_token_by_token_string_returns_401(client):
    """Revoking by raw token string (hash registration) also causes subsequent requests to return 401."""
    token = issue_vana_test_token(
        actor="vana-service-2",
        scopes=["masterdb:capabilities:read"],
        roles=["vana-service"],
    )
    headers = {"Authorization": f"Bearer {token}"}

    res_before = client.get("/capabilities", headers=headers)
    assert res_before.status_code == 200

    # Revoke via raw token string
    main.auth_service.revoke_token(token, reason="Raw token revocation test")

    res_after = client.get("/capabilities", headers=headers)
    assert res_after.status_code == 401
    assert "revoked" in res_after.text.lower() or "DENY:INVALID_CREDENTIALS" in res_after.text


# =============================================================================
# 2. RBAC Regression Tests: ADMIN, FOREST_OFFICER, FIELD_AGENT
# =============================================================================

def test_11_admin_permissions_continue_working(client):
    """ADMIN role has full read-write and administrative access."""
    admin_token = issue_fixed_test_token(
        actor="super-admin",
        roles=["bhiv-admin", "admin", "ADMIN"],
        expiry_minutes=60,
    )
    headers = {"Authorization": f"Bearer {admin_token}"}

    # 1. ADMIN can access GET /capabilities
    res_caps = client.get("/capabilities", headers=headers)
    assert res_caps.status_code == 200

    # 2. ADMIN can access /admin/configuration
    res_admin = client.get("/admin/configuration", headers=headers)
    assert res_admin.status_code == 200


def test_12_forest_officer_permissions_continue_working(client):
    """FOREST_OFFICER can read capability catalog via role mapping, but is blocked from admin endpoints."""
    officer_token = issue_fixed_test_token(
        actor="officer-sharma",
        roles=["FOREST_OFFICER"],
        expiry_minutes=60,
    )
    headers = {"Authorization": f"Bearer {officer_token}"}

    # 1. FOREST_OFFICER can discover capabilities
    res_caps = client.get("/capabilities", headers=headers)
    assert res_caps.status_code == 200

    # 2. FOREST_OFFICER cannot access admin configuration
    res_admin = client.get("/admin/configuration", headers=headers)
    assert res_admin.status_code == 403

    # 3. FOREST_OFFICER cannot register capabilities (requires bhiv-admin)
    payload = {
        "capability_id": "cap-forest-attempt",
        "capability_name": "Forest Mutation",
        "description": "Attempting to create entry",
        "dataset_id": "ds-forest-001",
        "domain": "geospatial",
    }
    res_post = client.post("/capabilities", json=payload, headers=headers)
    assert res_post.status_code == 403


def test_13_field_agent_permissions_restricted(client):
    """FIELD_AGENT has restricted operational role and cannot discover capability catalog without explicit scope."""
    agent_token = issue_fixed_test_token(
        actor="field-agent-12",
        roles=["FIELD_AGENT"],
        expiry_minutes=60,
    )
    headers = {"Authorization": f"Bearer {agent_token}"}

    # 1. FIELD_AGENT lacks masterdb:capabilities:read -> 403
    res_caps = client.get("/capabilities", headers=headers)
    assert res_caps.status_code == 403
    assert "DENY:INSUFFICIENT_SCOPE" in res_caps.text

    # 2. FIELD_AGENT cannot access admin configuration -> 403
    res_admin = client.get("/admin/configuration", headers=headers)
    assert res_admin.status_code == 403


# =============================================================================
# 3. Specific Capability Read Endpoints with Scoped VANA Token
# =============================================================================

def test_14_vana_token_can_access_capability_sub_resources(client):
    """VANA read-only token can access specific capability contract and versions."""
    token = issue_vana_test_token(
        actor="vana-service",
        scopes=["masterdb:capabilities:read"],
    )
    headers = {"Authorization": f"Bearer {token}"}

    # Read specific capability
    res_get = client.get("/capabilities/cap-mangrove-monitoring", headers=headers)
    assert res_get.status_code == 200
    assert res_get.json()["capability_id"] == "cap-mangrove-monitoring"

    # Read contract
    res_contract = client.get("/capabilities/cap-mangrove-monitoring/contract", headers=headers)
    assert res_contract.status_code == 200
    assert res_contract.json()["capability_id"] == "cap-mangrove-monitoring"

    # Read versions
    res_versions = client.get("/capabilities/cap-mangrove-monitoring/versions", headers=headers)
    assert res_versions.status_code == 200
    assert isinstance(res_versions.json(), list)
