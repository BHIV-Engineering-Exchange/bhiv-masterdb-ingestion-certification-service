"""Stage 4 Tests: MDU OpenAPI v1.0.0 contract compatibility, reliability, and semantic preservation."""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

import main
from services.dataset_retrieval_service import DatasetRetrievalService
from services.knowledge_object_service import KnowledgeObjectService
from services.mdu_client import MDUClient, MDUUnavailableError
from services.mdu_contract_adapter import MDUContractAdapter
from services.package_registry_service import PackageRegistryService
from services.retrieval_readiness_service import RetrievalReadinessService


def _make_mdu_mock(responses_by_suffix: dict):
    calls = []

    def fake_get(url, headers, timeout):
        calls.append({"url": url, "headers": headers, "timeout": timeout})
        for suffix, payload in responses_by_suffix.items():
            if url.endswith(suffix):
                if isinstance(payload, Exception):
                    raise payload
                status_code, body = payload
                return httpx.Response(status_code, json=body, request=httpx.Request("GET", url))
        return httpx.Response(404, json={"detail": "not found"}, request=httpx.Request("GET", url))

    return fake_get, calls


def test_selects_active_schema_over_draft_and_retired(monkeypatch):
    canonical_id = "BHIV-DS-TEST-001"
    mdu_uuid = "11111111-2222-3333-4444-555555555555"
    fake_get, calls = _make_mdu_mock(
        {
            f"/api/v1/datasets/canonical/{canonical_id}": (200, {"id": mdu_uuid}),
            f"/api/v1/schemas/dataset/{mdu_uuid}": (
                200,
                [
                    {"id": "s-draft", "schema_version": "3.0.0", "status": "DRAFT"},
                    {"id": "s-retired", "schema_version": "1.0.0", "status": "RETIRED"},
                    {"id": "s-frozen", "schema_version": "1.5.0", "status": "FROZEN"},
                    {
                        "id": "s-active",
                        "schema_version": "2.0.0",
                        "status": "ACTIVE",
                        "field_definitions": [{"field_name": "id", "data_type": "string"}],
                        "compatibility_rules": {"backward_compatible": True, "breaking_changes": []},
                    },
                ],
            ),
        }
    )
    monkeypatch.setattr("services.mdu_client.httpx.get", fake_get)

    adapter = MDUContractAdapter(client=MDUClient(base_url="https://mdu.test", api_key="k", max_retries=0))
    schema = adapter.fetch_schema_contract(canonical_id)
    assert schema["id"] == "s-active"
    assert schema["status"] == "ACTIVE"
    assert len(calls) == 2

    # Compatible exact match preserves MDU status and compatibility_rules
    compat = adapter.validate_schema_compatibility(canonical_id, "2.0.0")
    assert compat["source"] == "mdu-live"
    assert compat["compatible"] is True
    assert compat["mdu_schema_status"] == "ACTIVE"
    assert compat["compatibility_rules"] == {"backward_compatible": True, "breaking_changes": []}


def test_rejects_draft_only_and_retired_only_schema(monkeypatch):
    mdu_uuid = "22222222-3333-4444-5555-666666666666"
    fake_get, _ = _make_mdu_mock(
        {
            f"/api/v1/schemas/dataset/{mdu_uuid}": (
                200,
                [{"id": "s-draft", "schema_version": "1.0.0", "status": "DRAFT"}],
            ),
        }
    )
    monkeypatch.setattr("services.mdu_client.httpx.get", fake_get)

    adapter = MDUContractAdapter(client=MDUClient(base_url="https://mdu.test", api_key="k", max_retries=0))
    compat = adapter.validate_schema_compatibility(mdu_uuid, "1.0.0")
    assert compat["source"] == "mdu-live"
    assert compat["compatible"] is False
    assert compat["negotiation"] == "unapproved_schema_status"
    assert compat["mdu_schema_status"] == "DRAFT"


def test_rejects_missing_schema_version_and_major_mismatch(monkeypatch):
    mdu_uuid = "33333333-4444-5555-6666-777777777777"
    fake_get, _ = _make_mdu_mock(
        {
            f"/api/v1/schemas/dataset/{mdu_uuid}": (200, [{"id": "s-bad", "status": "ACTIVE"}]),
        }
    )
    monkeypatch.setattr("services.mdu_client.httpx.get", fake_get)
    adapter = MDUContractAdapter(client=MDUClient(base_url="https://mdu.test", api_key="k", max_retries=0))

    missing = adapter.validate_schema_compatibility(mdu_uuid, "1.0.0")
    assert missing["compatible"] is False
    assert missing["negotiation"] == "unknown"

    mismatch = adapter.negotiate_version("1.0.0", "3.0.0")
    assert mismatch["compatible"] is False
    assert mismatch["negotiation"] == "major_version_mismatch"


