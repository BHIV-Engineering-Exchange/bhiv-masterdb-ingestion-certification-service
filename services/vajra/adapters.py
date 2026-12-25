"""
VAJRA service integration adapters for MasterDB.

Aligns with contracts verified in `bhiv-VAJRA_Blockchain`:
  - Wallet & Pravesh SSO (`services/wallet/jwt_auth.go` -> `GET {AUTH_API_URL}/me`)
  - Relay Chain transaction persistence
  - Bridge transaction persistence & audit provenance
  - Read-only VAJRA Intelligence (`vajra-intelligence/INTEGRATION_CONTRACTS.md`)

When a live external transport/URL is not configured in the environment,
adapters fail closed with `VajraExternalDependencyUnavailableError`.
"""
from abc import ABC, abstractmethod
import os
from typing import Any, Dict, Optional

import httpx

from services.vajra.models import (
    AuditProvenanceRequest,
    PermissionOptOutRequest,
    TransactionCreateRequest,
    TransactionStatus,
    TransactionStatusUpdateRequest,
    WalletLoginRequest,
    WalletRegisterRequest,
)
from services.vajra.security import compute_content_digest
from services.vajra.service import VajraAuthenticationError, VajraRepositoryService


class VajraExternalDependencyUnavailableError(RuntimeError):
    """Raised when an external VAJRA service or Pravesh SSO contract is unavailable."""


class PraveshSSOAdapter(ABC):
    """Abstract contract for Pravesh SSO integration (external contract unavailable)."""

    @abstractmethod
    def verify_sso_assertion(self, assertion_token: str) -> Dict[str, Any]:
        """Verify a Pravesh SSO token and return mapped subject claims."""


class UnconfiguredPraveshSSOAdapter(PraveshSSOAdapter):
    """Fail-closed placeholder until the official Pravesh SSO endpoint is configured."""

    def verify_sso_assertion(self, assertion_token: str) -> Dict[str, Any]:
        raise VajraExternalDependencyUnavailableError(
            "Pravesh SSO endpoint (PRAVESH_AUTH_API_URL / AUTH_API_URL) is not configured in this environment."
        )


class HttpPraveshSSOAdapter(PraveshSSOAdapter):
    """Pravesh SSO adapter matching `services/wallet/jwt_auth.go` (`GET /me`)."""

    def __init__(
        self,
        auth_api_url: Optional[str] = None,
        timeout_seconds: float = 5.0,
        transport: Optional[httpx.BaseTransport] = None,
        required_app: Optional[str] = "vajra",
    ) -> None:
        raw_url = (
            auth_api_url
            or os.environ.get("PRAVESH_AUTH_API_URL")
            or os.environ.get("AUTH_API_URL")
            or ""
        ).strip().rstrip("/")
        self.auth_api_url = raw_url
        self.timeout_seconds = timeout_seconds
        self._transport = transport
        self.required_app = required_app.strip() if isinstance(required_app, str) and required_app.strip() else None

    def verify_sso_assertion(self, assertion_token: str) -> Dict[str, Any]:
        if not self.auth_api_url:
            raise VajraExternalDependencyUnavailableError(
                "Pravesh SSO endpoint (PRAVESH_AUTH_API_URL / AUTH_API_URL) is not configured."
            )
        if not assertion_token or not assertion_token.strip():
            raise VajraAuthenticationError("Missing Pravesh SSO assertion token.")
        cleaned_token = assertion_token.strip()
        if any(ch in cleaned_token for ch in ("\r", "\n", "\x00")):
            raise VajraAuthenticationError("Invalid Pravesh SSO assertion token.")

        me_url = f"{self.auth_api_url}/me"
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                resp = client.get(
                    me_url,
                    headers={
                        "Cookie": f"blackhole_token={cleaned_token}",
                        "Accept": "application/json",
                    },
                )
        except httpx.HTTPError as exc:
            raise VajraExternalDependencyUnavailableError(
                f"Pravesh SSO service unreachable: {exc}"
            ) from exc

        if resp.status_code != 200:
            raise VajraAuthenticationError(
                f"Pravesh SSO rejected token with HTTP {resp.status_code}."
            )

        try:
            payload = resp.json()
        except ValueError as exc:
            raise VajraAuthenticationError("Invalid user payload from Pravesh SSO /me.") from exc
        user = payload.get("user") if isinstance(payload, dict) else None
        if not isinstance(user, dict) or (not user.get("email") and not user.get("user_id")):
            raise VajraAuthenticationError("Invalid user payload from Pravesh SSO /me.")

        raw_guest = user.get("isGuest")
        if raw_guest is True or (isinstance(raw_guest, str) and raw_guest.strip().lower() == "true"):
            raise VajraAuthenticationError("Pravesh SSO guest sessions are not permitted.")

        allowed_apps = user.get("allowedApps")
        if self.required_app:
            if not isinstance(allowed_apps, list) or self.required_app not in allowed_apps:
                raise VajraAuthenticationError(
                    f"Pravesh SSO user is not authorized for '{self.required_app}'."
                )
        elif not isinstance(allowed_apps, list):
            allowed_apps = []

        raw_roles = user.get("roles")
        roles = [str(r) for r in raw_roles if r is not None] if isinstance(raw_roles, list) else []

        return {
            "user_id": str(user.get("user_id") or "").strip(),
            "email": str(user.get("email") or "").strip(),
            "roles": roles,
            "allowedApps": list(allowed_apps),
        }


