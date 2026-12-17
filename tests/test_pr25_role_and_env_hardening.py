"""Regression tests for PR #25 role case-normalization and MASTERDB_ENV hardening."""
from datetime import datetime, timedelta, timezone
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
import jwt
import pytest

from api.vajra import _is_admin_or_operator
from auth.dependencies import require_admin_operator
from auth.models import AuthIdentity, find_privileged_roles, get_privileged_roles_lower
from auth.service import AuthService, AuthTokenError
from security.middleware import JWTVerificationError, RS256JWTVerifier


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


def _sign_rs256_token(priv_pem: str, roles: list[str], sub: str = "tantra-sarathi-reader") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": sub,
        "iss": "tantra-sarathi",
        "aud": "masterdb",
        "roles": roles,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "jti": f"jti-{uuid.uuid4().hex}",
    }
    return jwt.encode(payload, priv_pem, algorithm="RS256")


def test_privileged_roles_normalization_covers_forest_officer_and_mixed_case():
    priv_lower = get_privileged_roles_lower(include_rs256_extras=True)
    assert "forest_officer" in priv_lower
    assert "admin" in priv_lower
    assert "bhiv-admin" in priv_lower
    assert "operator" in priv_lower
    assert "masterdb_admin" in priv_lower
    assert "ecosystem-reader" not in priv_lower
    assert "field_agent" not in priv_lower

    for role in ["FOREST_OFFICER", "Forest_Officer", "forest_officer", "ADMIN", "Admin", "BHIV-ADMIN", "Operator"]:
        assert find_privileged_roles([role], include_rs256_extras=True), f"Expected privileged match for {role}"

    assert not find_privileged_roles(["ecosystem-reader", "viewer", "FIELD_AGENT"], include_rs256_extras=True)


@pytest.mark.parametrize(
    "role",
    [
        "FOREST_OFFICER",
        "Forest_Officer",
        "forest_officer",
        "ADMIN",
        "Admin",
        "BHIV-ADMIN",
        "Operator",
        "MasterDB_Admin",
    ],
)
def test_auth_service_blocks_privileged_rs256_roles_case_insensitively_in_production(monkeypatch, tmp_path, role):
    priv_pem, pub_pem = _generate_rsa_keypair()
    monkeypatch.setenv("MASTERDB_ENV", "production")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("JWT_ALGORITHM", "RS256")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("MASTERDB_DATABASE_URL", f"sqlite:///{tmp_path / 'replay.db'}")

    svc = AuthService()
    token = _sign_rs256_token(priv_pem, roles=[role])
    with pytest.raises(AuthTokenError, match="privileged roles in production"):
        svc.decode_token(token, consume_replay=False)


def test_auth_service_allows_non_privileged_rs256_role_in_production(monkeypatch, tmp_path):
    priv_pem, pub_pem = _generate_rsa_keypair()
    monkeypatch.setenv("MASTERDB_ENV", "production")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("JWT_ALGORITHM", "RS256")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("MASTERDB_DATABASE_URL", f"sqlite:///{tmp_path / 'replay.db'}")

    svc = AuthService()
    token = _sign_rs256_token(priv_pem, roles=["ecosystem-reader"])
    identity = svc.decode_token(token, consume_replay=True)
    assert identity.actor == "tantra-sarathi-reader"
    assert identity.auth_method == "RS256"


@pytest.mark.parametrize("role", ["FOREST_OFFICER", "Forest_Officer", "ADMIN", "Admin", "BHIV-ADMIN"])
def test_rs256_jwt_verifier_blocks_privileged_roles_case_insensitively_in_production(monkeypatch, role):
    priv_pem, pub_pem = _generate_rsa_keypair()
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_ALGORITHM", "RS256")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)

    verifier = RS256JWTVerifier()
    token = _sign_rs256_token(priv_pem, roles=[role])
    with pytest.raises(JWTVerificationError, match="privileged roles in production"):
        verifier.verify(token, consume_replay=False)


def test_vajra_is_admin_or_operator_respects_masterdb_env_production(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("MASTERDB_ENV", "production")
    monkeypatch.setenv("AUTH_ADMIN_ACTORS", "kavy,admin,bhiv-admin")

    # Actor in AUTH_ADMIN_ACTORS must NOT get implicit admin in MASTERDB_ENV=production
    actor_only = AuthIdentity(actor="kavy", roles=["viewer"], scopes=[], auth_method="RS256")
    assert _is_admin_or_operator(actor_only) is False

    # Case-normalized role check still works for genuine non-service privileged identities
    mixed_case_role = AuthIdentity(actor="user-1", roles=["Forest_Officer"], scopes=[], auth_method="EdDSA")
    assert _is_admin_or_operator(mixed_case_role) is True


def test_require_admin_operator_normalizes_roles_and_respects_masterdb_env_production(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("MASTERDB_ENV", "production")
    monkeypatch.setenv("AUTH_ADMIN_ACTORS", "kavy,admin")

    actor_only = AuthIdentity(actor="kavy", roles=["viewer"], scopes=[], auth_method="RS256")
    with pytest.raises(HTTPException) as exc_info:
        require_admin_operator(actor_only)
    assert exc_info.value.status_code == 403

    mixed_case_role = AuthIdentity(actor="user-1", roles=["forest_officer"], scopes=[], auth_method="EdDSA")
    assert require_admin_operator(mixed_case_role).actor == "user-1"


def test_sarathi_caller_registry_rejects_forest_officer_and_mixed_case(monkeypatch):
    import json
    from auth.sarathi_registry import SarathiCallerRegistry

    for bad_role in ["FOREST_OFFICER", "Forest_Officer", "ADMIN", "Admin"]:
        monkeypatch.setenv(
            "AUTH_SARATHI_CALLERS_JSON",
            json.dumps({
                "test.eval": {
                    "evaluator_id": "test.eval",
                    "enabled": True,
                    "roles": [bad_role],
                    "allowed_policies": ["masterdb.read@v1"],
                    "allowed_operations": ["masterdb:read"],
                }
            }),
        )
        with pytest.raises(ValueError, match="disallowed privileged role"):
            SarathiCallerRegistry.from_env()
