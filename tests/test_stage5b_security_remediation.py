"""
Stage 5B Security & Version Remediation Regression Tests.

Covers:
1. Production synthetic retrieval hard-deny (env flag, [DEMO] prefix, CMO FILE_FIXTURE, readiness bypass).
2. Hash-based grant-token storage, one-time token delivery, exception sanitization,
   path-token rejection on /access/{request_id}, removal of request_id-only retrieval,
   and cross-checking access_token + request_id binding.
3. Capability version authorization when capability_version is omitted or mismatched.
4. Dataset-version propagation into provenance and version-scoped SQL target record checks.
"""
import hashlib
import json
import pytest
from fastapi.testclient import TestClient

import main
from models import (
    Capability,
    CapabilityAccessRequest,
    CapabilityRetrieveRequest,
    CapabilityStatus,
    PackageStatus,
)
from services.artifact_store import ArtifactStore
from services.capability_registry_service import (
    CapabilityAccessDeniedError,
    CapabilityDataUnavailableError,
    CapabilityRegistryService,
    GrantPersistenceError,
    _grant_token_storage_key,
    _hash_grant_token,
    _sanitize_grant_error,
)
from services.crypto_audit_emitter import CryptoAuditEmitter
from services.dataset_retrieval_service import DatasetRetrievalService
from services.knowledge_object_service import KnowledgeObjectService
from services.package_registry_service import PackageRegistryService
from services.retrieval_readiness_service import RetrievalReadinessService
from services.sql_artifact_store import SqlArtifactStore
from tests.test_identity_fixtures import get_test_token


def _make_service(tmp_path, *, sql_store=None, grant_store=None):
    pkg_reg = PackageRegistryService(store_dir=str(tmp_path / "pkg"))
    ko_svc = KnowledgeObjectService(registry=pkg_reg, store_dir=str(tmp_path / "ko"))
    rr_svc = RetrievalReadinessService(
        registry=pkg_reg,
        knowledge_object_service=ko_svc,
        store_dir=str(tmp_path / "rr"),
    )
    ret_svc = DatasetRetrievalService(
        registry=pkg_reg,
        knowledge_object_service=ko_svc,
        retrieval_readiness_service=rr_svc,
    )
    audit = CryptoAuditEmitter(store=ArtifactStore(reports_dir=str(tmp_path / "audit")))
    g_store = grant_store or ArtifactStore(reports_dir=str(tmp_path / "grants"))
    svc = CapabilityRegistryService(
        store_dir=str(tmp_path / "caps"),
        package_registry=pkg_reg,
        retrieval_service=ret_svc,
        audit_emitter=audit,
        grant_store=g_store,
        sql_store=sql_store,
        actor_application_entitlements={"svc-actor": ["svc-app"]},
    )
    return svc, pkg_reg, audit, g_store


def _register_cap(svc, cap_id, dataset_id, *, name="Production Feed", domain="maritime", version="1.0.0", purpose="maritime_analytics"):
    return svc.register_capability(
        Capability(
            capability_id=cap_id,
            capability_name=name,
            description="Stage 5B regression test capability.",
            dataset_id=dataset_id,
            capability_version=version,
            contract_version="1.0.0",
            domain=domain,
            schema_version="v1.0",
            status=CapabilityStatus.ACTIVE,
            required_purpose=purpose,
            authorization_requirements={
                "required_roles": ["ecosystem-reader"],
                "allowed_consumers": ["svc-app"],
            },
        )
    )


# ---------------------------------------------------------------------------
# Workstream 1 — Production synthetic-data restrictions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("env_value", ["production", "prod"])
def test_production_blocks_synthetic_env_flag_and_demo_fixture(tmp_path, monkeypatch, env_value):
    monkeypatch.setenv("ENVIRONMENT", env_value)
    monkeypatch.setenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", "true")
    svc, _, _, _ = _make_service(tmp_path)

    # 1. Explicit env flag cannot enable synthetic retrieval in production
    _register_cap(svc, "cap-prod-real", "ds-prod-real-01")
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-prod-real",
            purpose="maritime_analytics",
        ),
    )
    with pytest.raises(CapabilityDataUnavailableError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-prod-real",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
            ),
        )

    # 2. [DEMO] capability names cannot bypass production restrictions
    _register_cap(svc, "cap-prod-demo", "ds-prod-demo-01", name="[DEMO] Fake Maritime Feed")
    demo_grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-prod-demo",
            purpose="maritime_analytics",
        ),
    )
    with pytest.raises(CapabilityDataUnavailableError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-prod-demo",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=demo_grant.access_token,
            ),
        )


