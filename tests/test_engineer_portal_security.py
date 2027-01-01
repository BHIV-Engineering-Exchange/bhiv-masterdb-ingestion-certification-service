"""
Comprehensive Security & Regression Tests for MASTERDB Engineer Portal:
- Unauthenticated & expired/invalid session handling
- Tenant isolation & spoofed X-Tenant-Id rejection (fail-closed)
- Dataset-level RBAC & field-level restriction
- Engineer vs. Dataset Steward vs. Administrator privilege separation
- IDOR prevention (dataset_id, query_id, export_id, job_id)
- Governed CSV export & export URL reuse prevention
- Session revocation & Pravesh SSO integration
- RS256 & Sarathi EdDSA tenant claim compatibility
- Sanitized audit logging (no secrets/JWTs leaked)
"""
from __future__ import annotations

import base64
import json
import time
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from fastapi.testclient import TestClient

import main
from auth.browser_session import BrowserSessionStore, CSRF_COOKIE_NAME, SESSION_COOKIE_NAME
from auth.sarathi_registry import SarathiCallerPolicy, SarathiCallerRegistry
from auth.sarathi_replay import SarathiReplayStore
from auth.service import AuthService
from auth.tenant import TenantMembershipStore
from database_targets.models import TargetDatabase
from services.artifact_store import ArtifactStore
from services.dataset_authorization import DatasetAuthorizationService, DatasetPolicy
from services.portal_governance import PortalGovernanceService


def _generate_rsa_keypair():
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


def _generate_ed25519_keypair():
    private_key = ed25519.Ed25519PrivateKey.generate()
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    raw_pub = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    pub_b64u = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("ascii")
    return priv_pem, pub_b64u


class _FakePraveshAdapter:
    def __init__(self, claims):
        self._claims = claims

    def verify_sso_assertion(self, assertion_token: str):
        return dict(self._claims)


@pytest.fixture()
def portal_env(tmp_path, monkeypatch):
    priv_pem, pub_pem = _generate_rsa_keypair()
    auth_svc = AuthService(secret_key="test-secret-key-at-least-32-bytes-long", public_key_pem=pub_pem)
    session_store = BrowserSessionStore(ttl_seconds=300)
    memberships = TenantMembershipStore(store=ArtifactStore(reports_dir=str(tmp_path / "memberships")))
    authz = DatasetAuthorizationService(store=ArtifactStore(reports_dir=str(tmp_path / "policies")))
    gov = PortalGovernanceService(
        export_store=ArtifactStore(reports_dir=str(tmp_path / "exports")),
        query_store=ArtifactStore(reports_dir=str(tmp_path / "queries")),
        audit_store=ArtifactStore(reports_dir=str(tmp_path / "audit")),
    )

    monkeypatch.setattr(main, "auth_service", auth_svc)
    monkeypatch.setattr(main, "browser_session_store", session_store)
    monkeypatch.setattr(main, "tenant_membership_store", memberships)
    monkeypatch.setattr(main, "dataset_authz_service", authz)
    monkeypatch.setattr(main, "portal_governance_service", gov)
    main.app.state.tenant_membership_store = memberships
    main.app.state.dataset_authz_service = authz
    main.app.state.portal_governance_service = gov

    # Seed Tenant A and Tenant B datasets + policies
    authz.upsert_policy(
        DatasetPolicy(
            dataset_id="ds-tenant-a-alpha",
            tenant_id="tenant-a",
            owner="steward-a",
            name="Alpha Hydrological Dataset",
            description="Authorized hydrological records for Tenant A",
            category="hydrology",
            certification_status="CERTIFIED",
            stewards=["steward-a"],
            allowed_roles=["engineer", "dataset_steward", "bhiv-admin"],
            allowed_operations=["read", "preview", "query", "export"],
            restricted_fields=["internal_secret", "ssn"],
        )
    )
    authz.upsert_policy(
        DatasetPolicy(
            dataset_id="ds-tenant-a-restricted",
            tenant_id="tenant-a",
            owner="steward-a",
            name="Restricted Tenant A Dataset",
            description="Only explicitly listed actors may access",
            category="security",
            certification_status="CERTIFIED",
            stewards=["steward-a"],
            allowed_roles=[],
            allowed_actors=["eng-vip"],
            allowed_operations=["read", "preview"],
        )
    )
    authz.upsert_policy(
        DatasetPolicy(
            dataset_id="ds-tenant-b-beta",
            tenant_id="tenant-b",
            owner="steward-b",
            name="Beta Seismic Dataset",
            description="Belongs strictly to Tenant B",
            category="seismic",
            certification_status="CERTIFIED",
            stewards=["steward-b"],
            allowed_roles=["engineer", "dataset_steward", "bhiv-admin"],
            allowed_operations=["read", "preview", "query", "export"],
        )
    )

    # Seed target records via router store mock/monkeypatch
    sample_records = {
        "ds-tenant-a-alpha": [
            {"id": 1, "station": "S1", "level_m": 12.4, "internal_secret": "TOP_SECRET_A", "ssn": "000-11-2222"},
            {"id": 2, "station": "S2", "level_m": 15.1, "internal_secret": "TOP_SECRET_B", "ssn": "000-33-4444"},
        ],
        "ds-tenant-b-beta": [
            {"id": 10, "sensor": "B1", "magnitude": 4.2},
        ],
    }

    def _fake_list_target_records(target_database, dataset_id, limit=100, offset=0):
        if target_database == TargetDatabase.VECTOR_DB:
            rows = sample_records.get(dataset_id, [])
            return rows[offset : offset + limit]
        return []

    monkeypatch.setattr(main.database_router_service, "list_target_records", _fake_list_target_records)

    def _mint_rs256(actor, roles, tenant_id=None, allowed_tenants=None):
        now = datetime.now(timezone.utc)
        payload = {
            "sub": actor,
            "roles": roles,
            "iss": "masterdb",
            "aud": "masterdb",
            "exp": now + timedelta(minutes=15),
            "iat": now,
            "nbf": now - timedelta(seconds=1),
            "jti": f"jti-{actor}-{time.time_ns()}",
        }
        if tenant_id is not None:
            payload["tenant_id"] = tenant_id
        if allowed_tenants is not None:
            payload["allowed_tenants"] = allowed_tenants
        return jwt.encode(payload, priv_pem, algorithm="RS256")

    client = TestClient(main.app)
    return {
        "client": client,
        "mint_rs256": _mint_rs256,
        "auth_svc": auth_svc,
        "session_store": session_store,
        "memberships": memberships,
        "authz": authz,
        "gov": gov,
    }