class VajraWalletAdapter:
    """Integrates VAJRA Wallet registration and login with MasterDB `vajra` storage."""

    def __init__(self, repo: VajraRepositoryService, sso_adapter: Optional[PraveshSSOAdapter] = None) -> None:
        self.repo = repo
        self.sso_adapter = sso_adapter or UnconfiguredPraveshSSOAdapter()

    def register(self, req: WalletRegisterRequest) -> Dict[str, Any]:
        return self.repo.register_wallet_user(req)

    def login(self, req: WalletLoginRequest) -> Dict[str, Any]:
        return self.repo.authenticate_wallet_user(req)

    def verify_sso_login(self, assertion_token: str) -> Dict[str, Any]:
        return self.sso_adapter.verify_sso_assertion(assertion_token)


class RelayChainPersistenceAdapter:
    """Persists Relay Chain transaction lifecycle events into MasterDB `vajra.transactions`."""

    def __init__(self, repo: VajraRepositoryService) -> None:
        self.repo = repo

    def record_relay_transaction(self, req: TransactionCreateRequest) -> Dict[str, Any]:
        return self.repo.create_transaction(req)

    def finalize_relay_transaction(
        self,
        tx_id: str,
        block_height: int,
        block_hash: str,
        succeeded: bool = True,
    ) -> Dict[str, Any]:
        status = TransactionStatus.COMPLETED if succeeded else TransactionStatus.FAILED
        return self.repo.update_transaction_status(
            tx_id,
            TransactionStatusUpdateRequest(
                status=status,
                block_height=block_height,
                block_hash=block_hash,
            ),
        )


class BridgePersistenceAdapter:
    """Persists cross-chain Bridge transactions and emits audit provenance."""

    def __init__(self, repo: VajraRepositoryService) -> None:
        self.repo = repo

    def record_bridge_transfer(
        self,
        req: TransactionCreateRequest,
        trace_id: str,
        request_id: str,
        actor: str,
    ) -> Dict[str, Any]:
        tx = self.repo.create_transaction(req)
        digest = compute_content_digest(tx)
        audit = self.repo.record_audit_provenance(
            AuditProvenanceRequest(
                trace_id=trace_id,
                request_id=request_id,
                capability_id="vajra-bridge",
                dataset_id="vajra.transactions",
                action="bridge_transfer_recorded",
                actor=actor,
                content_digest=digest,
                record_count=1,
                status=tx["status"],
            )
        )
        return {"transaction": tx, "audit": audit}


class VajraIntelligenceAdapter:
    """Read-only adapter for VAJRA Intelligence event and permission queries."""

    def __init__(self, repo: VajraRepositoryService) -> None:
        self.repo = repo

    def fetch_events(
        self,
        subject: str,
        requester: str,
        scope: str,
        cursor: Optional[str] = None,
        limit: int = 20,
    ) -> Dict[str, Any]:
        self.repo.verify_permission_or_raise(subject=subject, requester=requester, scope=scope)
        return self.repo.get_intelligence_events(cursor=cursor, limit=limit)

    def check_permission_status(self, subject: str, requester: str, scope: str) -> Dict[str, Any]:
        return self.repo.get_permission_status(subject=subject, requester=requester, scope=scope)
