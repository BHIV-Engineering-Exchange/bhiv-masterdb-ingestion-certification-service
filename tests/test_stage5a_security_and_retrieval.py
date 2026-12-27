"""Stage 5A regression tests: grant token redaction, authoritative actor,
synthetic fallback fail-closed behavior, and deterministic version-aware retrieval.
"""
from datetime import datetime, timezone
import json
import uuid
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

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
    CapabilityNotFoundError,
    CapabilityRegistryService,
    _redact_grant_key,
)
from services.crypto_audit_emitter import CryptoAuditEmitter
from services.dataset_retrieval_service import DatasetRetrievalService
from services.knowledge_object_service import KnowledgeObjectService
from services.package_registry_service import PackageRegistryService
from services.retrieval_readiness_service import RetrievalReadinessService
from services.sql_artifact_store import SqlArtifactStore
from services.vana_client import VanaUnavailableError
from tests.test_identity_fixtures import get_test_token


def _make_isolated_cap_service(tmp_path, *, sql_store=None, vana_client=None):
    pkg_reg = PackageRegistryService(store_dir=str(tmp_path / "pkg_store"))
    kobj = KnowledgeObjectService(registry=pkg_reg, store_dir=str(tmp_path / "kobj_store"))
    readiness = RetrievalReadinessService(
        registry=pkg_reg,
        knowledge_object_service=kobj,
        store_dir=str(tmp_path / "readiness_store"),
    )
    retrieval = DatasetRetrievalService(
        registry=pkg_reg,
        knowledge_object_service=kobj,
        retrieval_readiness_service=readiness,
    )
    audit = CryptoAuditEmitter(store_dir=str(tmp_path / "audit_store"))
    grants = ArtifactStore(reports_dir=str(tmp_path / "grant_store"))
    svc = CapabilityRegistryService(
        store_dir=str(tmp_path / "cap_store"),
        package_registry=pkg_reg,
        retrieval_service=retrieval,
        audit_emitter=audit,
        grant_store=grants,
        sql_store=sql_store,
        vana_client=vana_client,
        actor_application_entitlements={"svc-actor": ["svc-app"]},
    )
    return svc, pkg_reg, audit


# ---------------------------------------------------------------------------
# Workstream 1 — Grant Token Exposure
# ---------------------------------------------------------------------------


def test_retrieve_redacts_grant_token_in_response_and_audit(tmp_path):
    svc, _, audit = _make_isolated_cap_service(tmp_path)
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
    assert raw_token.startswith("grant-")

    response = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-mangrove-monitoring",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=raw_token,
        ),
    )
    assert response.access_metadata["access_token"] == "[REDACTED]"
    assert response.access_metadata["authorization_status"] == "AUTHORIZED"
    assert raw_token not in json.dumps(response.model_dump(mode="json"))

    # Audit events must never contain raw grant tokens
    for entry in audit.get_chain():
        assert raw_token not in json.dumps(entry.payload)

    # Internal token verification remains functional
    with pytest.raises(CapabilityAccessDeniedError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-mangrove-monitoring",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token="grant-invalid-token",
            ),
        )


def test_retrieve_http_redacts_grant_token():
    client = TestClient(main.app)
    jwt_token = get_test_token(actor="DATA_CONSUMER", roles=["ecosystem-reader"])
    headers = {"Authorization": f"Bearer {jwt_token}"}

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

    ret_res = client.post(
        "/capabilities/cap-mangrove-monitoring/retrieve",
        json={
            "application_id": "DATA_CONSUMER",
            "access_token": raw_grant_token,
        },
        headers=headers,
    )
    assert ret_res.status_code == 200
    body = ret_res.json()
    assert body["access_metadata"]["access_token"] == "[REDACTED]"
    assert raw_grant_token not in ret_res.text


def test_redact_grant_key_masks_tokens_only():
    assert _redact_grant_key("grant-abcdef123456") == "[REDACTED_GRANT_TOKEN]"
    assert _redact_grant_key("req-12345") == "req-12345"
    assert _redact_grant_key(None) == "<none>"