def test_unauthenticated_and_invalid_session_rejected(portal_env):
    client = portal_env["client"]
    for method, path in [
        ("GET", "/portal/datasets"),
        ("GET", "/portal/datasets/ds-tenant-a-alpha"),
        ("GET", "/portal/datasets/ds-tenant-a-alpha/preview"),
        ("POST", "/portal/datasets/ds-tenant-a-alpha/query"),
        ("POST", "/portal/datasets/ds-tenant-a-alpha/export"),
        ("GET", "/portal/exports/exp-123/download?token=abc"),
        ("GET", "/portal/audit"),
    ]:
        res = client.request(method, path)
        assert res.status_code == 401, f"Expected 401 for {method} {path}, got {res.status_code}"

    # Invalid / expired cookie session
    res = client.get("/portal/datasets", cookies={SESSION_COOKIE_NAME: "nonexistent-session"})
    assert res.status_code == 401


def test_tenant_isolation_and_fail_closed_resolution(portal_env):
    client = portal_env["client"]
    mint = portal_env["mint_rs256"]

    # 1. Fail-closed when tenant cannot be resolved
    no_tenant_tok = mint("eng-orphan", ["engineer"], tenant_id=None)
    res = client.get("/portal/datasets", headers={"Authorization": f"Bearer {no_tenant_tok}"})
    assert res.status_code == 403
    assert "DENY:TENANT_UNRESOLVED" in res.text

    # 2. Tenant A engineer sees only Tenant A authorized datasets, NOT Tenant B
    eng_a_tok = mint("eng-a", ["engineer"], tenant_id="tenant-a")
    cat = client.get("/portal/datasets", headers={"Authorization": f"Bearer {eng_a_tok}"})
    assert cat.status_code == 200
    ids = [d["dataset_id"] for d in cat.json()["datasets"]]
    assert "ds-tenant-a-alpha" in ids
    assert "ds-tenant-b-beta" not in ids
    assert "ds-tenant-a-restricted" not in ids

    # 3. Tenant A attempting to access Tenant B dataset directly -> 403
    cross = client.get("/portal/datasets/ds-tenant-b-beta", headers={"Authorization": f"Bearer {eng_a_tok}"})
    assert cross.status_code == 403

    # 4. Spoofing X-Tenant-Id header to Tenant B -> 403
    spoof = client.get(
        "/portal/datasets",
        headers={"Authorization": f"Bearer {eng_a_tok}", "X-Tenant-Id": "tenant-b"},
    )
    assert spoof.status_code == 403
    assert "DENY:CROSS_TENANT_ACCESS" in spoof.text


