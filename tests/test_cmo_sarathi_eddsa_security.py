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
            allowed_topics=["cmo.workflow", "cmo_workflow"],
            allowed_entity_types=["dataset"],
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
    monkeypatch.setenv("AUTH_ENTITLED_APPS_BHIV_CMO_AGENT_PROD_V1", "CMO_AGENT")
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
    monkeypatch.setenv("AUTH_ALLOWED_TENANTS_BHIV_CMO_AGENT_PROD_V1", "tenant-cmo-prod-01")
    client = TestClient(main.app)

    tok1 = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    assert client.get("/cmo/workflows", headers={"Authorization": f"Bearer {tok1}"}).status_code == 403

    monkeypatch.setenv("AUTH_ENTITLED_APPS_BHIV_CMO_AGENT_PROD_V1", "OTHER_APP")
    tok_wrong = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    assert client.get("/cmo/workflows", headers={"Authorization": f"Bearer {tok_wrong}"}).status_code == 403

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

    # 5. Expired samples at actual current time (now=None): REJECT with expired reason for valid & unknown_caller
    for key_name in ("valid", "unknown_caller"):
        with pytest.raises(AuthTokenError, match="(?i)expired"):
            auth_svc.decode_token(samples["tokens"][key_name]["token"], now=None)
    with pytest.raises(AuthTokenError):
        auth_svc.decode_token(samples["tokens"]["wrong_audience"]["token"], now=None)