# ---------------------------------------------------------------------------
# Workstream 2 — Authoritative Audit Actor
# ---------------------------------------------------------------------------


def test_tantra_register_dataset_uses_authenticated_actor_not_body_actor(monkeypatch):
    monkeypatch.setenv("AUTH_PASSWORD", "stage5a-test-password")
    client = TestClient(main.app)
    admin_token = get_test_token(actor="auth-verified-admin", roles=["bhiv-admin"])
    ds_id = f"ds-stage5a-actor-{uuid.uuid4().hex[:8]}"

    resp = client.post(
        "/tantra/datasets/register",
        json={
            "dataset_id": ds_id,
            "dataset_version": "1.0.0",
            "schema_version": "1.0",
            "board": "stage5a",
            "medium": "api",
            "language": "en",
            "owner": "business-owner-team",
            "actor": "spoofed-body-actor",
            "reason": "stage5a actor attribution check",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200, resp.text
    pkg = resp.json()
    assert pkg["owner"] == "business-owner-team"
    assert pkg["history"][0]["actor"] == "auth-verified-admin"
    assert pkg["history"][0]["actor"] != "spoofed-body-actor"


# ---------------------------------------------------------------------------
# Workstream 3 — Synthetic Retrieval Fallback
# ---------------------------------------------------------------------------


def _register_real_cap(svc, cap_id, dataset_id, *, domain="maritime", version="1.0.0", status=CapabilityStatus.ACTIVE):
    return svc.register_capability(
        Capability(
            capability_id=cap_id,
            capability_name="Production Maritime Feed",
            description="Non-demo governed capability requiring real backend data.",
            dataset_id=dataset_id,
            capability_version=version,
            contract_version="1.0.0",
            domain=domain,
            schema_version="v1.0",
            status=status,
            required_purpose="maritime_analytics",
            authorization_requirements={
                "required_roles": ["ecosystem-reader"],
                "allowed_consumers": ["svc-app"],
            },
            provenance={"source": "test-live-source"},
        )
    )


def test_real_sql_data_retrieval_returns_live_data(tmp_path):
    sql_store = SqlArtifactStore(f"sqlite:///{tmp_path / 'live.db'}", store_name="capabilities")
    sql_store.persist_target_dataset(
        target_database="relational_db",
        dataset_id="ds-real-maritime-01",
        records=[{"vessel_id": "IMO-111", "status": "ACTIVE"}],
        source_format="json",
    )
    svc, _, _ = _make_isolated_cap_service(tmp_path, sql_store=sql_store)
    _register_real_cap(svc, "cap-real-maritime", "ds-real-maritime-01")
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-real-maritime",
            purpose="maritime_analytics",
        ),
    )

    resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-real-maritime",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant.access_token,
        ),
    )
    assert resp.provenance["is_synthetic"] is False
    assert resp.provenance["data_mode"] == "SQL_STORE"
    assert resp.data["record_count"] == 1
    assert resp.data["records"][0]["vessel_id"] == "IMO-111"


def test_missing_real_data_fails_closed_instead_of_fabricating(tmp_path, monkeypatch):
    monkeypatch.delenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", raising=False)
    svc, _, _ = _make_isolated_cap_service(tmp_path)
    _register_real_cap(svc, "cap-missing-real", "ds-missing-real-01")
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-missing-real",
            purpose="maritime_analytics",
        ),
    )

    with pytest.raises(CapabilityDataUnavailableError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-missing-real",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
            ),
        )