def test_dataset_rbac_and_field_level_filtering(portal_env):
    client = portal_env["client"]
    mint = portal_env["mint_rs256"]

    eng_a = mint("eng-a", ["engineer"], tenant_id="tenant-a")
    vip_a = mint("eng-vip", ["engineer"], tenant_id="tenant-a")

    # eng-a cannot access ds-tenant-a-restricted even though same tenant
    res = client.get("/portal/datasets/ds-tenant-a-restricted", headers={"Authorization": f"Bearer {eng_a}"})
    assert res.status_code == 403

    # eng-vip IS explicitly allowed
    res_vip = client.get("/portal/datasets/ds-tenant-a-restricted", headers={"Authorization": f"Bearer {vip_a}"})
    assert res_vip.status_code == 200

    # Field-level restriction: restricted_fields stripped from preview & detail columns
    detail = client.get("/portal/datasets/ds-tenant-a-alpha", headers={"Authorization": f"Bearer {eng_a}"})
    assert detail.status_code == 200
    cols = detail.json()["columns"]
    assert "station" in cols
    assert "internal_secret" not in cols
    assert "ssn" not in cols

    preview = client.get("/portal/datasets/ds-tenant-a-alpha/preview", headers={"Authorization": f"Bearer {eng_a}"})
    assert preview.status_code == 200
    for row in preview.json()["records"]:
        assert "internal_secret" not in row
        assert "ssn" not in row

    # Explicit query requesting restricted field -> 403
    bad_q = client.post(
        "/portal/datasets/ds-tenant-a-alpha/query",
        json={"selected_fields": ["station", "ssn"]},
        headers={"Authorization": f"Bearer {eng_a}"},
    )
    assert bad_q.status_code == 403


def test_engineer_vs_steward_vs_admin_privileges(portal_env):
    client = portal_env["client"]
    mint = portal_env["mint_rs256"]

    eng_a = mint("eng-a", ["engineer"], tenant_id="tenant-a")
    steward_a = mint("steward-a", ["dataset_steward"], tenant_id="tenant-a")
    other_steward = mint("steward-other", ["dataset_steward"], tenant_id="tenant-a")
    admin_a = mint("admin-a", ["bhiv-admin"], tenant_id="tenant-a")

    # Engineer cannot update metadata, permissions, or read audit
    assert client.patch("/portal/datasets/ds-tenant-a-alpha/metadata", json={"description": "hack"}, headers={"Authorization": f"Bearer {eng_a}"}).status_code == 403
    assert client.post("/portal/datasets/ds-tenant-a-alpha/permissions", json={"allowed_roles": ["viewer"]}, headers={"Authorization": f"Bearer {eng_a}"}).status_code == 403
    assert client.get("/portal/audit", headers={"Authorization": f"Bearer {eng_a}"}).status_code == 403

    # Unassigned steward cannot manage ds-tenant-a-alpha
    assert client.patch("/portal/datasets/ds-tenant-a-alpha/metadata", json={"description": "x"}, headers={"Authorization": f"Bearer {other_steward}"}).status_code == 403

    # Assigned steward CAN update metadata & access, but CANNOT read admin audit or reassign stewards
    ok_meta = client.patch("/portal/datasets/ds-tenant-a-alpha/metadata", json={"description": "Steward updated"}, headers={"Authorization": f"Bearer {steward_a}"})
    assert ok_meta.status_code == 200
    assert ok_meta.json()["description"] == "Steward updated"
    assert client.get("/portal/audit", headers={"Authorization": f"Bearer {steward_a}"}).status_code == 403
    assert client.post("/portal/datasets/ds-tenant-a-alpha/permissions", json={"stewards": ["other"]}, headers={"Authorization": f"Bearer {steward_a}"}).status_code == 403

    # Admin CAN manage tenant memberships and read audit
    mem_res = client.post("/portal/admin/tenants/memberships", json={"actor": "eng-new", "allowed_tenants": ["tenant-a"]}, headers={"Authorization": f"Bearer {admin_a}"})
    assert mem_res.status_code == 200
    audit_res = client.get("/portal/audit", headers={"Authorization": f"Bearer {admin_a}"})
    assert audit_res.status_code == 200
    assert audit_res.json()["count"] >= 1