def test_a5_production_from_env_ignores_allow_unconfirmed_and_accepts_masterdb_read(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES", "true")
    monkeypatch.setenv(
        "AUTH_SARATHI_CALLERS_JSON",
        json.dumps({
            "bhiv.cmo.agent.prod.v1": {
                "enabled": True,
                "roles": ["ecosystem-reader"],
                "scopes": ["masterdb:capabilities:read", "masterdb:cmo:read", "masterdb:cmo:write", "masterdb:pravah:write"],
                "allowed_policies": [
                    "masterdb.read@v1",
                    "masterdb.cmo.workflows.read@v1",
                    "masterdb.cmo.workflows.write@v1",
                    "masterdb.pravah.events.write@v1",
                    "masterdb.pravah.ledger.read@v1",
                ],
                "allowed_operations": ["masterdb:read", "cmo:workflows:read", "cmo:workflows:write", "pravah:events:write", "pravah:ledger:read"],
            }
        }),
    )
    reg = SarathiCallerRegistry.from_env()
    assert reg.authorize_caller(evaluator_id="bhiv.cmo.agent.prod.v1", policy_reference="masterdb.read@v1").evaluator_id == "bhiv.cmo.agent.prod.v1"
    for unconfirmed in (
        "masterdb.cmo.workflows.read@v1",
        "masterdb.cmo.workflows.write@v1",
        "masterdb.pravah.events.write@v1",
        "masterdb.pravah.ledger.read@v1",
    ):
        with pytest.raises(SarathiAuthorizationError, match="unconfirmed"):
            reg.authorize_caller(evaluator_id="bhiv.cmo.agent.prod.v1", policy_reference=unconfirmed)


def test_section_b_http_repeated_sub_case_insensitive_and_request_id_and_pravah_scope(tmp_path, monkeypatch):
    client, priv, kid, auth_svc = _setup_client(tmp_path, monkeypatch, allow_unconfirmed=True)
    now_iso = "2026-12-31T08:00:00+00:00"

    # 1. Repeated sub (different letter case, distinct jti) on POST /cmo/workflows -> 401 DENY:REPLAY
    jti_1 = f"jti-w1-{uuid.uuid4().hex}"
    jti_2 = f"jti-w2-{uuid.uuid4().hex}"
    tok_1 = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1", sub="Sub-Case-Write-1", jti=jti_1)
    tok_2 = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1", sub="sub-case-write-1", jti=jti_2)
    payload = {
        "record": {
            "request_id": "REQ-SECB-01",
            "trace_id": "TRC-SECB-01",
            "status": "AWAITING_APPROVAL",
            "request": {"request_id": "REQ-SECB-01", "title": "SecB", "proposal_text": "Test", "department": "Marketing", "created_at": now_iso},
            "created_at": now_iso,
            "updated_at": now_iso,
        }
    }
    r_ok = client.post("/cmo/workflows", headers={"Authorization": f"Bearer {tok_1}", "Idempotency-Key": "idem-secb-1", "X-Tenant-Id": "tenant-cmo-prod-01"}, json=payload)
    assert r_ok.status_code == 201
    r_dup_sub = client.post("/cmo/workflows", headers={"Authorization": f"Bearer {tok_2}", "Idempotency-Key": "idem-secb-2", "X-Tenant-Id": "tenant-cmo-prod-01"}, json={**payload, "record": {**payload["record"], "request_id": "REQ-SECB-02", "request": {**payload["record"]["request"], "request_id": "REQ-SECB-02"}}})
    assert r_dup_sub.status_code == 401
    assert "DENY:REPLAY" in r_dup_sub.text
    assert client.get("/cmo/workflows/REQ-SECB-02", headers={"Authorization": f"Bearer {_mint(priv, kid, policy_reference='masterdb.cmo.workflows.read@v1')}", "X-Tenant-Id": "tenant-cmo-prod-01"}).status_code == 404
    # Independent jti replay check (distinct sub, same jti_1 -> DENY:REPLAY)
    tok_same_jti = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1", sub="Sub-Fresh-For-Jti", jti=jti_1)
    r_jti_dup = client.post("/cmo/workflows", headers={"Authorization": f"Bearer {tok_same_jti}", "Idempotency-Key": "idem-secb-3", "X-Tenant-Id": "tenant-cmo-prod-01"}, json=payload)
    assert r_jti_dup.status_code == 401 and "DENY:REPLAY" in r_jti_dup.text

    # 2. Repeated sub on PATCH /cmo/workflows/{id} on a non-final workflow -> 401 DENY:REPLAY, no state/audit mutation, fresh token succeeds
    p_nf_req = "REQ-SECB-NF-01"
    nf_payload = {
        "record": {
            "request_id": p_nf_req,
            "trace_id": "TRC-SECB-NF-01",
            "status": "AWAITING_APPROVAL",
            "request": {"request_id": p_nf_req, "title": "SecB-NF", "proposal_text": "Test NF", "department": "Marketing", "created_at": now_iso},
            "created_at": now_iso,
            "updated_at": now_iso,
        }
    }
    assert client.post("/cmo/workflows", headers={"Authorization": f"Bearer {_mint(priv, kid, policy_reference='masterdb.cmo.workflows.write@v1', sub='Sub-NF-Create')}", "Idempotency-Key": "idem-nf-create", "X-Tenant-Id": "tenant-cmo-prod-01"}, json=nf_payload).status_code == 201
    p_tok1 = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1", sub="Sub-Patch-1")
    p_tok2 = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1", sub="sub-patch-1")
    p_tok_fresh = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1", sub="Sub-Patch-Fresh")
    assert client.patch(f"/cmo/workflows/{p_nf_req}", headers={"Authorization": f"Bearer {p_tok1}", "If-Match": '"1"', "Idempotency-Key": "idem-p-1", "X-Tenant-Id": "tenant-cmo-prod-01"}, json={"status": "AWAITING_APPROVAL", "updated_at": now_iso}).status_code == 200
    r_before_patch = client.get(f"/cmo/workflows/{p_nf_req}", headers={"Authorization": f"Bearer {_mint(priv, kid, policy_reference='masterdb.cmo.workflows.read@v1')}", "X-Tenant-Id": "tenant-cmo-prod-01"})
    assert r_before_patch.status_code == 200 and r_before_patch.json()["version"] == 2 and r_before_patch.json()["record"]["status"] == "AWAITING_APPROVAL"
    audit_before_patch = None
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from services.cmo.models import CmoWorkflowAuditORM
    with Session(client.app.state.cmo_service.engine) as db:
        audit_before_patch = [
            (r.id, r.action, r.version, r.details_json)
            for r in db.scalars(
                select(CmoWorkflowAuditORM)
                .where(CmoWorkflowAuditORM.tenant_id == "tenant-cmo-prod-01", CmoWorkflowAuditORM.request_id == p_nf_req)
                .order_by(CmoWorkflowAuditORM.id)
            ).all()
        ]
    assert len(audit_before_patch) >= 2

    r_p_dup = client.patch(f"/cmo/workflows/{p_nf_req}", headers={"Authorization": f"Bearer {p_tok2}", "If-Match": '"2"', "Idempotency-Key": "idem-p-2", "X-Tenant-Id": "tenant-cmo-prod-01"}, json={"status": "APPROVED", "approval": {"request_id": p_nf_req, "decision": "APPROVED", "reviewer": "tester", "decision_notes": "dup", "decided_at": now_iso}, "updated_at": now_iso})
    assert r_p_dup.status_code == 401 and "DENY:REPLAY" in r_p_dup.text
    r_after_patch = client.get(f"/cmo/workflows/{p_nf_req}", headers={"Authorization": f"Bearer {_mint(priv, kid, policy_reference='masterdb.cmo.workflows.read@v1')}", "X-Tenant-Id": "tenant-cmo-prod-01"})
    assert r_after_patch.status_code == 200 and r_after_patch.json() == r_before_patch.json()
    with Session(client.app.state.cmo_service.engine) as db:
        audit_after_patch = [
            (r.id, r.action, r.version, r.details_json)
            for r in db.scalars(
                select(CmoWorkflowAuditORM)
                .where(CmoWorkflowAuditORM.tenant_id == "tenant-cmo-prod-01", CmoWorkflowAuditORM.request_id == p_nf_req)
                .order_by(CmoWorkflowAuditORM.id)
            ).all()
        ]
    assert audit_after_patch == audit_before_patch

    r_p_fresh = client.patch(f"/cmo/workflows/{p_nf_req}", headers={"Authorization": f"Bearer {p_tok_fresh}", "If-Match": '"2"', "Idempotency-Key": "idem-p-3", "X-Tenant-Id": "tenant-cmo-prod-01"}, json={"status": "APPROVED", "approval": {"request_id": p_nf_req, "decision": "APPROVED", "reviewer": "tester", "decision_notes": "fresh", "decided_at": now_iso}, "updated_at": now_iso})
    assert r_p_fresh.status_code == 200 and r_p_fresh.json()["version"] == 3 and r_p_fresh.json()["record"]["status"] == "APPROVED"

    # 3. Raw request_id validation (leading/trailing/internal whitespace & disallowed chars) -> 422 without normalization or mutation
    for bad_rid in (" REQ-LEAD", "REQ-TRAIL ", "bad id with spaces", "REQ$BAD!", "REQ;DROP"):
        bad_rid_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1")
        assert client.post("/cmo/workflows", headers={"Authorization": f"Bearer {bad_rid_tok}", "Idempotency-Key": f"idem-bad-{uuid.uuid4().hex[:6]}", "X-Tenant-Id": "tenant-cmo-prod-01"}, json={**payload, "record": {**payload["record"], "request_id": bad_rid, "request": {**payload["record"]["request"], "request_id": bad_rid}}}).status_code == 422
        bad_patch_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1")
        assert client.patch(f"/cmo/workflows/{bad_rid}", headers={"Authorization": f"Bearer {bad_patch_tok}", "If-Match": '"1"', "Idempotency-Key": f"idem-bad-p-{uuid.uuid4().hex[:6]}", "X-Tenant-Id": "tenant-cmo-prod-01"}, json={"status": "APPROVED", "updated_at": now_iso}).status_code == 422
        bad_get_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
        assert client.get(f"/cmo/workflows/{bad_rid}", headers={"Authorization": f"Bearer {bad_get_tok}", "X-Tenant-Id": "tenant-cmo-prod-01"}).status_code == 422
    bad_path_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    assert client.get(f"/cmo/workflows/{'a' * 129}", headers={"Authorization": f"Bearer {bad_path_tok}", "X-Tenant-Id": "tenant-cmo-prod-01"}).status_code == 422
    bad_long_patch_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.write@v1")
    assert client.patch(f"/cmo/workflows/{'a' * 129}", headers={"Authorization": f"Bearer {bad_long_patch_tok}", "If-Match": '"1"', "Idempotency-Key": "idem-bad-p", "X-Tenant-Id": "tenant-cmo-prod-01"}, json={"status": "APPROVED", "updated_at": now_iso}).status_code == 422

    # 4. Pravah topic/entity_type restrictions, unset allowlists, & repeated sub (no second event/ledger entry; fresh token succeeds)
    e_tok1 = _mint(priv, kid, policy_reference="masterdb.pravah.events.write@v1", sub="Sub-Pravah-1")
    e_tok2 = _mint(priv, kid, policy_reference="masterdb.pravah.events.write@v1", sub="sub-pravah-1")
    e_tok_fresh = _mint(priv, kid, policy_reference="masterdb.pravah.events.write@v1", sub="Sub-Pravah-Fresh")
    bad_entity_tok = _mint(priv, kid, policy_reference="masterdb.pravah.events.write@v1")
    assert client.post("/pravah/events", headers={"Authorization": f"Bearer {bad_entity_tok}"}, json={"event_id": "e-bad-e", "topic": "cmo.workflow", "event_type": "INGESTION_REQUESTED", "entity_type": "package", "entity_id": "REQ-SECB-01", "producer": "x", "target_status": "INGESTED", "payload": {}, "correlation_id": "TRC-1", "idempotency_key": "idem-e-bad-e"}).status_code == 403
    bad_topic_tok = _mint(priv, kid, policy_reference="masterdb.pravah.events.write@v1")
    r_bad_t = client.post("/pravah/events", headers={"Authorization": f"Bearer {bad_topic_tok}"}, json={"event_id": "e-bad-t", "topic": "audit.event", "event_type": "INGESTION_REQUESTED", "entity_type": "dataset", "entity_id": "REQ-SECB-01", "producer": "x", "target_status": "INGESTED", "payload": {}, "correlation_id": "TRC-1", "idempotency_key": "idem-e-bad-t"})
    assert r_bad_t.status_code == 403 and "DENY:PRAVAH_TOPIC_FORBIDDEN" in r_bad_t.text
    assert client.post("/pravah/events", headers={"Authorization": f"Bearer {e_tok1}"}, json={"event_id": f"e-{uuid.uuid4().hex[:6]}", "topic": "cmo.workflow", "event_type": "INGESTION_REQUESTED", "entity_type": "dataset", "entity_id": f"ent-{uuid.uuid4().hex[:6]}", "producer": "x", "target_status": "INGESTED", "payload": {}, "correlation_id": "TRC-1", "idempotency_key": f"idem-e-{uuid.uuid4().hex[:6]}"}).status_code == 201
    ledger_before_dup = client.get("/pravah/ledger", params={"limit": 1000}).json()
    dup_eid = f"e-dup-{uuid.uuid4().hex[:6]}"
    dup_ent = f"ent-dup-{uuid.uuid4().hex[:6]}"
    r_e_dup = client.post("/pravah/events", headers={"Authorization": f"Bearer {e_tok2}"}, json={"event_id": dup_eid, "topic": "cmo.workflow", "event_type": "INGESTION_REQUESTED", "entity_type": "dataset", "entity_id": dup_ent, "producer": "x", "target_status": "INGESTED", "payload": {}, "correlation_id": "TRC-1", "idempotency_key": f"idem-e-{uuid.uuid4().hex[:6]}"})
    assert r_e_dup.status_code == 401 and "DENY:REPLAY" in r_e_dup.text
    assert client.get(f"/pravah/events/{dup_eid}").status_code == 404
    ledger_after_dup = client.get("/pravah/ledger", params={"limit": 1000}).json()
    assert len(ledger_after_dup) == len(ledger_before_dup)
    assert all(entry["event"]["event_id"] != dup_eid for entry in ledger_after_dup)
    r_e_fresh = client.post("/pravah/events", headers={"Authorization": f"Bearer {e_tok_fresh}"}, json={"event_id": dup_eid, "topic": "cmo.workflow", "event_type": "INGESTION_REQUESTED", "entity_type": "dataset", "entity_id": dup_ent, "producer": "x", "target_status": "INGESTED", "payload": {}, "correlation_id": "TRC-1", "idempotency_key": f"idem-e-{uuid.uuid4().hex[:6]}"})
    assert r_e_fresh.status_code == 201
    assert client.get(f"/pravah/events/{dup_eid}").status_code == 200
    assert len(client.get("/pravah/ledger", params={"limit": 1000}).json()) == len(ledger_before_dup) + 1

    # 5. Unset Pravah allowlists fail closed & caller-table CMO_AGENT without env var returns 403 (A6)
    auth_svc._sarathi_registry._callers["bhiv.cmo.agent.prod.v1"].allowed_topics = []
    unset_p_tok = _mint(priv, kid, policy_reference="masterdb.pravah.events.write@v1")
    r_unset_p = client.post("/pravah/events", headers={"Authorization": f"Bearer {unset_p_tok}"}, json={"event_id": "e-unset", "topic": "cmo.workflow", "event_type": "INGESTION_REQUESTED", "entity_type": "dataset", "entity_id": "REQ-SECB-01", "producer": "x", "target_status": "INGESTED", "payload": {}, "correlation_id": "TRC-1", "idempotency_key": "idem-unset"})
    assert r_unset_p.status_code == 403 and "DENY:PRAVAH_SCOPE_NOT_CONFIGURED" in r_unset_p.text

    monkeypatch.delenv("AUTH_ENTITLED_APPS_BHIV_CMO_AGENT_PROD_V1", raising=False)
    assert client.get("/cmo/workflows", headers={"Authorization": f"Bearer {_mint(priv, kid, policy_reference='masterdb.cmo.workflows.read@v1')}", "X-Tenant-Id": "tenant-cmo-prod-01"}).status_code == 403

    # 6. Service identity without explicit AUTH_ALLOWED_TENANTS_<ID> returns 403
    monkeypatch.setenv("AUTH_ENTITLED_APPS_BHIV_CMO_AGENT_PROD_V1", "CMO_AGENT")
    monkeypatch.delenv("AUTH_ALLOWED_TENANTS_BHIV_CMO_AGENT_PROD_V1", raising=False)
    no_ten_tok = _mint(priv, kid, policy_reference="masterdb.cmo.workflows.read@v1")
    assert client.get("/cmo/workflows", headers={"Authorization": f"Bearer {no_ten_tok}"}).status_code == 403


def test_section_c_masterdb_hardening_checks(tmp_path, monkeypatch, caplog):
    priv, pub_x, kid = _new_ed()
    replay = SarathiReplayStore(database_url=f"sqlite:///{(tmp_path / 'replay_secc.db').as_posix()}")
    reg = SarathiCallerRegistry({"bhiv.cmo.agent.prod.v1": SarathiCallerPolicy(evaluator_id="bhiv.cmo.agent.prod.v1", allowed_policies=["masterdb.read@v1"], allowed_operations=["masterdb:read"])})
    svc = AuthService(secret_key="test-local-secret-only-not-prod-0123456789", sarathi_pinned_keys=json.dumps({kid: pub_x}), sarathi_issuer="https://sarathi.bhiv.internal/authority", sarathi_audience="masterdb", sarathi_registry=reg, sarathi_replay_store=replay)

    now = time.time()
    # Missing sarathi:trace_id or sarathi:execution_id rejected
    for omit_id in ("sarathi:trace_id", "sarathi:execution_id"):
        claims_id = {"iss": "https://sarathi.bhiv.internal/authority", "aud": "masterdb", "sub": "s1", "iat": int(now), "nbf": int(now), "exp": int(now) + 30, "jti": str(uuid.uuid4()), "sarathi:evaluator_id": "bhiv.cmo.agent.prod.v1", "sarathi:policy_reference": "masterdb.read@v1", "sarathi:verdict": "ALLOW", "sarathi:trace_id": "trc-1", "sarathi:execution_id": "exec-1"}
        del claims_id[omit_id]
        with pytest.raises(AuthTokenError):
            svc.decode_token(jwt.encode(claims_id, priv, algorithm="EdDSA", headers={"kid": kid}))

    # Valid token logs decision_sub in ALLOW:VERIFIED_SARATHI_IDENTITY
    good_tok = jwt.encode({"iss": "https://sarathi.bhiv.internal/authority", "aud": "masterdb", "sub": "sub-logged-123", "iat": int(now), "nbf": int(now), "exp": int(now) + 30, "jti": str(uuid.uuid4()), "sarathi:evaluator_id": "bhiv.cmo.agent.prod.v1", "sarathi:policy_reference": "masterdb.read@v1", "sarathi:verdict": "ALLOW", "sarathi:trace_id": "trc-1", "sarathi:execution_id": "exec-1"}, priv, algorithm="EdDSA", headers={"kid": kid})
    with caplog.at_level("INFO"):
        svc.decode_token(good_tok, now=now)
    assert any("ALLOW:VERIFIED_SARATHI_IDENTITY" in r.message and '"decision_sub": "sub-logged-123"' in r.message for r in caplog.records)
    for bad_exec in ("bad exec", "x" * 129):
        tok = jwt.encode({"iss": "https://sarathi.bhiv.internal/authority", "aud": "masterdb", "sub": "s1", "iat": int(now), "nbf": int(now), "exp": int(now) + 30, "jti": str(uuid.uuid4()), "sarathi:evaluator_id": "bhiv.cmo.agent.prod.v1", "sarathi:policy_reference": "masterdb.read@v1", "sarathi:verdict": "ALLOW", "sarathi:trace_id": "trc-1", "sarathi:execution_id": bad_exec}, priv, algorithm="EdDSA", headers={"kid": kid})
        with pytest.raises(AuthTokenError, match="sarathi:execution_id"):
            svc.decode_token(tok)

    # Missing exp / nbf / iat and premature nbf
    for omit in ("exp", "nbf", "iat"):
        claims = {"iss": "https://sarathi.bhiv.internal/authority", "aud": "masterdb", "sub": "s1", "iat": int(now), "nbf": int(now), "exp": int(now) + 30, "jti": str(uuid.uuid4()), "sarathi:evaluator_id": "bhiv.cmo.agent.prod.v1", "sarathi:policy_reference": "masterdb.read@v1", "sarathi:verdict": "ALLOW", "sarathi:trace_id": "trc-1", "sarathi:execution_id": "exec-1"}
        del claims[omit]
        with pytest.raises(AuthTokenError):
            svc.decode_token(jwt.encode(claims, priv, algorithm="EdDSA", headers={"kid": kid}))

    premature = jwt.encode({"iss": "https://sarathi.bhiv.internal/authority", "aud": "masterdb", "sub": "s1", "iat": int(now) + 60, "nbf": int(now) + 60, "exp": int(now) + 90, "jti": str(uuid.uuid4()), "sarathi:evaluator_id": "bhiv.cmo.agent.prod.v1", "sarathi:policy_reference": "masterdb.read@v1", "sarathi:verdict": "ALLOW", "sarathi:trace_id": "trc-1", "sarathi:execution_id": "exec-1"}, priv, algorithm="EdDSA", headers={"kid": kid})
    with pytest.raises(AuthTokenError, match="(?i)not yet valid"):
        svc.decode_token(premature, now=now)

    # Production mode rejects non-prod issuer and throwaway kid
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_JWT_SECRET", "prod-test-secret-0123456789abcdef")
    monkeypatch.setenv("JWT_ALGORITHM", "EdDSA")
    monkeypatch.setenv("MASTERDB_DATABASE_URL", "postgresql://u:p@localhost:5432/db")
    with pytest.raises(RuntimeError, match="Non-production Sarathi issuer"):
        AuthService(sarathi_pinned_keys=json.dumps({kid: pub_x}), sarathi_issuer="https://sarathi.nonprod.invalid/authority", sarathi_replay_store=replay)
    with pytest.raises(RuntimeError, match="throwaway Sarathi kid"):
        AuthService(sarathi_pinned_keys=json.dumps({"619dc8d117f5b6ceb94dd92594e17cb613e0f2a505bde77b53e0f5ca47c6f47c": "iwl2enov53bFAt2nanR7UoKgi-vvXeKf9nOuR80qmTU"}), sarathi_issuer="https://sarathi.bhiv.internal/authority", sarathi_replay_store=replay)