def test_missing_real_data_returns_http_503(tmp_path, monkeypatch):
    monkeypatch.delenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", raising=False)
    cap_id = f"cap-no-data-{uuid.uuid4().hex[:8]}"
    main.capability_registry_service.register_capability(
        Capability(
            capability_id=cap_id,
            capability_name="Production Unbacked Service",
            description="No backing records exist.",
            dataset_id=f"ds-{cap_id}",
            domain="infrastructure",
            required_purpose="testing",
            authorization_requirements={
                "required_roles": ["ecosystem-reader"],
                "allowed_consumers": ["DATA_CONSUMER"],
            },
        )
    )
    client = TestClient(main.app)
    token = get_test_token(actor="DATA_CONSUMER", roles=["ecosystem-reader"])
    headers = {"Authorization": f"Bearer {token}"}
    grant_res = client.post(
        "/access/request",
        json={"application_id": "DATA_CONSUMER", "capability_id": cap_id, "purpose": "testing"},
        headers=headers,
    )
    assert grant_res.status_code == 200
    ret_res = client.post(
        f"/capabilities/{cap_id}/retrieve",
        json={"application_id": "DATA_CONSUMER", "access_token": grant_res.json()["access_token"]},
        headers=headers,
    )
    assert ret_res.status_code == 503
    assert "synthetic fallback is disabled" in ret_res.text.lower()


def test_vana_upstream_failure_does_not_fabricate_data(tmp_path):
    mock_vana = MagicMock()
    mock_vana.is_configured.return_value = True
    mock_vana.evaluate_governance.return_value = {"decision": "ALLOW"}
    mock_vana.get_forest_cover_records.side_effect = RuntimeError("upstream timeout")

    svc, _, _ = _make_isolated_cap_service(tmp_path, vana_client=mock_vana)
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-vana-forest-cover",
            purpose="district_canopy_analysis",
        ),
    )

    with pytest.raises(VanaUnavailableError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-vana-forest-cover",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
            ),
        )


def test_explicit_simulation_mode_and_demo_fixture_are_marked(tmp_path, monkeypatch):
    svc, _, _ = _make_isolated_cap_service(tmp_path)
    _register_real_cap(svc, "cap-sim-test", "ds-sim-test-01")
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-sim-test",
            purpose="maritime_analytics",
        ),
    )
    monkeypatch.setenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", "true")
    sim_resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-sim-test",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant.access_token,
        ),
    )
    assert sim_resp.provenance["is_synthetic"] is True
    assert sim_resp.provenance["data_mode"] == "SIMULATION_SYNTHETIC"
    assert "warning" in sim_resp.provenance

    monkeypatch.delenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", raising=False)
    demo_grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-mangrove-monitoring",
            purpose="environmental_monitoring",
        ),
    )
    demo_resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-mangrove-monitoring",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=demo_grant.access_token,
        ),
    )
    assert demo_resp.provenance["is_synthetic"] is True
    assert demo_resp.provenance["data_mode"] == "DEMO_FIXTURE"
    assert "warning" in demo_resp.provenance


def test_earthquake_unavailable_without_observation_service(tmp_path, monkeypatch):
    monkeypatch.delenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", raising=False)
    svc, _, _ = _make_isolated_cap_service(tmp_path)
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-gev-earthquake-monitoring",
            purpose="seismic_hazard_monitoring",
        ),
    )
    with pytest.raises(CapabilityDataUnavailableError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-gev-earthquake-monitoring",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
            ),
        )


# ---------------------------------------------------------------------------
# Workstream 4 — Deterministic Version-Aware Retrieval
# ---------------------------------------------------------------------------


