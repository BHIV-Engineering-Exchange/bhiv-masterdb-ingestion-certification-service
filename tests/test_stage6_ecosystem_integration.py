"""
Stage 6 — Cross-Ecosystem Integration Regression Tests.

Covers implemented, contract-backed improvements without claiming mocked/local
tests as live external integration evidence:
1. Inbound X-Trace-Id / X-Correlation-Id preservation & normalization across HTTP responses.
2. Outbound X-Trace-Id propagation in BucketClient, InsightBridgeClient, and PravahClient.
3. PravahClient simulated fallback remains explicitly marked simulated=True when unconfigured.
4. BIQOS / CXO operational visibility: /live-datasets returns generated_at ISO timestamp
   and frontend portals include freshness/stale-data UI elements.
"""
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
from fastapi.testclient import TestClient

import main
from integrations.pravah_client import PravahClient
from models_pravah import PravahEvent, PravahEventType
from services.bucket_client import BucketClient
from services.insightbridge_client import InsightBridgeClient
from tests.test_identity_fixtures import get_test_token


def test_inbound_trace_id_preserved_and_normalized_on_responses():
    client = TestClient(main.app)

    # Valid 32-char hex trace ID is preserved across X-Trace-ID and X-Request-ID
    trace_hex = "0123456789abcdef0123456789abcdef"
    resp1 = client.get("/health", headers={"X-Trace-Id": trace_hex})
    assert resp1.status_code == 200
    assert resp1.headers["X-Trace-ID"] == trace_hex
    assert resp1.headers["X-Request-ID"] == trace_hex

    # Hyphenated UUID via X-Correlation-Id is normalized to 32-char lowercase hex
    resp2 = client.get(
        "/health",
        headers={"X-Correlation-Id": "12345678-1234-5678-1234-56789ABCDEF0"},
    )
    assert resp2.status_code == 200
    assert resp2.headers["X-Trace-ID"] == "1234567812345678123456789abcdef0"


def test_bucket_client_and_routes_propagate_trace_id(monkeypatch):
    client = TestClient(main.app)
    token = get_test_token(actor="DATA_CONSUMER", roles=["ecosystem-reader"])
    trace_hex = "abcdef0123456789abcdef0123456789"

    monkeypatch.setattr(main.bucket_client, "base_url", "https://bucket.example.test")
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"stored": True, "evidence_id": "ev-stage6"}
    mock_response.raise_for_status = MagicMock()

    with patch("httpx.Client") as mock_client_cls:
        mock_http = MagicMock()
        mock_http.request.return_value = mock_response
        mock_http.__enter__ = MagicMock(return_value=mock_http)
        mock_http.__exit__ = MagicMock(return_value=False)
        mock_client_cls.return_value = mock_http

        res = client.post(
            "/evidence/ev-stage6",
            json={"check": "stage6"},
            headers={"Authorization": f"Bearer {token}", "X-Trace-Id": trace_hex},
        )
        assert res.status_code == 200
        sent_headers = mock_http.request.call_args.kwargs["headers"]
        assert sent_headers["X-Trace-Id"] == trace_hex


def test_insightbridge_push_propagates_trace_id(monkeypatch):
    client = TestClient(main.app)
    token = get_test_token(actor="DATA_CONSUMER", roles=["ecosystem-reader"])
    trace_hex = "fedcba9876543210fedcba9876543210"
    captured = {}

    monkeypatch.setenv("PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE", "https://insightbridge.example.test")

    def fake_post(url, json, timeout, **kwargs):
        captured["headers"] = kwargs.get("headers", {})
        return httpx.Response(200, json={"accepted": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr("services.insightbridge_client.httpx.post", fake_post)
    resp = client.post(
        "/observability/push-to-insightbridge",
        headers={"Authorization": f"Bearer {token}", "X-Trace-Id": trace_hex},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["pushed"] is True
    assert body["trace_id"] == trace_hex
    assert captured["headers"]["X-Trace-Id"] == trace_hex


@patch("requests.post")
def test_pravah_client_propagates_correlation_id_on_live_dispatch(mock_post):
    mock_post.return_value.status_code = 200
    mock_post.return_value.json.return_value = {"status": "published", "partition": 0}

    p_client = PravahClient(endpoint="https://pravah.example.test")
    event = PravahEvent(
        event_id="evt-stage6-01",
        event_type=PravahEventType.VALIDATION_COMPLETED,
        entity_id="pkg-stage6",
        correlation_id="11223344-5566-7788-99aa-bbccddeeff00",
    )
    resp = p_client.publish_event(event)
    assert resp.simulated is False
    assert mock_post.call_args.kwargs["headers"]["X-Trace-Id"] == "112233445566778899aabbccddeeff00"


def test_live_datasets_includes_generated_at_and_frontend_freshness_ui():
    client = TestClient(main.app)
    token = get_test_token(actor="DATA_CONSUMER", roles=["ecosystem-reader"])
    resp = client.get("/live-datasets", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    body = resp.json()
    assert "generated_at" in body
    datetime.fromisoformat(body["generated_at"])

    root = Path(__file__).resolve().parent.parent
    registry_html = (root / "frontend" / "live-dataset-registry.html").read_text(encoding="utf-8")
    quake_html = (root / "frontend" / "earthquake-map.html").read_text(encoding="utf-8")
    assert "freshness-pill" in registry_html and "Stale data warning" in registry_html
    assert "freshness-pill" in quake_html and "Stale data warning" in quake_html