def test_production_and_default_nonprod_block_cmo_file_fixture(tmp_path, monkeypatch):
    svc, _, _, _ = _make_service(tmp_path)
    _register_cap(
        svc,
        "cap-cmo-5b",
        "ds-cmo-5b-01",
        name="CMO Marketing Feed",
        domain="marketing",
        purpose="marketing_intelligence",
    )
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-cmo-5b",
            purpose="marketing_intelligence",
        ),
    )

    # Production with MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL=true still blocks FILE_FIXTURE
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", "true")
    with pytest.raises(CapabilityDataUnavailableError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-cmo-5b",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
            ),
        )

    # Non-production without explicit opt-in also fails closed
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", raising=False)
    with pytest.raises(CapabilityDataUnavailableError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-cmo-5b",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
            ),
        )

    # Non-production with explicit opt-in preserves FILE_FIXTURE behavior
    monkeypatch.setenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", "true")
    resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-cmo-5b",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant.access_token,
        ),
    )
    assert resp.provenance["is_synthetic"] is True
    assert resp.provenance["data_mode"] == "FILE_FIXTURE"


def test_demo_metadata_does_not_bypass_readiness_check_in_production(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    svc, pkg_reg, _, _ = _make_service(tmp_path)
    cap = _register_cap(
        svc,
        "cap-demo-readiness",
        "ds-demo-readiness-01",
        name="[DEMO] Readiness Bypass Attempt",
    )
    pkg = pkg_reg.register(
        dataset_id=cap.dataset_id,
        dataset_version="1.0.0",
        schema_version="1.0",
        board="maritime",
        medium="api",
        language="json",
        owner="owner-a",
        actor="external-loader",
        reason="unready package",
    )
    assert pkg.status == PackageStatus.REGISTERED
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id=cap.capability_id,
            purpose="maritime_analytics",
        ),
    )
    with pytest.raises(CapabilityAccessDeniedError, match="NOT_RETRIEVABLE"):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id=cap.capability_id,
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
            ),
        )


# ---------------------------------------------------------------------------
# Workstream 2 — Grant token storage and exposure
# ---------------------------------------------------------------------------


def test_grant_store_persists_hash_only_never_raw_token(tmp_path):
    svc, _, _, g_store = _make_service(tmp_path)
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-mangrove-monitoring",
            purpose="environmental_monitoring",
        ),
    )
    raw_token = grant.access_token
    expected_hash = _hash_grant_token(raw_token)
    expected_key = _grant_token_storage_key(expected_hash)

    # One-time raw token is returned to caller on creation
    assert raw_token.startswith("grant-")

    # Raw token is NOT used as a storage key or stored in any persisted record
    assert g_store.load(raw_token) is None
    by_req = g_store.load(grant.request_id)
    by_hash = g_store.load(expected_key)
    assert by_req is not None and by_hash is not None
    assert by_req["token_hash"] == expected_hash
    assert by_hash["token_hash"] == expected_hash
    assert by_req["contract"]["access_token"] == "[REDACTED]"
    assert by_hash["contract"]["access_token"] == "[REDACTED]"
    assert raw_token not in json.dumps(by_req)
    assert raw_token not in json.dumps(by_hash)

    # In-memory cache does not key by raw token either
    assert raw_token not in svc._access_contracts
    assert expected_hash in svc._access_contracts

    # Token lookup & revocation continue to work via hash
    assert svc.get_access_contract(raw_token) is not None
    assert svc.revoke_access_contract(grant.request_id, actor="svc-actor", reason="cleanup") is True
    assert svc.get_access_contract(raw_token) is None