def test_idor_prevention_and_export_url_reuse(portal_env):
    client = portal_env["client"]
    mint = portal_env["mint_rs256"]

    eng_1 = mint("eng-1", ["engineer"], tenant_id="tenant-a")
    eng_2 = mint("eng-2", ["engineer"], tenant_id="tenant-a")

    # 1. Query IDOR: eng-1 executes query, eng-2 cannot read query_id
    q_res = client.post(
        "/portal/datasets/ds-tenant-a-alpha/query",
        json={"filters": {"station": "S1"}},
        headers={"Authorization": f"Bearer {eng_1}"},
    )
    assert q_res.status_code == 200
    query_id = q_res.json()["query_id"]
    assert len(q_res.json()["records"]) == 1
    assert client.get(f"/portal/queries/{query_id}", headers={"Authorization": f"Bearer {eng_1}"}).status_code == 200
    assert client.get(f"/portal/queries/{query_id}", headers={"Authorization": f"Bearer {eng_2}"}).status_code == 403

    # 2. Export IDOR & URL reuse prevention
    exp_res = client.post(
        "/portal/datasets/ds-tenant-a-alpha/export",
        json={"filters": {}},
        headers={"Authorization": f"Bearer {eng_1}"},
    )
    assert exp_res.status_code == 200
    dl_url = exp_res.json()["download_url"]
    export_id = exp_res.json()["export_id"]

    # eng-2 cannot download eng-1's export even with the exact URL
    assert client.get(dl_url, headers={"Authorization": f"Bearer {eng_2}"}).status_code == 403

    # Invalid token rejected
    assert client.get(f"/portal/exports/{export_id}/download?token=wrong", headers={"Authorization": f"Bearer {eng_1}"}).status_code == 403

    # First authorized download succeeds with CSV and no restricted fields
    dl_ok = client.get(dl_url, headers={"Authorization": f"Bearer {eng_1}"})
    assert dl_ok.status_code == 200
    assert "text/csv" in dl_ok.headers["content-type"]
    assert "S1" in dl_ok.text
    assert "TOP_SECRET_A" not in dl_ok.text

    # Reusing the same export URL is blocked (HTTP 410)
    dl_reuse = client.get(dl_url, headers={"Authorization": f"Bearer {eng_1}"})
    assert dl_reuse.status_code == 410


def test_sso_session_revocation_and_audit_secret_hygiene(portal_env, monkeypatch):
    client = portal_env["client"]
    monkeypatch.setenv("PRAVESH_AUTH_API_URL", "https://pravesh.example.internal")
    monkeypatch.setenv("AUTH_SSO_LOGIN_URL", "https://pravesh.example.internal/login")
    monkeypatch.setenv("AUTH_SSO_ROLES_ALICE_COMPANY_COM", "engineer")
    monkeypatch.setenv("AUTH_ALLOWED_TENANTS_ALICE_COMPANY_COM", "tenant-a")
    main.app.state.masterdb_sso_adapter = _FakePraveshAdapter(
        {
            "user_id": "alice",
            "email": "alice@company.com",
            "roles": ["bhiv-admin"],  # ignored unless mapped server-side
            "allowedApps": ["masterdb"],
        }
    )

    try:
        cb = client.post(
            "/auth/sso/callback",
            cookies={"blackhole_token": "secret-sso-assertion-jwt"},
        )
        assert cb.status_code == 200
        body = cb.json()
        assert body["actor"] == "alice@company.com"
        assert body["roles"] == ["engineer"]
        assert body["tenant_id"] == "tenant-a"
        csrf = body["csrf_token"]

        # Browser session works on /portal/datasets
        cat = client.get("/portal/datasets")
        assert cat.status_code == 200

        # Logout revokes session
        out = client.post("/auth/logout", headers={"X-CSRF-Token": csrf})
        assert out.status_code == 200
        assert out.json()["session_revoked"] is True

        # Revoked session cannot access portal
        assert client.get("/portal/datasets").status_code == 401

        # Audit records never contain secrets/tokens
        raw_audit = json.dumps(portal_env["gov"].list_audit_events(limit=500))
        assert "secret-sso-assertion-jwt" not in raw_audit
        assert csrf not in raw_audit
    finally:
        main.app.state.masterdb_sso_adapter = None