def test_explicit_capability_version_selection_and_missing_version(tmp_path, monkeypatch):
    monkeypatch.setenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", "true")
    svc, _, _ = _make_isolated_cap_service(tmp_path)

    # Register v1.0.0 and obtain a grant bound to v1.0.0
    _register_real_cap(svc, "cap-ver-test", "ds-ver-test", version="1.0.0")
    grant_v1 = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-ver-test",
            capability_version="1.0.0",
            purpose="maritime_analytics",
        ),
    )

    # Advance current capability to v2.0.0 and obtain a grant bound to v2.0.0
    _register_real_cap(svc, "cap-ver-test", "ds-ver-test", version="2.0.0")
    grant_v2 = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-ver-test",
            capability_version="2.0.0",
            purpose="maritime_analytics",
        ),
    )

    # Default retrieval returns current version (2.0.0)
    default_resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-ver-test",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant_v2.access_token,
        ),
    )
    assert default_resp.capability["version"] == "2.0.0"

    # Explicit v1.0.0 retrieval with v1 grant returns exact v1.0.0 snapshot
    v1_resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-ver-test",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant_v1.access_token,
            capability_version="1.0.0",
        ),
    )
    assert v1_resp.capability["version"] == "1.0.0"

    # Grant bound to v2.0.0 cannot retrieve v1.0.0
    with pytest.raises(CapabilityAccessDeniedError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-ver-test",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant_v2.access_token,
                capability_version="1.0.0",
            ),
        )

    # Unavailable version must raise CapabilityNotFoundError (404), never substitute
    with pytest.raises(CapabilityNotFoundError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-ver-test",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant_v2.access_token,
                capability_version="9.9.9",
            ),
        )


def test_deterministic_dataset_package_version_selection(tmp_path, monkeypatch):
    monkeypatch.setenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", "true")
    svc, pkg_reg, _ = _make_isolated_cap_service(tmp_path)
    ds_id = "ds-multi-ver-01"

    p1 = pkg_reg.register(
        dataset_id=ds_id,
        dataset_version="1.0.0",
        schema_version="1.0",
        board="maritime",
        medium="api",
        language="json",
        owner="owner-a",
        actor="test",
        reason="v1 certified",
    )
    p1_obj = pkg_reg.get(p1.package_id)
    p1_obj.status = PackageStatus.CERTIFIED
    p1_obj.created_at = "2026-06-01T00:00:00+00:00"
    pkg_reg.store.save(p1.package_id, p1_obj.model_dump(mode="json"))

    p2 = pkg_reg.register(
        dataset_id=ds_id,
        dataset_version="2.0.0",
        schema_version="2.0",
        board="maritime",
        medium="api",
        language="json",
        owner="owner-a",
        actor="test",
        reason="v2 certified older",
    )
    p2_obj = pkg_reg.get(p2.package_id)
    p2_obj.status = PackageStatus.CERTIFIED
    p2_obj.created_at = "2026-01-01T00:00:00+00:00"
    pkg_reg.store.save(p2.package_id, p2_obj.model_dump(mode="json"))

    _register_real_cap(svc, "cap-multi-pkg", ds_id, version="2.0.0")
    grant = svc.request_access(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        request_data=CapabilityAccessRequest(
            application_id="svc-app",
            capability_id="cap-multi-pkg",
            purpose="maritime_analytics",
        ),
    )

    # Default selection deterministically picks CERTIFIED 1.0.0 over newer REGISTERED 2.0.0
    default_resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-multi-pkg",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant.access_token,
        ),
    )
    assert default_resp.provenance["dataset_version"] == "1.0.0"
    assert default_resp.provenance["package_id"] == p1.package_id

    # Explicit dataset_version="2.0.0" returns exact 2.0.0 package
    v2_resp = svc.retrieve(
        actor="svc-actor",
        roles=["ecosystem-reader"],
        capability_id="cap-multi-pkg",
        retrieve_req=CapabilityRetrieveRequest(
            application_id="svc-app",
            access_token=grant.access_token,
            dataset_version="2.0.0",
        ),
    )
    assert v2_resp.provenance["dataset_version"] == "2.0.0"
    assert v2_resp.provenance["package_id"] == p2.package_id

    # Missing explicit dataset_version raises CapabilityNotFoundError (404), never substitutes
    with pytest.raises(CapabilityNotFoundError):
        svc.retrieve(
            actor="svc-actor",
            roles=["ecosystem-reader"],
            capability_id="cap-multi-pkg",
            retrieve_req=CapabilityRetrieveRequest(
                application_id="svc-app",
                access_token=grant.access_token,
                dataset_version="99.0.0",
            ),
        )