def test_grant_persistence_and_revocation_errors_sanitize_tokens(tmp_path, monkeypatch, caplog):
    svc, _, audit, g_store = _make_service(tmp_path)

    def _boom_save(key, value):
        if key.startswith("tok_"):
            raise RuntimeError(f"write failed for grant-secret1234567890 key={key}")
        return ArtifactStore.save(g_store, key, value)

    monkeypatch.setattr(g_store, "save", _boom_save)
    with pytest.raises(GrantPersistenceError) as exc_info:
        svc.request_access(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            request_data=CapabilityAccessRequest(
                application_id="svc-app",
                capability_id="cap-mangrove-monitoring",
                purpose="environmental_monitoring",
            ),
        )
    assert "grant-secret1234567890" not in str(exc_info.value)
    assert "[REDACTED_GRANT_TOKEN]" in str(exc_info.value)
    for entry in audit.get_chain():
        assert "grant-secret1234567890" not in json.dumps(entry.payload)

    # Restore normal save, issue grant, then simulate revocation save failure containing raw token
    monkeypatch.undo()
    valid_grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-mangrove-monitoring",
            purpose="environmental_monitoring",
        ),
    )

    def _boom_revoke(key, value):
        raise RuntimeError(f"revoke failed for {valid_grant.access_token} key={key}")

    monkeypatch.setattr(g_store, "save", _boom_revoke)
    with pytest.raises(RuntimeError) as rev_exc:
        svc.revoke_access_contract(valid_grant.request_id, actor="svc-actor", reason="test")
    assert valid_grant.access_token not in str(rev_exc.value)
    assert "[REDACTED_GRANT_TOKEN]" in str(rev_exc.value)

    assert "grant-abc999" not in _sanitize_grant_error("failed with grant-abc999")


def test_access_path_rejects_raw_token_without_echoing(caplog):
    """
    Verify /access/{request_id} rejects raw grant-* tokens without echoing them in
    API responses or application logs (`masterdb`, `masterdb.security`, `masterdb.audit`).

    Note: Client-side HTTPX (`TestClient`), Uvicorn, and reverse-proxy access logs may
    record raw request URLs. Never place bearer/grant tokens in URL paths; always use
    the approved Authorization header or request-body contract.
    """
    client = TestClient(main.app)
    token = get_test_token(actor="DATA_CONSUMER", roles=["ecosystem-reader"])
    headers = {"Authorization": f"Bearer {token}"}
    grant_res = client.post(
        "/access/request",
        json={
            "application_id": "DATA_CONSUMER",
            "capability_id": "cap-mangrove-monitoring",
            "purpose": "environmental_monitoring",
        },
        headers=headers,
    )
    assert grant_res.status_code == 200
    raw_grant_token = grant_res.json()["access_token"]

    caplog.clear()
    with caplog.at_level("INFO", logger="masterdb"):
        get_res = client.get(f"/access/{raw_grant_token}", headers=headers)
        assert get_res.status_code == 400
        assert raw_grant_token not in get_res.text
        assert get_res.json()["error"]["path"] == "/access/[REDACTED_GRANT_TOKEN]"

        del_res = client.delete(f"/access/{raw_grant_token}", headers=headers)
        assert del_res.status_code == 400
        assert raw_grant_token not in del_res.text
        assert del_res.json()["error"]["path"] == "/access/[REDACTED_GRANT_TOKEN]"

    app_records = [
        rec for rec in caplog.records
        if rec.name == "masterdb" or rec.name.startswith("masterdb.")
    ]
    assert app_records, "Expected application security and HTTP exception log records."
    app_messages = [rec.getMessage() for rec in app_records]
    assert any("SECURITY_DECISION" in msg and "/access/[REDACTED_GRANT_TOKEN]" in msg for msg in app_messages)
    assert any("HTTPException" in msg and "/access/[REDACTED_GRANT_TOKEN]" in msg for msg in app_messages)
    for msg in app_messages:
        assert raw_grant_token not in msg


def test_request_id_only_and_mismatched_pair_denied(tmp_path):
    svc, _, _, _ = _make_service(tmp_path)
    g1 = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-mangrove-monitoring",
            purpose="environmental_monitoring",
        ),
    )
    g2 = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-mangrove-monitoring",
            purpose="environmental_monitoring",
        ),
    )

    # request_id alone must NOT authorize retrieval
    with pytest.raises(CapabilityAccessDeniedError, match="request_id alone"):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-mangrove-monitoring",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                request_id=g1.request_id,
            ),
        )

    # Mismatched access_token + request_id must be denied
    with pytest.raises(CapabilityAccessDeniedError, match="does not match"):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-mangrove-monitoring",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=g1.access_token,
                request_id=g2.request_id,
            ),
        )

    # Matching access_token + request_id succeeds
    resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-mangrove-monitoring",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=g1.access_token,
            request_id=g1.request_id,
        ),
    )
    assert resp.request_id == g1.request_id
    assert resp.access_metadata["access_token"] == "[REDACTED]"