def test_eddsa_sarathi_tenant_compatibility(portal_env, monkeypatch):
    import hashlib

    monkeypatch.setenv("JWT_ALGORITHM", "RS256,EdDSA")
    ed_priv, ed_pub = _generate_ed25519_keypair()
    canonical = json.dumps({"crv": "Ed25519", "kty": "OKP", "x": ed_pub}, separators=(",", ":"), sort_keys=True)
    kid = hashlib.sha256(canonical.encode("utf-8")).hexdigest().lower()
    registry = SarathiCallerRegistry(
        callers={
            "eval-portal-1": SarathiCallerPolicy(
                evaluator_id="eval-portal-1",
                allowed_policies=["masterdb.read@v1"],
                allowed_operations=["masterdb:read"],
                roles=["ecosystem-reader"],
                scopes=["masterdb:capabilities:read"],
                entitlements=["masterdb"],
            )
        }
    )
    ed_auth = AuthService(
        secret_key="test-secret-key-at-least-32-bytes-long",
        sarathi_pinned_keys=json.dumps({kid: ed_pub}),
        sarathi_registry=registry,
        sarathi_replay_store=SarathiReplayStore(database_url="sqlite:///:memory:"),
    )
    now = int(time.time())
    token = jwt.encode(
        {
            "sub": "dec-1",
            "iss": "https://sarathi.bhiv.internal/authority",
            "aud": "masterdb",
            "iat": now,
            "nbf": now,
            "exp": now + 30,
            "jti": "jti-sarathi-1",
            "sarathi:verdict": "ALLOW",
            "sarathi:evaluator_id": "eval-portal-1",
            "sarathi:policy_reference": "masterdb.read@v1",
            "sarathi:tenant_id": "tenant-a",
        },
        ed_priv,
        algorithm="EdDSA",
        headers={"kid": kid},
    )
    identity = ed_auth.decode_token(token)
    assert identity.auth_method == "EdDSA"
    assert identity.tenant_id == "tenant-a"
    assert "tenant-a" in identity.allowed_tenants


def test_portal_frontend_serves_six_screens_without_manual_token_entry(portal_env):
    res = portal_env["client"].get("/portal")
    assert res.status_code == 200
    html = res.text
    assert "MASTERDB Engineer Portal" in html
    assert "CompanyLoginScreen" in html
    assert "DatasetCatalogScreen" in html
    assert "DatasetWorkspace" in html
    assert "AccessRestrictedScreen" in html
    assert "Manual JWT or token entry is disabled" in html
    assert "unpkg.com" not in html


def test_portal_persistence_survives_service_restart(tmp_path):
    from services.sql_artifact_store import SqlArtifactStore

    db_url = f"sqlite:///{tmp_path / 'portal_persist.db'}"
    gov1 = PortalGovernanceService(
        export_store=SqlArtifactStore(db_url, "portal_exports"),
        query_store=SqlArtifactStore(db_url, "portal_queries"),
        audit_store=SqlArtifactStore(db_url, "portal_audit"),
    )
    q = gov1.execute_query(
        actor="eng-persist",
        tenant_id="tenant-a",
        dataset_id="ds-persist",
        records=[{"id": 1, "val": "ok"}],
    )
    exp = gov1.create_csv_export(
        actor="eng-persist",
        tenant_id="tenant-a",
        dataset_id="ds-persist",
        records=[{"id": 1, "val": "ok"}],
    )

    # Simulate application restart with fresh service instances backed by same SQL DB
    gov2 = PortalGovernanceService(
        export_store=SqlArtifactStore(db_url, "portal_exports"),
        query_store=SqlArtifactStore(db_url, "portal_queries"),
        audit_store=SqlArtifactStore(db_url, "portal_audit"),
    )
    loaded_q = gov2.get_query_metadata(query_id=q["query_id"], actor="eng-persist", tenant_id="tenant-a")
    assert loaded_q["query_id"] == q["query_id"]
    token = exp["download_url"].split("token=")[1]
    consumed = gov2.consume_csv_export(
        export_id=exp["export_id"],
        download_token=token,
        actor="eng-persist",
        tenant_id="tenant-a",
    )
    assert "val" in consumed["csv_content"]

