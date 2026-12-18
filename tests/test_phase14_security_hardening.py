"""Phase 14 security hardening regression tests (RS256, /production/*, write replay, VAJRA policies)."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import time
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
import jwt
import pytest

import main
from auth.sarathi_registry import POLICY_OPERATION_MAP, SarathiCallerPolicy, SarathiCallerRegistry
from auth.sarathi_replay import SarathiReplayStore
from auth.service import AuthService, AuthTokenError
from security.middleware import JWTVerificationError, RS256JWTVerifier
from services.vajra.models import AuditProvenanceRequest, PermissionOptOutRequest, PermissionState
from services.vajra.security import pseudonymize_subject
from services.vajra.service import VajraRepositoryService


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _new_ed25519():
    priv = Ed25519PrivateKey.generate()
    pub_x = _b64u(priv.public_key().public_bytes_raw())
    thumb = hashlib.sha256(
        json.dumps({"crv": "Ed25519", "kty": "OKP", "x": pub_x}, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()
    return priv, pub_x, thumb


def _new_rsa():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode("utf-8")
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("utf-8")
    return priv_pem, pub_pem


def _mint_eddsa(priv, kid, *, evaluator_id="bhiv.phase14.test.v1", policy="masterdb.read@v1", sub=None, jti=None):
    now = int(time.time())
    return jwt.encode(
        {
            "iss": "https://sarathi.bhiv.internal/authority",
            "aud": "masterdb",
            "sub": sub or f"dec-{uuid.uuid4().hex}",
            "iat": now,
            "nbf": now,
            "exp": now + 60,
            "jti": jti or f"jti-{uuid.uuid4().hex}",
            "sarathi:verdict": "ALLOW",
            "sarathi:evaluator_id": evaluator_id,
            "sarathi:policy_reference": policy,
            "sarathi:trace_id": str(uuid.uuid4()),
            "sarathi:execution_id": str(uuid.uuid4()),
        },
        priv,
        algorithm="EdDSA",
        headers={"kid": kid, "typ": "JWT"},
    )


def test_all_eight_outstanding_policies_remain_unconfirmed():
    expected_unconfirmed = {
        "masterdb.vajra.read@v1",
        "masterdb.vajra.write@v1",
        "masterdb.vajra.audit.read@v1",
        "masterdb.vajra.audit.write@v1",
        "masterdb.vajra.permissions.read@v1",
        "masterdb.vajra.permissions.write@v1",
        "masterdb.tantra.access.request@v1",
        "masterdb.tantra.retrieve@v1",
        "masterdb.capabilities.read@v1",
    }
    assert "masterdb.tantra.read@v1" not in POLICY_OPERATION_MAP
    for pol in expected_unconfirmed:
        assert POLICY_OPERATION_MAP[pol]["confirmed"] is False
    assert POLICY_OPERATION_MAP["masterdb.read@v1"]["confirmed"] is True


def test_rs256_production_hardening_and_eddsa_only_verifier(monkeypatch, tmp_path):
    priv_pem, pub_pem = _new_rsa()
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_ALGORITHM", "EdDSA")
    verifier_eddsa = RS256JWTVerifier(public_key_pem=None)

    now = datetime.now(timezone.utc)
    valid_rs256 = jwt.encode(
        {
            "sub": "tantra-sarathi-reader",
            "iss": "tantra-sarathi",
            "aud": "masterdb",
            "roles": ["ecosystem-reader"],
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "iat": int(now.timestamp()),
            "jti": f"jti-{uuid.uuid4().hex}",
        },
        priv_pem,
        algorithm="RS256",
    )
    with pytest.raises(JWTVerificationError, match="disabled"):
        verifier_eddsa.verify(valid_rs256)

    monkeypatch.setenv("JWT_ALGORITHM", "RS256")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-unused-prod-secret-32chars!")
    replay_store = SarathiReplayStore(database_url=f"sqlite:///{tmp_path / 'rs256_replay.db'}")
    svc = AuthService(public_key_pem=pub_pem, sarathi_replay_store=replay_store)

    # Rejects privileged roles in production RS256
    admin_rs256 = jwt.encode(
        {
            "sub": "evil-actor",
            "iss": "tantra-sarathi",
            "aud": "masterdb",
            "roles": ["admin"],
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "iat": int(now.timestamp()),
            "jti": f"jti-{uuid.uuid4().hex}",
        },
        priv_pem,
        algorithm="RS256",
    )
    with pytest.raises(AuthTokenError, match="privileged roles"):
        svc.decode_token(admin_rs256)

    # Rejects missing aud in production RS256
    no_aud_rs256 = jwt.encode(
        {
            "sub": "tantra-sarathi-reader",
            "iss": "tantra-sarathi",
            "roles": ["ecosystem-reader"],
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "iat": int(now.timestamp()),
            "jti": f"jti-{uuid.uuid4().hex}",
        },
        priv_pem,
        algorithm="RS256",
    )
    with pytest.raises(AuthTokenError):
        svc.decode_token(no_aud_rs256)

    # Enforces persistent replay on production RS256
    ident = svc.decode_token(valid_rs256)
    assert ident.actor == "tantra-sarathi-reader"
    with pytest.raises(AuthTokenError, match="REPLAY"):
        svc.decode_token(valid_rs256)


def test_registry_rejects_operator_roles_and_wildcard_scopes(monkeypatch):
    monkeypatch.setenv(
        "AUTH_SARATHI_CALLERS_JSON",
        json.dumps(
            {
                "bad.operator.caller": {
                    "enabled": True,
                    "roles": ["operator"],
                    "scopes": ["masterdb:capabilities:read"],
                    "allowed_policies": ["masterdb.read@v1"],
                    "allowed_operations": ["masterdb:read"],
                }
            }
        ),
    )
    with pytest.raises(ValueError, match="disallowed privileged role"):
        SarathiCallerRegistry.from_env()

    monkeypatch.setenv(
        "AUTH_SARATHI_CALLERS_JSON",
        json.dumps(
            {
                "bad.wildcard.caller": {
                    "enabled": True,
                    "roles": ["ecosystem-reader"],
                    "scopes": ["*"],
                    "allowed_policies": ["masterdb.read@v1"],
                    "allowed_operations": ["masterdb:read"],
                }
            }
        ),
    )
    with pytest.raises(ValueError, match="wildcard scope"):
        SarathiCallerRegistry.from_env()


def test_rollback_disables_eddsa_when_flag_false_and_rs256_only(monkeypatch, tmp_path):
    priv, pub_x, kid = _new_ed25519()
    _, rsa_pub = _new_rsa()
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("JWT_ALGORITHM", "RS256")
    monkeypatch.setenv("AUTH_SARATHI_ENABLED", "false")
    monkeypatch.setenv("AUTH_SARATHI_PINNED_KEYS", json.dumps({kid: pub_x}))
    svc = AuthService(
        public_key_pem=rsa_pub,
        sarathi_replay_store=SarathiReplayStore(database_url=f"sqlite:///{tmp_path / 'rb.db'}"),
    )
    tok = _mint_eddsa(priv, kid)
    with pytest.raises(AuthTokenError, match="EdDSA algorithm is disabled"):
        svc.decode_token(tok)


def test_production_routes_policy_enforcement_and_verify_non_consume(monkeypatch, tmp_path):
    priv, pub_x, kid = _new_ed25519()
    _, rsa_pub = _new_rsa()
    replay_store = SarathiReplayStore(database_url=f"sqlite:///{tmp_path / 'prod_routes.db'}")
    callers = {
        "bhiv.phase14.test.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.phase14.test.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            allowed_policies=["masterdb.read@v1"],
            allowed_operations=["masterdb:read"],
        )
    }
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("JWT_ALGORITHM", "RS256,EdDSA")
    monkeypatch.setenv("AUTH_SARATHI_ENABLED", "true")
    auth_svc = AuthService(
        public_key_pem=rsa_pub,
        sarathi_pinned_keys=json.dumps({kid: pub_x}),
        sarathi_registry=SarathiCallerRegistry(callers=callers),
        sarathi_replay_store=replay_store,
    )
    prev_auth = main.auth_service
    main.auth_service = auth_svc
    try:
        client = TestClient(main.app)
        # 1. masterdb.read@v1 is denied on GET /production/audit
        tok_audit = _mint_eddsa(priv, kid, policy="masterdb.read@v1")
        r_audit = client.get("/production/audit", headers={"Authorization": f"Bearer {tok_audit}"})
        assert r_audit.status_code == 403
        assert "DENY:POLICY_MISMATCH" in r_audit.text

        # 2. Service identity is denied on POST /production/verify
        tok_caller = _mint_eddsa(priv, kid, policy="masterdb.read@v1")
        tok_subject = _mint_eddsa(priv, kid, policy="masterdb.read@v1")
        r_verify_svc = client.post(
            "/production/verify",
            headers={"Authorization": f"Bearer {tok_caller}"},
            json={"token": tok_subject},
        )
        assert r_verify_svc.status_code == 403
        assert "DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE" in r_verify_svc.text

        # 3. /production/verify with RS256 caller verifies EdDSA body token without consuming jti
        rsa_priv, rsa_pub2 = _new_rsa()
        main.app.state.verifier = RS256JWTVerifier(public_key_pem=rsa_pub2)
        human_tok = jwt.encode(
            {
                "sub": "human-verifier",
                "iss": "tantra-sarathi",
                "aud": "masterdb",
                "roles": ["ecosystem-reader"],
                "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
                "iat": int(datetime.now(timezone.utc).timestamp()),
                "jti": f"jti-{uuid.uuid4().hex}",
            },
            rsa_priv,
            algorithm="RS256",
        )
        r_verify_ok = client.post(
            "/production/verify",
            headers={"Authorization": f"Bearer {human_tok}"},
            json={"token": tok_subject},
        )
        assert r_verify_ok.status_code == 200
        # tok_subject must STILL be usable on /production/health!
        r_health = client.get("/production/health", headers={"Authorization": f"Bearer {tok_subject}"})
        assert r_health.status_code == 200
    finally:
        main.auth_service = prev_auth


def test_write_replay_single_boundary_and_vajra_subject_isolation(monkeypatch, tmp_path, caplog):
    priv, pub_x, kid = _new_ed25519()
    _, rsa_pub = _new_rsa()
    replay_store = SarathiReplayStore(database_url=f"sqlite:///{tmp_path / 'write_replay.db'}")
    vajra_svc = VajraRepositoryService(database_url=f"sqlite:///{tmp_path / 'vajra_p14.db'}")
    callers = {
        "bhiv.phase14.writer.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.phase14.writer.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            allowed_policies=["masterdb.vajra.audit.write@v1", "masterdb.vajra.read@v1", "masterdb.read@v1"],
            allowed_operations=["vajra:audit:write", "vajra:read", "masterdb:read"],
        )
    }
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("JWT_ALGORITHM", "RS256,EdDSA")
    monkeypatch.setenv("AUTH_SARATHI_ENABLED", "true")
    auth_svc = AuthService(
        public_key_pem=rsa_pub,
        sarathi_pinned_keys=json.dumps({kid: pub_x}),
        sarathi_registry=SarathiCallerRegistry(callers=callers, allow_unconfirmed_policies=True),
        sarathi_replay_store=replay_store,
    )
    prev_auth = main.auth_service
    prev_vajra = getattr(main.app.state, "vajra_service", None)
    main.auth_service = auth_svc
    main.app.state.vajra_service = vajra_svc
    try:
        client = TestClient(main.app)
        same_sub = f"write-dec-{uuid.uuid4().hex}"
        tok1 = _mint_eddsa(
            priv, kid, evaluator_id="bhiv.phase14.writer.v1", policy="masterdb.vajra.audit.write@v1", sub=same_sub
        )
        tok2 = _mint_eddsa(
            priv, kid, evaluator_id="bhiv.phase14.writer.v1", policy="masterdb.vajra.audit.write@v1", sub=same_sub
        )

        digest = hashlib.sha256(b"p14-audit-1").hexdigest()
        audit_payload = {
            "trace_id": "tr-p14-1",
            "request_id": "req-p14-1",
            "capability_id": "cap-vajra",
            "dataset_id": "vajra.transactions",
            "action": "tx_committed",
            "actor": "spoofed-actor",
            "content_digest": digest,
            "record_count": 1,
            "status": "completed",
        }
        with caplog.at_level(logging.INFO, logger="masterdb"):
            r1 = client.post("/vajra/audit", headers={"Authorization": f"Bearer {tok1}"}, json=audit_payload)
        assert r1.status_code == 201, r1.text
        assert r1.json()["actor"] == "bhiv.phase14.writer.v1"

        # Second token with SAME decision_sub must be rejected with 401 DENY:REPLAY
        r2 = client.post("/vajra/audit", headers={"Authorization": f"Bearer {tok2}"}, json=audit_payload)
        assert r2.status_code == 401
        assert "DENY:REPLAY" in r2.text

        # Cross-user VAJRA intelligence event disclosure check
        subj_a = pseudonymize_subject("alice-p14")
        subj_b = pseudonymize_subject("bob-p14")
        vajra_svc.upsert_permission(
            PermissionOptOutRequest(
                subject=subj_a,
                requester="bhiv.phase14.writer.v1",
                scope="events:read",
                state=PermissionState.GRANT,
                trace_id="tr-perm-a",
                evidence_ref=f"sha256:{digest}",
            )
        )
        vajra_svc.record_audit_provenance(
            AuditProvenanceRequest(
                trace_id="tr-bob-secret",
                request_id="req-bob-secret",
                capability_id="cap-vajra",
                dataset_id="vajra.transactions",
                action="tx_committed",
                actor=subj_b,
                content_digest=digest,
                record_count=1,
                status="completed",
            )
        )
        tok_read = _mint_eddsa(priv, kid, evaluator_id="bhiv.phase14.writer.v1", policy="masterdb.vajra.read@v1")
        r_events = client.get(
            "/vajra/intelligence/events",
            headers={"Authorization": f"Bearer {tok_read}"},
            params={"subject": subj_a, "scope": "events:read"},
        )
        assert r_events.status_code == 200
        returned_traces = [ev["trace_id"] for ev in r_events.json()["events"]]
        assert "tr-bob-secret" not in returned_traces

        # Verify purge_expired_jtis preserves write_decisions
        replay_store.consume_token(
            jti="expired-jti-p14",
            decision_sub="sub-exp",
            evaluator_id="bhiv.phase14.writer.v1",
            expires_at=time.time() - 10,
            is_write=False,
        )
        purged = replay_store.purge_expired_jtis()
        assert purged >= 1
        assert replay_store.is_write_decision_consumed(same_sub) is True
    finally:
        main.auth_service = prev_auth
        main.app.state.vajra_service = prev_vajra