# ---------------------------------------------------------------------------
# Workstream 3 — Capability version authorization
# ---------------------------------------------------------------------------


def test_stale_grant_rejected_when_capability_version_omitted_after_bump(tmp_path, monkeypatch):
    monkeypatch.setenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", "true")
    svc, _, _, _ = _make_service(tmp_path)

    _register_cap(svc, "cap-bump", "ds-bump-01", version="1.0.0")
    grant_v1 = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-bump",
            purpose="maritime_analytics",
        ),
    )

    # Bump current capability to 2.0.0
    _register_cap(svc, "cap-bump", "ds-bump-01", version="2.0.0")

    # Omitted capability_version resolves 2.0.0, so stale 1.0.0 grant MUST be rejected
    with pytest.raises(CapabilityAccessDeniedError, match="1.0.0"):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-bump",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant_v1.access_token,
            ),
        )

    # Explicit 1.0.0 still works with v1 grant
    resp_v1 = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-bump",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant_v1.access_token,
            capability_version="1.0.0",
        ),
    )
    assert resp_v1.capability["version"] == "1.0.0"


# ---------------------------------------------------------------------------
# Workstream 4 — Dataset version provenance & SQL record version checks
# ---------------------------------------------------------------------------


def test_dataset_version_propagated_to_provenance_and_sql_mismatch_rejected(tmp_path):
    sql_store = SqlArtifactStore(f"sqlite:///{tmp_path / 'ver.db'}", store_name="caps")
    sql_store.persist_target_dataset(
        target_database="relational_db",
        dataset_id="ds-ver-sql",
        source_format="json",
        records=[{"id": 1, "version_tag": "v2"}],
        metadata={"dataset_version": "2.0.0"},
    )
    svc, pkg_reg, _, _ = _make_service(tmp_path, sql_store=sql_store)

    p1 = pkg_reg.register(
        dataset_id="ds-ver-sql",
        dataset_version="1.0.0",
        schema_version="1.0",
        board="maritime",
        medium="api",
        language="json",
        owner="owner-a",
        actor="test",
        reason="v1",
    )
    p1_obj = pkg_reg.get(p1.package_id)
    p1_obj.status = PackageStatus.CERTIFIED
    pkg_reg.store.save(p1.package_id, p1_obj.model_dump(mode="json"))

    p2 = pkg_reg.register(
        dataset_id="ds-ver-sql",
        dataset_version="2.0.0",
        schema_version="2.0",
        board="maritime",
        medium="api",
        language="json",
        owner="owner-a",
        actor="test",
        reason="v2",
    )
    p2_obj = pkg_reg.get(p2.package_id)
    p2_obj.status = PackageStatus.CERTIFIED
    pkg_reg.store.save(p2.package_id, p2_obj.model_dump(mode="json"))

    _register_cap(svc, "cap-ver-sql", "ds-ver-sql", version="1.0.0")
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-ver-sql",
            purpose="maritime_analytics",
        ),
    )

    # Matching version 2.0.0 succeeds with v2 provenance and v2 SQL rows
    ok_resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-ver-sql",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant.access_token,
            dataset_version="2.0.0",
        ),
    )
    assert ok_resp.provenance["dataset_version"] == "2.0.0"
    assert ok_resp.provenance["package_id"] == p2.package_id
    assert ok_resp.data["dataset_version"] == "2.0.0"
    if ok_resp.provenance.get("masterdb_lineage"):
        assert ok_resp.provenance["masterdb_lineage"].get("package_id") == p2.package_id

    # Requesting 1.0.0 MUST NOT return 2.0.0 SQL rows under 1.0.0 provenance
    with pytest.raises(CapabilityDataUnavailableError, match="do not match requested version"):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-ver-sql",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
                dataset_version="1.0.0",
            ),
        )

    # Unversioned SQL rows MUST NOT satisfy an explicit dataset_version request
    sql_store.persist_target_dataset(
        target_database="relational_db",
        dataset_id="ds-ver-sql",
        source_format="json",
        records=[{"id": 2, "version_tag": "unversioned"}],
        metadata={},
    )
    with pytest.raises(CapabilityDataUnavailableError, match="do not match requested version"):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-ver-sql",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
                dataset_version="1.0.0",
            ),
        )
