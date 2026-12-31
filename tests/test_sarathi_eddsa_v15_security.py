"""Comprehensive security, replay, caller-registry, and VAJRA separation tests for Sarathi v1.5 EdDSA."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import time
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
import jwt
import pytest

from auth.sarathi_registry import SarathiCallerPolicy, SarathiCallerRegistry
from auth.sarathi_replay import SarathiReplayStore
from auth.service import AuthService, AuthTokenError
from security.public_key import compute_rfc7638_ed25519_thumbprint, parse_pinned_ed25519_keys


SAMPLE_ISSUER = "https://sarathi.nonprod.invalid/authority"
SAMPLE_KID = "619dc8d117f5b6ceb94dd92594e17cb613e0f2a505bde77b53e0f5ca47c6f47c"
SAMPLE_X = "iwl2enov53bFAt2nanR7UoKgi-vvXeKf9nOuR80qmTU"
VERIFY_AT_UNIX = 1797243981


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _new_ed25519_keypair():
    priv = Ed25519PrivateKey.generate()
    pub_x = _b64u(priv.public_key().public_bytes_raw())
    kid = compute_rfc7638_ed25519_thumbprint(pub_x)
    return priv, pub_x, kid


def _mint_sarathi_token(
    priv: Ed25519PrivateKey,
    kid: str,
    *,
    issuer: str = "https://sarathi.bhiv.internal/authority",
    audience: str = "masterdb",
    evaluator_id: str = "bhiv.test.caller.v1",
    policy_reference: str = "masterdb.read@v1",
    verdict: str = "ALLOW",
    sub: str | None = None,
    jti: str | None = None,
    iat: int | None = None,
    nbf: int | None = None,
    exp: int | None = None,
    trace_id: str = "trace-001",
    execution_id: str = "exec-001",
    extra: dict | None = None,
) -> str:
    now_i = int(time.time()) if iat is None else iat
    payload = {
        "iss": issuer,
        "aud": audience,
        "sub": sub if sub is not None else str(uuid.uuid4()),
        "jti": jti if jti is not None else str(uuid.uuid4()),
        "iat": now_i,
        "nbf": now_i if nbf is None else nbf,
        "exp": now_i + 60 if exp is None else exp,
        "sarathi:verdict": verdict,
        "sarathi:evaluator_id": evaluator_id,
        "sarathi:policy_reference": policy_reference,
        "sarathi:trace_id": trace_id,
        "sarathi:execution_id": execution_id,
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, priv, algorithm="EdDSA", headers={"kid": kid, "typ": "JWT"})


def _build_service(
    tmp_path,
    kid: str,
    pub_x: str,
    *,
    issuer: str = "https://sarathi.bhiv.internal/authority",
    callers=None,
    allow_unconfirmed_policies: bool = False,
):
    db_url = f"sqlite:///{(tmp_path / 'replay.db').as_posix()}"
    replay = SarathiReplayStore(database_url=db_url)
    if callers is None:
        callers = {
            "bhiv.test.caller.v1": SarathiCallerPolicy(
                evaluator_id="bhiv.test.caller.v1",
                enabled=True,
                roles=["ecosystem-reader"],
                scopes=["masterdb:capabilities:read"],
                entitlements=["TANTRA"],
                allowed_policies=[
                    "masterdb.read@v1",
                    "masterdb.vajra.read@v1",
                    "masterdb.vajra.write@v1",
                    "masterdb.capabilities.read@v1",
                ],
                allowed_operations=["masterdb:read", "vajra:read", "vajra:write", "capabilities:read"],
            ),
            "bhiv.disabled.caller.v1": SarathiCallerPolicy(
                evaluator_id="bhiv.disabled.caller.v1",
                enabled=False,
                roles=["ecosystem-reader"],
                allowed_policies=["masterdb.read@v1"],
            ),
        }
    return AuthService(
        secret_key="test-local-secret-only-not-prod-0123456789",
        sarathi_pinned_keys=json.dumps({kid: pub_x}),
        sarathi_issuer=issuer,
        sarathi_audience="masterdb",
        sarathi_registry=SarathiCallerRegistry(
            callers, allow_unconfirmed_policies=allow_unconfirmed_policies
        ),
        sarathi_replay_store=replay,
    )


def test_pinned_key_rotation_and_rfc7638_thumbprint():
    priv1, x1, kid1 = _new_ed25519_keypair()
    priv2, x2, kid2 = _new_ed25519_keypair()
    assert len(kid1) == 64 and len(kid2) == 64
    pinned = parse_pinned_ed25519_keys(json.dumps({kid1: x1, kid2: x2}))
    assert set(pinned.keys()) == {kid1, kid2}
    with pytest.raises(ValueError):
        parse_pinned_ed25519_keys(json.dumps({"not-hex": x1}))


def test_self_minted_nonprod_sample_jwt_and_jwks(tmp_path):
    assert compute_rfc7638_ed25519_thumbprint(SAMPLE_X) == SAMPLE_KID
    priv, _, _ = _new_ed25519_keypair()
    callers = {
        "bhiv.sample.masterdb_client.nonprod.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.sample.masterdb_client.nonprod.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            entitlements=["TANTRA"],
            allowed_policies=["masterdb.read@v1"],
            allowed_operations=["masterdb:read"],
        )
    }
    svc = _build_service(tmp_path, SAMPLE_KID, SAMPLE_X, issuer=SAMPLE_ISSUER, callers=callers)

    # Deterministic non-production sample tokens (valid, wrong_audience, unknown_caller) checked at fixed clock
    priv, pub_x, kid = _new_ed25519_keypair()
    callers = {
        "bhiv.sample.masterdb_client.nonprod.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.sample.masterdb_client.nonprod.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            entitlements=["TANTRA"],
            allowed_policies=["masterdb.read@v1"],
            allowed_operations=["masterdb:read"],
        )
    }
    svc = _build_service(tmp_path, kid, pub_x, issuer=SAMPLE_ISSUER, callers=callers)

    raw_tok = _mint_sarathi_token(
        priv,
        kid,
        issuer=SAMPLE_ISSUER,
        evaluator_id="bhiv.sample.masterdb_client.nonprod.v1",
        iat=VERIFY_AT_UNIX,
        exp=VERIFY_AT_UNIX + 60,
    )
    ident = svc.decode_token(raw_tok, now=VERIFY_AT_UNIX)
    assert ident.actor == "bhiv.sample.masterdb_client.nonprod.v1"
    assert ident.auth_method == "EdDSA"
    assert ident.is_service_identity is True
    assert ident.is_tantra_verified is True

    # Replaying the exact sample token fails closed
    with pytest.raises(AuthTokenError, match="REPLAY"):
        svc.decode_token(raw_tok, now=VERIFY_AT_UNIX)

    wrong_aud_tok = _mint_sarathi_token(
        priv,
        kid,
        issuer=SAMPLE_ISSUER,
        audience="workflow-executor",
        evaluator_id="bhiv.sample.masterdb_client.nonprod.v1",
        iat=VERIFY_AT_UNIX,
        exp=VERIFY_AT_UNIX + 60,
    )
    with pytest.raises(AuthTokenError, match="(?i)audience"):
        svc.decode_token(wrong_aud_tok, now=VERIFY_AT_UNIX)

    unknown_caller_tok = _mint_sarathi_token(
        priv,
        kid,
        issuer=SAMPLE_ISSUER,
        evaluator_id="bhiv.unknown.caller.v1",
        iat=VERIFY_AT_UNIX,
        exp=VERIFY_AT_UNIX + 60,
    )
    with pytest.raises(AuthTokenError, match="not registered"):
        svc.decode_token(unknown_caller_tok, now=VERIFY_AT_UNIX)


def test_eddsa_positive_and_negative_validations(tmp_path):
    priv, pub_x, kid = _new_ed25519_keypair()
    svc = _build_service(tmp_path, kid, pub_x)

    # Valid
    tok = _mint_sarathi_token(priv, kid)
    ident = svc.decode_token(tok)
    assert ident.actor == "bhiv.test.caller.v1"
    assert ident.roles == ["ecosystem-reader"]
    assert ident.is_service_identity is True

    # Negative cases
    other_priv, _, _ = _new_ed25519_keypair()
    bad_cases = [
        _mint_sarathi_token(other_priv, kid),
        _mint_sarathi_token(priv, "0" * 64),
        _mint_sarathi_token(priv, kid, issuer="https://untrusted.example/auth"),
        _mint_sarathi_token(priv, kid, audience="workflow-executor"),
        _mint_sarathi_token(priv, kid, verdict="DENY"),
        _mint_sarathi_token(priv, kid, verdict="allow"),
        _mint_sarathi_token(priv, kid, exp=int(time.time()) + 120),
        _mint_sarathi_token(priv, kid, nbf=int(time.time()) - 2),
        _mint_sarathi_token(priv, kid, evaluator_id="bhiv.unknown.v1"),
        _mint_sarathi_token(priv, kid, evaluator_id="bhiv.disabled.caller.v1"),
        _mint_sarathi_token(priv, kid, policy_reference="masterdb.vajra.read@v1"),
        _mint_sarathi_token(priv, kid, policy_reference="masterdb.vajra.audit.write@v1"),
        _mint_sarathi_token(priv, kid, trace_id="../bad\nchar"),
    ]
    for idx, bad in enumerate(bad_cases):
        with pytest.raises(AuthTokenError, match="."):
            svc.decode_token(bad)


def test_algorithm_confusion_and_rs256_coexistence(tmp_path):
    priv, pub_x, kid = _new_ed25519_keypair()
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_pub_pem = rsa_priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    rsa_priv_pem = rsa_priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    svc = AuthService(
        secret_key="test-local-secret-only-not-prod-0123456789",
        public_key_pem=rsa_pub_pem,
        sarathi_pinned_keys=json.dumps({kid: pub_x}),
        sarathi_registry=SarathiCallerRegistry({
            "bhiv.test.caller.v1": SarathiCallerPolicy(
                evaluator_id="bhiv.test.caller.v1",
                roles=["ecosystem-reader"],
                allowed_policies=["masterdb.read@v1"],
            )
        }),
        sarathi_replay_store=SarathiReplayStore(database_url=f"sqlite:///{(tmp_path / 'r2.db').as_posix()}"),
    )

    # RS256 existing integration continues to work
    rs_tok, _ = svc.issue_rs256_token(actor="legacy-reader", private_key_pem=rsa_priv_pem, roles=["ecosystem-reader"])
    rs_ident = svc.decode_token(rs_tok)
    assert rs_ident.auth_method == "RS256"
    assert rs_ident.actor == "legacy-reader"

    # RS256 token claiming Sarathi issuer is rejected
    cross_rs, _ = svc.issue_rs256_token(
        actor="spoof",
        private_key_pem=rsa_priv_pem,
        roles=["ecosystem-reader"],
        issuer="https://sarathi.bhiv.internal/authority",
    )
    with pytest.raises(AuthTokenError, match="EdDSA"):
        svc.decode_token(cross_rs)

    # alg=none rejected
    _, p, _ = _mint_sarathi_token(priv, kid).split(".")
    none_hdr = _b64u(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    with pytest.raises(AuthTokenError):
        svc.decode_token(f"{none_hdr}.{p}.")

    # HS256 signed with raw public key bytes rejected
    raw_pub = base64.urlsafe_b64decode(pub_x + "==")
    hs_tok = jwt.encode(
        {"sub": "x", "iss": "https://sarathi.bhiv.internal/authority"},
        raw_pub,
        algorithm="HS256",
        headers={"kid": kid},
    )
    with pytest.raises(AuthTokenError):
        svc.decode_token(hs_tok)


def test_concurrent_multi_instance_restart_and_write_sub_replay(tmp_path):
    priv, pub_x, kid = _new_ed25519_keypair()
    db_url = f"sqlite:///{(tmp_path / 'shared_replay.db').as_posix()}"

    svc1 = _build_service(tmp_path, kid, pub_x, allow_unconfirmed_policies=True)
    svc1._sarathi_replay_store = SarathiReplayStore(database_url=db_url)
    svc2 = _build_service(tmp_path, kid, pub_x, allow_unconfirmed_policies=True)
    svc2._sarathi_replay_store = SarathiReplayStore(database_url=db_url)

    # Concurrent race on same jti across 8 threads
    race_tok = _mint_sarathi_token(priv, kid)
    results = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(lambda s: s.decode_token(race_tok), svc1 if i % 2 == 0 else svc2) for i in range(8)]
        for f in futs:
            try:
                f.result()
                results.append("OK")
            except AuthTokenError:
                results.append("DENY")
    assert results.count("OK") == 1
    assert results.count("DENY") == 7

    # Restart persistence: new instance rejects already-used jti
    svc3 = _build_service(tmp_path, kid, pub_x, allow_unconfirmed_policies=True)
    svc3._sarathi_replay_store = SarathiReplayStore(database_url=db_url)
    with pytest.raises(AuthTokenError, match="REPLAY"):
        svc3.decode_token(race_tok)

    # Write decision lowercase sub replay rejected even with a fresh jti
    write_sub = "807D0825-5164-73E8-A4C6-E1BA9524529D"
    w1 = _mint_sarathi_token(priv, kid, policy_reference="masterdb.vajra.write@v1", sub=write_sub)
    w2 = _mint_sarathi_token(priv, kid, policy_reference="masterdb.vajra.write@v1", sub=write_sub.lower())
    svc1.decode_token(w1, is_write=True)
    with pytest.raises(AuthTokenError, match="REPLAY"):
        svc2.decode_token(w2, is_write=True)

    # Cleanup purges expired jtis while retaining write decisions
    purged = svc1._sarathi_replay_store.purge_expired_jtis(now=time.time() + 10_000)
    assert purged >= 2
    w3 = _mint_sarathi_token(priv, kid, policy_reference="masterdb.vajra.write@v1", sub=write_sub.lower())
    with pytest.raises(AuthTokenError, match="REPLAY"):
        svc1.decode_token(w3, is_write=True)


def test_revocation_and_vajra_user_identity_separation(tmp_path, monkeypatch):
    import main
    from services.vajra.service import VajraRepositoryService

    priv, pub_x, kid = _new_ed25519_keypair()
    callers = {
        "bhiv.test.caller.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.test.caller.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            entitlements=["TANTRA"],
            allowed_policies=["masterdb.read@v1", "masterdb.vajra.read@v1"],
            allowed_operations=["masterdb:read", "vajra:read"],
        )
    }
    svc = _build_service(
        tmp_path,
        kid,
        pub_x,
        callers=callers,
    )
    svc._sarathi_registry._allow_unconfirmed_policies = True
    monkeypatch.setattr(main, "auth_service", svc)
    monkeypatch.setattr(
        main.app.state,
        "vajra_service",
        VajraRepositoryService(database_url=f"sqlite:///{(tmp_path / 'vajra.db').as_posix()}"),
        raising=False,
    )

    # Revoked Sarathi token is rejected
    revoked_tok = _mint_sarathi_token(priv, kid, jti="revoked-jti-123")
    svc.revoke_token("revoked-jti-123")
    with pytest.raises(AuthTokenError, match="revoked"):
        svc.decode_token(revoked_tok)

    # Service identity cannot impersonate a VAJRA user via decision_sub
    from services.vajra.models import WalletRegisterRequest

    vajra_svc = main.app.state.vajra_service
    user = vajra_svc.register_wallet_user(
        WalletRegisterRequest(
            username="alice",
            email="alice@example.com",
            password="Password123!",
            public_key="pub-alice-001-0123456789abcdef",
        )
    )
    user_id = user["user"]["id"]
    service_tok = _mint_sarathi_token(priv, kid, sub=user["user"]["username"], policy_reference="masterdb.vajra.read@v1")
    client = TestClient(main.app)
    resp = client.get(f"/vajra/users/{user_id}/wallets", headers={"Authorization": f"Bearer {service_tok}"})
    assert resp.status_code == 403
    assert "DENY:USER_IDENTITY_REQUIRED" in resp.text


def test_replay_storage_unavailable_fails_closed(tmp_path):
    priv, pub_x, kid = _new_ed25519_keypair()
    callers = {
        "bhiv.test.caller.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.test.caller.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            entitlements=["TANTRA"],
            allowed_policies=["masterdb.read@v1", "masterdb.vajra.read@v1"],
            allowed_operations=["masterdb:read", "vajra:read"],
        )
    }
    svc = _build_service(
        tmp_path,
        kid,
        pub_x,
        callers=callers,
    )
    svc._sarathi_registry._allow_unconfirmed_policies = True

    class BrokenStore:
        def consume_token(self, **kwargs):
            from auth.sarathi_replay import SarathiReplayStorageError
            raise SarathiReplayStorageError("db down")

    svc._sarathi_replay_store = BrokenStore()
    tok = _mint_sarathi_token(priv, kid)
    with pytest.raises(AuthTokenError, match="REPLAY_STORAGE_UNAVAILABLE"):
        svc.decode_token(tok)


def test_startup_config_reports_sarathi_presence_without_leaking_keys(monkeypatch):
    from services.startup_config import validate_configuration

    monkeypatch.setenv("AUTH_SARATHI_ENABLED", "true")
    monkeypatch.setenv("AUTH_SARATHI_PINNED_KEYS", json.dumps({SAMPLE_KID: SAMPLE_X}))
    report = validate_configuration()
    assert report["AUTH_SARATHI_ENABLED"]["enabled"] is True
    assert report["AUTH_SARATHI_PINNED_KEYS"]["set"] is True
    assert SAMPLE_X not in json.dumps(report)


def test_vajra_user_and_tx_routes_with_pravesh_sso_and_single_replay_consume(tmp_path, monkeypatch):
    import main
    from services.vajra.service import VajraRepositoryService

    priv, pub_x, kid = _new_ed25519_keypair()
    callers = {
        "bhiv.test.caller.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.test.caller.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            entitlements=["TANTRA"],
            allowed_policies=["masterdb.read@v1", "masterdb.vajra.read@v1"],
            allowed_operations=["masterdb:read", "vajra:read"],
        )
    }
    svc = _build_service(
        tmp_path,
        kid,
        pub_x,
        callers=callers,
    )
    svc._sarathi_registry._allow_unconfirmed_policies = True
    monkeypatch.setattr(main, "auth_service", svc)
    prev_vajra = getattr(main.app.state, "vajra_service", None)
    prev_sso = getattr(main.app.state, "pravesh_sso_adapter", None)
    vajra_svc = VajraRepositoryService(database_url=f"sqlite:///{(tmp_path / 'vajra_sso.db').as_posix()}")
    main.app.state.vajra_service = vajra_svc

    user = vajra_svc.sync_sso_user({"user_id": "pravesh-bob-1", "email": "bob@example.com", "roles": ["viewer"]})
    user_id = user["user"]["id"]

    class StubPraveshAdapter:
        def verify_sso_assertion(self, token: str):
            if token != "valid-pravesh-sso":
                from services.vajra.service import VajraAuthenticationError
                raise VajraAuthenticationError("invalid")
            return {"user_id": "pravesh-bob-1", "email": "bob@example.com", "roles": ["viewer"]}

    main.app.state.pravesh_sso_adapter = StubPraveshAdapter()
    try:
        client = TestClient(main.app)

        # Without X-Pravesh-Token, GET /vajra/users/{user_id} denies service identity
        tok1 = _mint_sarathi_token(priv, kid, sub=user["user"]["username"], policy_reference="masterdb.vajra.read@v1")
        r_deny = client.get(f"/vajra/users/{user_id}", headers={"Authorization": f"Bearer {tok1}"})
        assert r_deny.status_code == 403
        assert "DENY:USER_IDENTITY_REQUIRED" in r_deny.text

        # With verified X-Pravesh-Token, GET /vajra/users/{user_id} succeeds
        tok2 = _mint_sarathi_token(priv, kid, sub="unrelated-decision-sub", policy_reference="masterdb.vajra.read@v1")
        r_allow = client.get(
            f"/vajra/users/{user_id}",
            headers={"Authorization": f"Bearer {tok2}", "X-Pravesh-Token": "valid-pravesh-sso"},
        )
        assert r_allow.status_code == 200
        assert r_allow.json()["username"] == user["user"]["username"]

        # SecurityMiddleware + get_identity must not consume the same Sarathi token twice in one request
        tok3 = _mint_sarathi_token(priv, kid, policy_reference="masterdb.read@v1")
        r_prod = client.get("/production/health", headers={"Authorization": f"Bearer {tok3}"})
        assert r_prod.status_code == 200

        # Reusing tok3 on a second request fails closed as replay
        r_replay = client.get("/production/health", headers={"Authorization": f"Bearer {tok3}"})
        assert r_replay.status_code == 401
    finally:
        main.app.state.pravesh_sso_adapter = prev_sso
        main.app.state.vajra_service = prev_vajra


def test_non_production_route_single_consume_and_policy_enforcement(tmp_path, monkeypatch):
    import main
    prev_auth = main.auth_service
    priv, pub_x, kid = _new_ed25519_keypair()
    callers = {
        "bhiv.test.caller.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.test.caller.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            entitlements=["TANTRA"],
            allowed_policies=["masterdb.read@v1", "masterdb.vajra.read@v1"],
            allowed_operations=["masterdb:read", "vajra:read"],
        )
    }
    svc = _build_service(
        tmp_path,
        kid,
        pub_x,
        callers=callers,
    )
    svc._sarathi_registry._allow_unconfirmed_policies = True
    monkeypatch.setattr(main, "auth_service", svc)
    try:
        client = TestClient(main.app)
        tok = _mint_sarathi_token(priv, kid, policy_reference="masterdb.read@v1")
        r1 = client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {tok}"})
        assert r1.status_code == 200, r1.text
        r2 = client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {tok}"})
        assert r2.status_code == 401

        # masterdb.read@v1 cannot access write/unmapped routes
        tok_write = _mint_sarathi_token(priv, kid, policy_reference="masterdb.read@v1")
        r_unmapped = client.post(
            "/bcaes/convergence/prd-nonexistent",
            json={},
            headers={"Authorization": f"Bearer {tok_write}"},
        )
        assert r_unmapped.status_code == 403
    finally:
        main.auth_service = prev_auth


def test_official_nonprod_decision_and_signed_request_vectors():
    import hashlib
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    decision = {
        "schema_version": "tantra.decision.v1",
        "trace_id": "nonprod-sample-trace-0001",
        "input_hash": "93c4270cc07bf81e1d902036cda7f3f5d14f4ff6afd88f7a68776b39b0c49557",
        "decision_id": "f1bcc56c-8c43-1545-6fbd-09a5c1aea680",
        "decision_hash": "54c371c5c11003e73b5fc27edfe7ed4bc9f175478795839cb081e640c99f122a",
        "verdict": "ALLOW",
        "policy_reference": "nonprod.sample.policy@v1",
        "evaluator_id": "bhiv.nonprod.sample_evaluator.dev.v1",
        "enforcement_binding": "CLEARED:nonprod sample - NOT a production decision",
        "timestamp": "2026-11-19T03:34:13.2066199Z",
        "signature": {
            "alg": "Ed25519",
            "key_id": "bhiv.nonprod.sample_evaluator.dev.v1#ed25519-nonprod-sample-0001",
            "encoding": "base64url_no_pad",
            "value": (
                "WxmxtxFruXsBiN_OzyUsY9fBbIZwvWcTT2zfO7SmOPJAEzxTlyN9OXy9Jugs-Um1"
                "c99GN44LOM4P00FcjNnVBw"
            ),
        },
    }

    # Verify decision signature using official throwaway decision public key
    dec_pub = Ed25519PublicKey.from_public_bytes(
        bytes.fromhex("33490a5ee7ce06001b3aea05d80b14dd9082b7731f576bcbb732f515edf4c849")
    )
    first_ten = {k: decision[k] for k in (
        "schema_version", "trace_id", "input_hash", "decision_id", "decision_hash",
        "verdict", "policy_reference", "evaluator_id", "enforcement_binding", "timestamp",
    )}
    first_ten_bytes = json.dumps(first_ten, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sig_val = decision["signature"]["value"]
    dec_pub.verify(base64.urlsafe_b64decode(sig_val + ("=" * (-len(sig_val) % 4))), first_ten_bytes)

    # Verify decision_hash formula
    dh_input = json.dumps(
        {
            "schema_version": decision["schema_version"],
            "trace_id": decision["trace_id"],
            "input_hash": decision["input_hash"],
            "verdict": decision["verdict"],
            "policy_reference": decision["policy_reference"],
            "evaluator_id": decision["evaluator_id"],
        },
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    assert hashlib.sha256(dh_input).hexdigest() == decision["decision_hash"]

    # Verify decision_id formula
    did_input = json.dumps(
        {
            "trace_id": decision["trace_id"],
            "input_hash": decision["input_hash"],
            "evaluator_id": decision["evaluator_id"],
        },
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    h32 = hashlib.sha256(did_input).hexdigest()[:32]
    assert f"{h32[:8]}-{h32[8:12]}-{h32[12:16]}-{h32[16:20]}-{h32[20:32]}" == decision["decision_id"]

    # Verify signed request vector with throwaway seed
    seed = hashlib.sha256(b"sarathi-nonprod-request-signing-test-vector-v1").digest()
    priv = Ed25519PrivateKey.from_private_bytes(seed)
    pub_hex = priv.public_key().public_bytes_raw().hex()
    assert pub_hex == "64030614eb7713136261788da4cca350cd9240651c844a3844456e43ff2b0221"

    canonical_body = json.dumps(decision, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert (
        hashlib.sha256(canonical_body).hexdigest()
        == "6ee2763dbec8b507bb1f451fa938ae746eebc840c67cc6d6e11b34ac50ce7907"
    )
    msg = (
        canonical_body
        + b"\x1e"
        + b"nonprod-sample-nonce-0001"
        + b"\x1e"
        + b"2026-11-19T03:34:15Z"
        + b"\x1e"
        + b"nonprod-sample-core"
    )
    assert len(msg) == 830
    assert (
        hashlib.sha256(msg).hexdigest()
        == "711141b1baf5440af088f7c1de17c0a128be9b6f04b18949f795ddff41ae914a"
    )
    sig_b64 = "37WQ8vomFturWhr2W7N28WedHTxNL4OnoXwSndzk6Wvmb4FqD30aDJSrmbdACZhPaxQzVzpAIaZhj/mCY90pCw=="
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
    pub.verify(base64.b64decode(sig_b64), msg)

    with pytest.raises(InvalidSignature):
        pub.verify(base64.b64decode(sig_b64), msg + b"tamper")


def test_additional_eddsa_negative_and_startup_hardening(tmp_path, monkeypatch):
    priv, pub_x, kid = _new_ed25519_keypair()
    callers = {
        "bhiv.test.caller.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.test.caller.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            entitlements=["TANTRA"],
            allowed_policies=["masterdb.read@v1", "masterdb.vajra.read@v1"],
            allowed_operations=["masterdb:read", "vajra:read"],
        )
    }
    svc = _build_service(
        tmp_path,
        kid,
        pub_x,
        callers=callers,
    )
    svc._sarathi_registry._allow_unconfirmed_policies = True

    # Expired token
    old = int(time.time()) - 120
    with pytest.raises(AuthTokenError):
        svc.decode_token(_mint_sarathi_token(priv, kid, iat=old, nbf=old, exp=old + 60))

    # Missing kid
    now_i = int(time.time())
    no_kid_tok = jwt.encode(
        {
            "iss": "https://sarathi.bhiv.internal/authority",
            "aud": "masterdb",
            "sub": str(uuid.uuid4()),
            "jti": str(uuid.uuid4()),
            "iat": now_i,
            "nbf": now_i,
            "exp": now_i + 60,
            "sarathi:verdict": "ALLOW",
            "sarathi:evaluator_id": "bhiv.test.caller.v1",
            "sarathi:policy_reference": "masterdb.read@v1",
            "sarathi:trace_id": "t1",
            "sarathi:execution_id": "e1",
        },
        priv,
        algorithm="EdDSA",
    )
    with pytest.raises(AuthTokenError):
        svc.decode_token(no_kid_tok)

    # Missing verdict, evaluator_id, or policy_reference
    for drop_claim in ("sarathi:verdict", "sarathi:evaluator_id", "sarathi:policy_reference"):
        claims = {
            "iss": "https://sarathi.bhiv.internal/authority",
            "aud": "masterdb",
            "sub": str(uuid.uuid4()),
            "jti": str(uuid.uuid4()),
            "iat": now_i,
            "nbf": now_i,
            "exp": now_i + 60,
            "sarathi:verdict": "ALLOW",
            "sarathi:evaluator_id": "bhiv.test.caller.v1",
            "sarathi:policy_reference": "masterdb.read@v1",
            "sarathi:trace_id": "t1",
            "sarathi:execution_id": "e1",
        }
        del claims[drop_claim]
        with pytest.raises(AuthTokenError):
            svc.decode_token(jwt.encode(claims, priv, algorithm="EdDSA", headers={"kid": kid}))

    # CET-shaped token rejected
    cet_tok = _mint_sarathi_token(
        priv,
        kid,
        audience="bhiv-core-runtime",
        verdict="allow",
        extra={"sarathi:boundary": "cet"},
    )
    with pytest.raises(AuthTokenError):
        svc.decode_token(cet_tok)

    # Mismatched kid vs x RFC 7638 thumbprint rejected at startup
    with pytest.raises(ValueError, match="thumbprint"):
        parse_pinned_ed25519_keys(json.dumps({"0" * 64: pub_x}))

    # RS256 refused when JWT_ALGORITHM=EdDSA
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_pub_pem = rsa_priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    rsa_priv_pem = rsa_priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    monkeypatch.setenv("JWT_ALGORITHM", "EdDSA")
    ed_only_svc = AuthService(
        secret_key="test-local-secret-only-not-prod-0123456789",
        public_key_pem=rsa_pub_pem,
        sarathi_pinned_keys=json.dumps({kid: pub_x}),
        sarathi_replay_store=SarathiReplayStore(database_url=f"sqlite:///{(tmp_path / 'edonly.db').as_posix()}"),
    )
    rs_tok, _ = ed_only_svc.issue_rs256_token(actor="legacy", private_key_pem=rsa_priv_pem, roles=["ecosystem-reader"])
    with pytest.raises(AuthTokenError, match="disabled"):
        ed_only_svc.decode_token(rs_tok)

    # Production startup with Sarathi enabled and no pinned keys fails closed
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_JWT_SECRET", "prod-test-only-secret-at-least-32-chars!!")
    monkeypatch.setenv("AUTH_SARATHI_ENABLED", "true")
    monkeypatch.delenv("AUTH_SARATHI_PINNED_KEYS", raising=False)
    monkeypatch.delenv("AUTH_SARATHI_PINNED_KEYS_PATH", raising=False)
    with pytest.raises(RuntimeError, match="AUTH_SARATHI_PINNED_KEYS"):
        AuthService()

    # Production startup with Sarathi enabled and SQLite replay store fails closed
    monkeypatch.setenv("AUTH_SARATHI_PINNED_KEYS", json.dumps({kid: pub_x}))
    monkeypatch.delenv("MASTERDB_DATABASE_URL", raising=False)
    monkeypatch.setenv("MASTERDB_STORAGE_DIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        AuthService()
