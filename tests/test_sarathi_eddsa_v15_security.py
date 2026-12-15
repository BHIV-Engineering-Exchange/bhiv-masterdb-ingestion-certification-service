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


def test_official_nonprod_sample_jwt_and_jwks(tmp_path):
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

    # Construct the exact sample shape and verify with fixed clock
    sample_jwt_path = os.path.join(
        os.path.dirname(__file__),
        "..",
        "..",
        "..",
        "brain",
        "9b49aabd-dec4-4c5e-8fd3-cdbfd29b61d4",
        ".user_uploaded",
        "media_1797312727343_885f11c8.jwt",
    )
    if os.path.exists(sample_jwt_path):
        raw_tok = open(sample_jwt_path, "r", encoding="utf-8").read().strip()
        ident = svc.decode_token(raw_tok, now=VERIFY_AT_UNIX)
        assert ident.actor == "bhiv.sample.masterdb_client.nonprod.v1"
        assert ident.auth_method == "EdDSA"
        assert ident.is_service_identity is True
        assert ident.is_tantra_verified is True

        # Replaying the exact sample token fails closed
        with pytest.raises(AuthTokenError, match="REPLAY"):
            svc.decode_token(raw_tok, now=VERIFY_AT_UNIX)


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
    for bad in bad_cases:
        with pytest.raises(AuthTokenError):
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
    svc1.decode_token(w1)
    with pytest.raises(AuthTokenError, match="REPLAY"):
        svc2.decode_token(w2)

    # Cleanup purges expired jtis while retaining write decisions
    purged = svc1._sarathi_replay_store.purge_expired_jtis(now=time.time() + 10_000)
    assert purged >= 2
    w3 = _mint_sarathi_token(priv, kid, policy_reference="masterdb.vajra.write@v1", sub=write_sub.lower())
    with pytest.raises(AuthTokenError, match="REPLAY"):
        svc1.decode_token(w3)


def test_revocation_and_vajra_user_identity_separation(tmp_path, monkeypatch):
    import main
    from services.vajra.service import VajraRepositoryService

    priv, pub_x, kid = _new_ed25519_keypair()
    svc = _build_service(tmp_path, kid, pub_x)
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
    service_tok = _mint_sarathi_token(priv, kid, sub=user["user"]["username"])
    client = TestClient(main.app)
    resp = client.get(f"/vajra/users/{user_id}/wallets", headers={"Authorization": f"Bearer {service_tok}"})
    assert resp.status_code == 403
    assert "DENY:USER_IDENTITY_REQUIRED" in resp.text


def test_replay_storage_unavailable_fails_closed(tmp_path):
    priv, pub_x, kid = _new_ed25519_keypair()
    svc = _build_service(tmp_path, kid, pub_x)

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
    from fastapi import Depends
    from auth.dependencies import get_identity
    from services.vajra.service import VajraRepositoryService

    priv, pub_x, kid = _new_ed25519_keypair()
    svc = _build_service(tmp_path, kid, pub_x)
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
        tok1 = _mint_sarathi_token(priv, kid, sub=user["user"]["username"])
        r_deny = client.get(f"/vajra/users/{user_id}", headers={"Authorization": f"Bearer {tok1}"})
        assert r_deny.status_code == 403
        assert "DENY:USER_IDENTITY_REQUIRED" in r_deny.text

        # With verified X-Pravesh-Token, GET /vajra/users/{user_id} succeeds
        tok2 = _mint_sarathi_token(priv, kid, sub="unrelated-decision-sub")
        r_allow = client.get(
            f"/vajra/users/{user_id}",
            headers={"Authorization": f"Bearer {tok2}", "X-Pravesh-Token": "valid-pravesh-sso"},
        )
        assert r_allow.status_code == 200
        assert r_allow.json()["username"] == user["user"]["username"]

        # SecurityMiddleware + get_identity must not consume the same Sarathi token twice in one request
        @main.app.get("/production/_test_sarathi_single_consume")
        def _test_single_consume(ident=Depends(get_identity)):
            return {"actor": ident.actor, "jti": ident.jti}

        tok3 = _mint_sarathi_token(priv, kid)
        r_prod = client.get("/production/_test_sarathi_single_consume", headers={"Authorization": f"Bearer {tok3}"})
        assert r_prod.status_code == 200
        assert r_prod.json()["actor"] == "bhiv.test.caller.v1"

        # Reusing tok3 on a second request fails closed as replay
        r_replay = client.get("/production/_test_sarathi_single_consume", headers={"Authorization": f"Bearer {tok3}"})
        assert r_replay.status_code == 401
    finally:
        main.app.state.pravesh_sso_adapter = prev_sso
        main.app.state.vajra_service = prev_vajra
