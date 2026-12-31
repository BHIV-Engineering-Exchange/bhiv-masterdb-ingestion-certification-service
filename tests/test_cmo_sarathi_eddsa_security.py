"""Security, entitlement, tenant, and Pravah service-writer tests for CMO Sarathi EdDSA integration."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import time
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
import jwt
import pytest

from auth.sarathi_registry import SarathiAuthorizationError, SarathiCallerPolicy, SarathiCallerRegistry
from auth.sarathi_replay import SarathiReplayStore
from auth.service import AuthService, AuthTokenError
import main
from security.public_key import compute_rfc7638_ed25519_thumbprint
from services.cmo.schema import configure_cmo_engine, migrate_cmo_schema
from services.cmo.service import CmoWorkflowService


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _new_ed():
    priv = Ed25519PrivateKey.generate()
    pub_x = _b64u(priv.public_key().public_bytes_raw())
    kid = compute_rfc7638_ed25519_thumbprint(pub_x)
    return priv, pub_x, kid


def _mint(
    priv: Ed25519PrivateKey,
    kid: str,
    *,
    evaluator_id: str = "bhiv.cmo.agent.prod.v1",
    policy_reference: str = "masterdb.cmo.workflows.write@v1",
    issuer: str = "https://sarathi.bhiv.internal/authority",
    audience: str = "masterdb",
    verdict: str = "ALLOW",
    ttl: int = 60,
    jti: str | None = None,
    sub: str | None = None,
) -> str:
    now_i = int(time.time())
    return jwt.encode(
        {
            "iss": issuer,
            "aud": audience,
            "sub": sub or f"sub-{uuid.uuid4().hex[:8]}",
            "jti": jti or f"jti-{uuid.uuid4().hex}",
            "iat": now_i,
            "nbf": now_i,
            "exp": now_i + ttl,
            "sarathi:verdict": verdict,
            "sarathi:evaluator_id": evaluator_id,
            "sarathi:policy_reference": policy_reference,
            "sarathi:trace_id": "trc-mdb-cmo",
            "sarathi:execution_id": "exec-mdb-cmo",
        },
        priv,
        algorithm="EdDSA",
        headers={"kid": kid, "typ": "JWT"},
    )


def _setup_client(tmp_path, monkeypatch, *, allow_unconfirmed: bool = True):
    priv, pub_x, kid = _new_ed()
    db_file = tmp_path / "cmo_sarathi.db"
    replay = SarathiReplayStore(database_url=f"sqlite:///{(tmp_path / 'replay.db').as_posix()}")
    callers = {
        "bhiv.cmo.agent.prod.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.cmo.agent.prod.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read", "masterdb:cmo:read", "masterdb:cmo:write", "masterdb:pravah:write"],
            entitlements=["CMO_AGENT", "TANTRA"],
            allowed_policies=[
                "masterdb.cmo.workflows.read@v1",
                "masterdb.cmo.workflows.write@v1",
                "masterdb.pravah.events.write@v1",
                "masterdb.pravah.ledger.read@v1",
            ],
            allowed_operations=["cmo:workflows:read", "cmo:workflows:write", "pravah:events:write", "pravah:ledger:read"],
        ),
        "bhiv.unentitled.caller.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.unentitled.caller.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:cmo:read"],
            entitlements=["OTHER_APP"],
            allowed_policies=["masterdb.cmo.workflows.read@v1"],
            allowed_operations=["cmo:workflows:read"],
        ),
    }
    monkeypatch.setenv("AUTH_SARATHI_ENABLED", "true")
    auth_svc = AuthService(
        secret_key="test-local-secret-only-not-prod-0123456789",
        sarathi_pinned_keys=json.dumps({kid: pub_x}),
        sarathi_issuer="https://sarathi.bhiv.internal/authority",
        sarathi_audience="masterdb",
        sarathi_registry=SarathiCallerRegistry(callers, allow_unconfirmed_policies=allow_unconfirmed),
        sarathi_replay_store=replay,
    )
    db_url = f"sqlite:///{db_file.as_posix()}"
    cmo_svc = CmoWorkflowService(database_url=db_url, auto_migrate=True)
    monkeypatch.setattr(main, "auth_service", auth_svc)
    monkeypatch.setattr(main.app.state, "cmo_service", cmo_svc)
    monkeypatch.setenv("AUTH_ALLOWED_TENANTS_BHIV_CMO_AGENT_PROD_V1", "tenant-cmo-prod-01")
    client = TestClient(main.app)
    return client, priv, kid, auth_svc


def test_cmo_sarathi_eddsa_workflows_tenant_and_pravah_scoping(tmp_path, monkeypatch):
    client, priv, kid, _ = _setup_client(tmp_path, monkeypatch, allow_unconfirmed=True)

    # 1. Create workflow with EdDSA token -> 201, actor derived from sarathi:evaluator_id
    now_iso = "2026-12-30T08:00:00+00:00"
    create_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1")
    r_create = client.post(
        "/cmo/workflows",
        headers={"Authorization": f"Bearer {create_tok}", "Idempotency-Key": "idem-sar-1", "X-Tenant-Id": "tenant-cmo-prod-01"},
        json={
            "record": {
                "request_id": "REQ-SAR-001",
                "trace_id": "TRC-SAR-001",
                "status": "AWAITING_APPROVAL",
                "request": {
                    "request_id": "REQ-SAR-001",
                    "title": "Sarathi EdDSA Test",
                    "proposal_text": "Test workflow creation via Sarathi EdDSA",
                    "department": "Marketing",
                    "created_at": now_iso,
                },
                "created_at": now_iso,
                "updated_at": now_iso,
            }
        },
    )
    assert r_create.status_code == 201
    assert r_create.json()["tenant_id"] == "tenant-cmo-prod-01"

    # 2. Cross-tenant & malformed tenant rejected
    bad_tenant_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    r_cross = client.get(
        "/cmo/workflows/REQ-SAR-001",
        headers={"Authorization": f"Bearer {bad_tenant_tok}", "X-Tenant-Id": "tenant-other-999"},
    )
    assert r_cross.status_code == 403

    malformed_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    r_mal = client.get(
        "/cmo/workflows/REQ-SAR-001",
        headers={"Authorization": f"Bearer {malformed_tok}", "X-Tenant-Id": "bad tenant!!"},
    )
    assert r_mal.status_code == 422

    # 3. Unentitled caller (lacks CMO_AGENT) rejected -> 403
    unent_tok = _mint(priv, kid, evaluator_id="bhiv.unentitled.caller.v1", policy_reference="masterdb.cmo.workflows.read@v1")
    r_unent = client.get("/cmo/workflows", headers={"Authorization": f"Bearer {unent_tok}"})
    assert r_unent.status_code == 403

    # 4. Pravah service-writer allows masterdb.pravah.events.write@v1 without admin role
    pravah_tok = _mint(priv, kid, policy_reference="masterdb.pravah.events.write@v1")
    r_pravah = client.post(
        "/pravah/events",
        headers={"Authorization": f"Bearer {pravah_tok}"},
        json={
            "event_id": f"evt-{uuid.uuid4().hex[:8]}",
            "topic": "cmo.workflow",
            "event_type": "INGESTION_REQUESTED",
            "entity_type": "dataset",
            "entity_id": "REQ-SAR-001",
            "producer": "ignored",
            "target_status": "INGESTED",
            "payload": {"score": 95},
            "correlation_id": "TRC-SAR-001",
            "idempotency_key": f"idem-evt-{uuid.uuid4().hex[:8]}",
        },
    )
    assert r_pravah.status_code == 201

    # 5. Wrong policy on /pravah/events -> 403
    wrong_pravah_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    r_wrong_p = client.post(
        "/pravah/events",
        headers={"Authorization": f"Bearer {wrong_pravah_tok}"},
        json={
            "event_id": f"evt-{uuid.uuid4().hex[:8]}",
            "topic": "cmo.workflow",
            "event_type": "INGESTION_REQUESTED",
            "entity_type": "dataset",
            "entity_id": "REQ-SAR-001",
            "producer": "ignored",
            "target_status": "INGESTED",
            "payload": {},
            "correlation_id": "TRC-SAR-001",
            "idempotency_key": f"idem-evt-{uuid.uuid4().hex[:8]}",
        },
    )
    assert r_wrong_p.status_code == 403


def test_unconfirmed_cmo_policies_disabled_by_default_and_concurrent_replay_rejected(tmp_path, monkeypatch):
    client, priv, kid, auth_svc = _setup_client(tmp_path, monkeypatch, allow_unconfirmed=False)
    tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    r = client.get("/cmo/workflows", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 401  # Unconfirmed policy rejected at decode_token

    # Privileged role escalation in SarathiCallerRegistry must fail validation
    with pytest.raises(SarathiAuthorizationError):
        from auth.sarathi_registry import _validate_caller_policy
        _validate_caller_policy(
            SarathiCallerPolicy(
                evaluator_id="bhiv.cmo.agent.prod.v1",
                roles=["admin"],
                allowed_policies=["masterdb.read@v1"],
            )
        )

    # Concurrent JTI replay: only 1 succeeds
    client2, priv2, kid2, _ = _setup_client(tmp_path / "c2", monkeypatch, allow_unconfirmed=True)
    fixed_jti = f"jti-conc-{uuid.uuid4().hex}"
    shared_tok = _mint(priv2, kid2, policy_reference="masterdb.cmo.workflows.read@v1", jti=fixed_jti)
    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(
            pool.map(
                lambda _: client2.get(
                    "/cmo/workflows",
                    headers={"Authorization": f"Bearer {shared_tok}", "X-Tenant-Id": "tenant-cmo-prod-01"},
                ).status_code,
                range(4),
            )
        )
    assert statuses.count(200) == 1
    assert statuses.count(401) == 3


def test_auth_entitled_apps_env_enforced_when_registry_entitlements_empty(tmp_path, monkeypatch):
    priv, pub_x, kid = _new_ed()
    replay = SarathiReplayStore(database_url=f"sqlite:///{(tmp_path / 'replay_ent.db').as_posix()}")
    callers = {
        "bhiv.cmo.agent.prod.v1": SarathiCallerPolicy(
            evaluator_id="bhiv.cmo.agent.prod.v1",
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:cmo:read"],
            entitlements=[],  # Intentionally empty; must rely on AUTH_ENTITLED_APPS_BHIV_CMO_AGENT_PROD_V1
            allowed_policies=["masterdb.cmo.workflows.read@v1"],
            allowed_operations=["cmo:workflows:read"],
        )
    }
    monkeypatch.setenv("AUTH_SARATHI_ENABLED", "true")
    auth_svc = AuthService(
        secret_key="test-local-secret-only-not-prod-0123456789",
        sarathi_pinned_keys=json.dumps({kid: pub_x}),
        sarathi_issuer="https://sarathi.bhiv.internal/authority",
        sarathi_audience="masterdb",
        sarathi_registry=SarathiCallerRegistry(callers, allow_unconfirmed_policies=True),
        sarathi_replay_store=replay,
    )
    cmo_svc = CmoWorkflowService(database_url=f"sqlite:///{(tmp_path / 'cmo_ent.db').as_posix()}", auto_migrate=True)
    monkeypatch.setattr(main, "auth_service", auth_svc)
    monkeypatch.setattr(main.app.state, "cmo_service", cmo_svc)
    monkeypatch.delenv("AUTH_ENTITLED_APPS_BHIV_CMO_AGENT_PROD_V1", raising=False)
    client = TestClient(main.app)

    tok1 = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    assert client.get("/cmo/workflows", headers={"Authorization": f"Bearer {tok1}"}).status_code == 403

    monkeypatch.setenv("AUTH_ENTITLED_APPS_BHIV_CMO_AGENT_PROD_V1", "CMO_AGENT")
    tok2 = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    assert client.get("/cmo/workflows", headers={"Authorization": f"Bearer {tok2}"}).status_code == 200


def test_production_key_isolation_rejects_unknown_throwaway_and_missing_keys(tmp_path):
    prod_kid = "34c9360e7c217c451550d82a78a2321fbe219e4e8ca7abedbabd64428ec4b164"
    prod_x = "-n20blueFa_FLURCtxozlATby0PqafpgQy7b4cR-V8I"
    test_priv, _, test_kid = _new_ed()

    # Production trust with ONLY approved Sarathi prod key rejects throwaway/test kid and unknown kid
    prod_auth = AuthService(
        secret_key="test-local-secret-only-not-prod-0123456789",
        sarathi_pinned_keys=json.dumps({prod_kid: prod_x}),
        sarathi_issuer="https://sarathi.bhiv.internal/authority",
        sarathi_audience="masterdb",
        sarathi_registry=SarathiCallerRegistry({}),
        sarathi_replay_store=SarathiReplayStore(database_url=f"sqlite:///{(tmp_path / 'rep_p.db').as_posix()}"),
    )
    tok_test_key = _mint(test_priv, test_kid, policy_reference="masterdb.read@v1")
    with pytest.raises(AuthTokenError, match="Unknown Sarathi signing key"):
        prod_auth.decode_token(tok_test_key)

    tok_unknown_kid = _mint(test_priv, "f" * 64, policy_reference="masterdb.read@v1")
    with pytest.raises(AuthTokenError, match="Unknown Sarathi signing key"):
        prod_auth.decode_token(tok_unknown_kid)

    # Missing pinned keys fails closed
    no_key_auth = AuthService(
        secret_key="test-local-secret-only-not-prod-0123456789",
        sarathi_pinned_keys="",
        sarathi_issuer="https://sarathi.bhiv.internal/authority",
        sarathi_audience="masterdb",
        sarathi_registry=SarathiCallerRegistry({}),
        sarathi_replay_store=SarathiReplayStore(database_url=f"sqlite:///{(tmp_path / 'rep_n.db').as_posix()}"),
    )
    with pytest.raises(AuthTokenError):
        no_key_auth.decode_token(tok_test_key)


def test_hemanth_official_sarathi_minted_samples_against_masterdb_auth_service(tmp_path):
    """Verify all 5 cases using Hemanth's official Sarathi-minted nonprod samples against MasterDB AuthService."""
    from pathlib import Path

    fix_dir = Path(__file__).resolve().parent / "fixtures" / "sarathi_nonprod"
    samples = json.loads((fix_dir / "sarathi_masterdb_nonprod_samples.json").read_text(encoding="utf-8"))
    jwks = json.loads((fix_dir / "sarathi_masterdb_nonprod_jwks.json").read_text(encoding="utf-8"))
    sample_jwt_file = (fix_dir / "sarathi_masterdb_nonprod_sample.jwt").read_text(encoding="utf-8").strip()

    assert samples["tokens"]["valid"]["token"] == sample_jwt_file
    verify_at = int(samples["verify_at_unix"])
    pinned = {k["kid"]: k["x"] for k in jwks["keys"]}
    callers = {
        caller_id: SarathiCallerPolicy(
            evaluator_id=caller_id,
            enabled=True,
            roles=["ecosystem-reader"],
            scopes=["masterdb:capabilities:read"],
            allowed_policies=["masterdb.read@v1"],
            allowed_operations=["masterdb:read"],
        )
        for caller_id in samples["entitled_callers_for_this_sample"]
    }
    auth_svc = AuthService(
        secret_key="test-local-secret-only-not-prod-0123456789",
        sarathi_pinned_keys=json.dumps(pinned),
        sarathi_issuer=samples["issuer"],
        sarathi_audience=samples["audience"],
        sarathi_registry=SarathiCallerRegistry(callers),
        sarathi_replay_store=SarathiReplayStore(database_url=f"sqlite:///{(tmp_path / 'official_samples_replay.db').as_posix()}"),
    )

    # 1. Entitled caller with masterdb audience at verify_at_unix: ACCEPT
    ident = auth_svc.decode_token(sample_jwt_file, now=verify_at)
    assert ident.actor == "bhiv.sample.masterdb_client.nonprod.v1"
    assert ident.auth_method == "EdDSA"
    assert ident.is_service_identity is True
    assert ident.policy_reference == "masterdb.read@v1"

    # 2. Repeated accepted token at verify_at_unix: REJECT (replay)
    with pytest.raises(AuthTokenError, match="REPLAY"):
        auth_svc.decode_token(sample_jwt_file, now=verify_at)

    # 3. Unknown caller at verify_at_unix: REJECT
    with pytest.raises(AuthTokenError, match="not registered"):
        auth_svc.decode_token(samples["tokens"]["unknown_caller"]["token"], now=verify_at)

    # 4. workflow-executor audience at verify_at_unix: REJECT
    with pytest.raises(AuthTokenError, match="(?i)audience"):
        auth_svc.decode_token(samples["tokens"]["wrong_audience"]["token"], now=verify_at)

    # 5. Expired samples at actual current time (now=None): REJECT
    for key_name in ("valid", "unknown_caller", "wrong_audience"):
        with pytest.raises(AuthTokenError):
            auth_svc.decode_token(samples["tokens"][key_name]["token"], now=None)
