"""
Unit Tests - Security Middleware & Role-Based Access Control
============================================================
Task ID: T-GOV-F01
Candidate: Ansh Gupta (Product Governance: BHIV)
"""

import pytest
from fastapi import HTTPException
from governance.security.middleware import (
    UserRole,
    SecurityError,
    TokenReplayError,
    RoleUnauthorizedError,
    register_used_token,
    is_token_spent,
    reset_spent_tokens,
    require_role,
)


def test_token_replay_prevention():
    reset_spent_tokens()
    token = "auth_tok_session_98234729384729384"
    assert is_token_spent(token) is False

    # First registration must succeed
    result = register_used_token(token, metadata={"purpose": "governance_audit"})
    assert result is True
    assert is_token_spent(token) is True

    # Immediate replay must raise TokenReplayError
    with pytest.raises(TokenReplayError) as exc_info:
        register_used_token(token)
    assert exc_info.value.status_code == 409
    assert "Token replay detected" in str(exc_info.value)


def test_invalid_short_token_rejected():
    with pytest.raises(SecurityError) as exc_info:
        register_used_token("short")
    assert exc_info.value.status_code == 400


def test_reset_spent_tokens():
    token = "temp_tok_74938274982374982"
    register_used_token(token)
    assert is_token_spent(token) is True
    
    reset_spent_tokens()
    assert is_token_spent(token) is False


@pytest.mark.asyncio
async def test_require_role_authorized():
    from auth.models import AuthIdentity

    checker = require_role([UserRole.GOVERNOR, UserRole.AUDITOR])
    role = await checker(identity=AuthIdentity(actor="gov-user", roles=["GOVERNOR"]))
    assert role == "governor"

    role2 = await checker(identity=AuthIdentity(actor="aud-user", roles=["auditor"]))
    assert role2 == "auditor"


@pytest.mark.asyncio
async def test_require_role_masterdb_admin_no_bypass():
    from auth.models import AuthIdentity

    checker = require_role([UserRole.MASTERDB_ADMIN, UserRole.ANSH_GOV_LEAD])
    # Verified admin role is allowed
    assert await checker(identity=AuthIdentity(actor="admin-user", roles=["bhiv-admin"])) == "masterdb_admin"
    assert await checker(identity=AuthIdentity(actor="lead-user", roles=["ansh_gov_lead"])) == "ansh_gov_lead"

    # Consumer must NOT bypass even when MASTERDB_ADMIN is in allowed_roles
    with pytest.raises(HTTPException) as exc_info:
        await checker(identity=AuthIdentity(actor="anon", roles=["consumer"]))
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_require_role_unauthorized():
    from auth.models import AuthIdentity

    checker = require_role([UserRole.GOVERNOR])
    with pytest.raises(HTTPException) as exc_info:
        await checker(identity=AuthIdentity(actor="std-user", roles=["consumer"]))
    assert exc_info.value.status_code == 403
    assert "Forbidden" in exc_info.value.detail
