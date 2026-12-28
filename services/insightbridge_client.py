"""
InsightBridge API client.

InsightBridge (Vijay Dhawan's InsightFlow/InsightBridge/InsightCore
territory) is, as of 6 Aug 2026, the ONE adjacent service in this task's
entire history that's been confirmed actually live and reachable — see
CONSTITUTIONAL_RUNTIME_DEFINITION.md §4. Its root page self-describes as
"InsightBridge API Gateway v4.2" and names /health, /ingest, /docs,
/openapi.json as its endpoints.

WHAT'S CONFIRMED vs. ASSUMED:
- CONFIRMED: /health and /ingest exist as paths (from the gateway's own
  root-page self-description, fetched live).
- ASSUMED, NOT CONFIRMED: the exact request/response shape of POST
  /ingest. The full OpenAPI spec at /openapi.json could not be fetched
  from this environment (tool access restricted to URLs already surfaced
  in conversation/search — /openapi.json wasn't one). The payload shape
  below is a reasonable guess (service name, metric type, structured
  data, timestamp) — NOT a confirmed contract. Treat any successful
  /ingest call as "the endpoint accepted something," not "the endpoint
  is being used correctly," until someone with real access to
  /openapi.json (or Vijay Dhawan directly) confirms the real schema.

Mirrors services/mdu_client.py's pattern: thin wrapper, env-var
configured, raises rather than silently falling back, only module that
knows InsightBridge's base URL/paths.

Configuration:
    PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE   e.g. https://insightbridge-...onrender.com
    (matches the actual env var name from the ecosystem's own config,
    shared 6 Aug 2026 — using their name rather than inventing a new one
    so this plugs in directly once that variable is actually set here.)
"""
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx

from utils.trace import normalize_trace_id

logger = logging.getLogger("masterdb")


class InsightBridgeUnavailableError(RuntimeError):
    """Raised when InsightBridge is unreachable, unconfigured, or returns an error."""


class InsightBridgeClient:
    def __init__(self, base_url: Optional[str] = None, timeout_seconds: float = 10.0) -> None:
        self.base_url = (base_url or os.environ.get("PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE") or "").rstrip("/")
        self.timeout_seconds = timeout_seconds

        # Circuit breaker to prevent cascading failures if InsightBridge is down.
        from middleware.circuit_breaker import CircuitBreaker

        self._circuit_breaker = CircuitBreaker(
            failure_threshold=int(os.environ.get("INSIGHTBRIDGE_CIRCUIT_BREAKER_FAILURE_THRESHOLD", "5")),
            timeout_seconds=float(os.environ.get("INSIGHTBRIDGE_CIRCUIT_BREAKER_TIMEOUT_SECONDS", "60")),
        )

    def is_configured(self) -> bool:
        return bool(self.base_url)

    def health_check(self, trace_id: Optional[str] = None) -> Dict[str, Any]:
        return self._get("/health", trace_id=trace_id)

    def ingest(
        self,
        source: str,
        metric_type: str,
        data: Dict[str, Any],
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Payload shape is an assumption — see module docstring. `source`
        is meant to identify MASTERDB as the sender so InsightBridge can
        attribute the data; `metric_type` and `data` are a guess at a
        reasonable minimal envelope, not a confirmed field contract."""
        payload = {
            "source": source,
            "metric_type": metric_type,
            "data": data,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        return self._post("/ingest", payload, trace_id=trace_id)

    # -- internal -------------------------------------------------------------

    def _get(self, path: str, trace_id: Optional[str] = None) -> Dict[str, Any]:
        if not self.is_configured():
            raise InsightBridgeUnavailableError(
                "InsightBridge client is not configured (PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE "
                "missing). Set that environment variable to enable live InsightBridge calls."
            )
        url = f"{self.base_url}{path}"
        kwargs: Dict[str, Any] = {"timeout": self.timeout_seconds}
        if trace_id:
            kwargs["headers"] = {"X-Trace-Id": normalize_trace_id(trace_id)}
        try:
            response = self._circuit_breaker.call(httpx.get, url, **kwargs)
            response.raise_for_status()
            logger.info("InsightBridge request ok path=%s status=%s", path, response.status_code)
            return response.json()
        except Exception as exc:
            # Map all errors to InsightBridgeUnavailableError so callers can degrade gracefully.
            logger.warning("InsightBridge request failed path=%s error=%s", path, exc)
            if isinstance(exc, InsightBridgeUnavailableError):
                raise
            raise InsightBridgeUnavailableError(f"InsightBridge request failed for {path}: {exc}") from exc

    def _post(self, path: str, payload: Dict[str, Any], trace_id: Optional[str] = None) -> Dict[str, Any]:
        if not self.is_configured():
            raise InsightBridgeUnavailableError(
                "InsightBridge client is not configured (PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE "
                "missing). Set that environment variable to enable live InsightBridge calls."
            )
        url = f"{self.base_url}{path}"
        kwargs: Dict[str, Any] = {"json": payload, "timeout": self.timeout_seconds}
        if trace_id:
            kwargs["headers"] = {"X-Trace-Id": normalize_trace_id(trace_id)}
        try:
            response = self._circuit_breaker.call(httpx.post, url, **kwargs)
            response.raise_for_status()
            logger.info("InsightBridge request ok path=%s status=%s", path, response.status_code)
            return response.json()
        except Exception as exc:
            logger.warning("InsightBridge request failed path=%s error=%s", path, exc)
            if isinstance(exc, InsightBridgeUnavailableError):
                raise
            raise InsightBridgeUnavailableError(f"InsightBridge request failed for {path}: {exc}") from exc