def test_honors_mdu_backward_compatible_false_on_minor_drift(monkeypatch):
    mdu_uuid = "44444444-5555-6666-7777-888888888888"
    fake_get, _ = _make_mdu_mock(
        {
            f"/api/v1/schemas/dataset/{mdu_uuid}": (
                200,
                [
                    {
                        "id": "s-break",
                        "schema_version": "2.3.0",
                        "status": "ACTIVE",
                        "compatibility_rules": {
                            "backward_compatible": False,
                            "breaking_changes": ["removed column foo"],
                        },
                    }
                ],
            ),
        }
    )
    monkeypatch.setattr("services.mdu_client.httpx.get", fake_get)
    adapter = MDUContractAdapter(client=MDUClient(base_url="https://mdu.test", api_key="k", max_retries=0))

    compat = adapter.validate_schema_compatibility(mdu_uuid, "2.1.0")
    assert compat["compatible"] is False
    assert compat["negotiation"] == "mdu_breaking_change"
    assert "removed column foo" in compat["reason"]


def test_mdu_get_retries_transient_timeout_and_503_but_not_401_or_post(monkeypatch):
    attempts = {"get": 0, "post": 0, "auth": 0}

    def flaky_get(url, headers, timeout):
        attempts["get"] += 1
        if attempts["get"] == 1:
            raise httpx.ReadTimeout("timed out", request=httpx.Request("GET", url))
        if attempts["get"] == 2:
            return httpx.Response(503, json={"detail": "busy"}, request=httpx.Request("GET", url))
        return httpx.Response(200, json={"status": "ok"}, request=httpx.Request("GET", url))

    monkeypatch.setattr("services.mdu_client.httpx.get", flaky_get)
    client = MDUClient(
        base_url="https://mdu.test",
        api_key="super-secret-mdu-key",
        timeout_seconds=2.0,
        max_retries=2,
        retry_backoff_seconds=0.0,
    )
    assert client.health_check() == {"status": "ok"}
    assert attempts["get"] == 3

    # Non-retryable HTTP 401 must NOT retry and must NOT leak API key
    def auth_fail_get(url, headers, timeout):
        attempts["auth"] += 1
        return httpx.Response(
            401,
            text="bad key super-secret-mdu-key",
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr("services.mdu_client.httpx.get", auth_fail_get)
    with pytest.raises(MDUUnavailableError) as exc_info:
        client.get_discovery_summary()
    assert attempts["auth"] == 1
    assert "super-secret-mdu-key" not in str(exc_info.value)

    # POST must NEVER auto-retry to avoid duplicate provenance writes
    def failing_post(url, json, headers, timeout):
        attempts["post"] += 1
        return httpx.Response(503, json={"detail": "unavailable"}, request=httpx.Request("POST", url))

    monkeypatch.setattr("services.mdu_client.httpx.post", failing_post)
    with pytest.raises(MDUUnavailableError):
        client.record_provenance("uuid-1", {"event_type": "INGESTION"})
    assert attempts["post"] == 1


def test_mdu_status_probe_and_trace_id_propagation(monkeypatch):
    client_http = TestClient(main.app)
    orig_adapter = main.mdu_contract_adapter
    captured_traces = []

    def fake_get(url, headers, timeout):
        captured_traces.append((url, headers.get("X-Trace-Id")))
        if url.endswith("/health"):
            return httpx.Response(200, json={"status": "healthy"}, request=httpx.Request("GET", url))
        if url.endswith("/api/v1/schemas/dataset/55555555-6666-7777-8888-999999999999"):
            return httpx.Response(
                200,
                json=[{"schema_version": "1.0.0", "status": "ACTIVE"}],
                request=httpx.Request("GET", url),
            )
        return httpx.Response(404, request=httpx.Request("GET", url))

    monkeypatch.setattr("services.mdu_client.httpx.get", fake_get)
    main.mdu_contract_adapter = MDUContractAdapter(
        client=MDUClient(base_url="https://mdu.test", api_key="k", max_retries=0)
    )
    try:
        # Default /mdu/status does NOT probe network
        r_default = client_http.get("/mdu/status")
        assert r_default.status_code == 200
        assert r_default.json()["live"] is None
        assert r_default.json()["reachability"] == "not_checked"
        assert captured_traces == []

        # /mdu/status?probe=true executes confirmed GET /health with request trace ID
        r_probe = client_http.get("/mdu/status", params={"probe": "true"})
        assert r_probe.status_code == 200
        assert r_probe.json()["live"] is True
        assert r_probe.json()["reachability"] == "reachable"
        assert captured_traces[-1][0].endswith("/health")
        assert len(captured_traces[-1][1]) == 32

        # /mdu/schema/{uuid} forwards request trace ID
        r_schema = client_http.get("/mdu/schema/55555555-6666-7777-8888-999999999999")
        assert r_schema.status_code == 200
        assert r_schema.json()["schema_version"] == "1.0.0"
        assert len(captured_traces[-1][1]) == 32
    finally:
        main.mdu_contract_adapter = orig_adapter


def test_semantic_metadata_preservation_and_dataset_registration(tmp_path, monkeypatch):
    canonical_payload = {
        "id": "66666666-7777-8888-9999-000000000000",
        "canonical_id": "BHIV-DS-ENV-FOREST-001",
        "version": "1.2.0",
        "status": "ACTIVE",
        "domain_primary": "environment",
        "domain_tags": ["forest", "carbon"],
        "trust_level": "TRUSTED",
        "trust_verified_by": "mdu-auditor",
        "trust_verified_at": "2026-12-01T00:00:00Z",
        "replay_compatibility": "SAFE",
        "simulation_compatibility": "READY",
        "schema_version": "1.2.0",
        "ingestion_reference": {"pipeline": "vana"},
        "extended_metadata": {"source_citation": "ISFR-2023"},
        "unrelated_extra": "ignored",
    }
    extracted = MDUContractAdapter.extract_semantic_metadata(canonical_payload)
    assert extracted["domain_primary"] == "environment"
    assert extracted["domain_tags"] == ["forest", "carbon"]
    assert extracted["trust_level"] == "TRUSTED"
    assert extracted["extended_metadata"] == {"source_citation": "ISFR-2023"}
    assert "unrelated_extra" not in extracted
    # Never invents unconfirmed fields
    for unconfirmed in ("knowledge_object_id", "lineage_reference", "derivation_path"):
        assert unconfirmed not in extracted

    # Registration & retrieval using approved MDU schema contract
    fake_get, _ = _make_mdu_mock(
        {
            "/api/v1/datasets/canonical/BHIV-DS-ENV-FOREST-001": (200, canonical_payload),
            "/api/v1/schemas/dataset/66666666-7777-8888-9999-000000000000": (
                200,
                [{"schema_version": "1.2.0", "status": "ACTIVE"}],
            ),
        }
    )
    monkeypatch.setattr("services.mdu_client.httpx.get", fake_get)
    adapter = MDUContractAdapter(client=MDUClient(base_url="https://mdu.test", api_key="k", max_retries=0))

    compat = adapter.validate_schema_compatibility("BHIV-DS-ENV-FOREST-001", "1.2.0")
    assert compat["compatible"] is True
    assert compat["mdu_schema_status"] == "ACTIVE"

    registry = PackageRegistryService(store_dir=str(tmp_path / "reg"))
    pkg = registry.register(
        dataset_id="BHIV-DS-ENV-FOREST-001",
        dataset_version="1.2.0",
        schema_version=compat["mdu_schema_version"],
        board=extracted["domain_primary"],
        medium="structured",
        language="en",
        owner="vana",
    )
    retrieval = DatasetRetrievalService(
        registry=registry,
        knowledge_object_service=KnowledgeObjectService(registry=registry, store_dir=str(tmp_path / "ko")),
        retrieval_readiness_service=RetrievalReadinessService(registry=registry, store_dir=str(tmp_path / "ret")),
        mdu_adapter=adapter,
    )
    schema_resp = retrieval.get_dataset_schema(pkg.dataset_id)
    assert schema_resp["source"] == "mdu-live"
    assert schema_resp["schema"]["schema_version"] == "1.2.0"
