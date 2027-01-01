"""
Tenant-aware identity resolution and membership validation.

Security invariants:
- Tenant identity is resolved ONLY from verified authentication claims
  (`identity.tenant_id`, `identity.allowed_tenants`) or approved server-side
  mappings (`AUTH_ALLOWED_TENANTS_<ACTOR>` / `TenantMembershipStore`).
- Frontend-supplied tenant identifiers (e.g. `X-Tenant-Id` header or query/body
  `tenant_id`) are NEVER trusted directly; if supplied, they are validated
  strictly against the caller's resolved allowed tenants and rejected with
  HTTP 403 on mismatch.
- Fails closed (`TenantContextError`) whenever tenant identity cannot be
  established.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from auth.models import ADMIN_ROLES, AuthIdentity
from services.artifact_store import ArtifactStore

_SAFE_TENANT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SAFE_ACTOR_ENV_RE = re.compile(r"[^A-Za-z0-9_]")


class TenantContextError(PermissionError):
    """Raised when tenant identity cannot be established or cross-tenant access is attempted."""

    def __init__(self, message: str, reason_code: str = "DENY:TENANT_UNRESOLVED") -> None:
        super().__init__(message)
        self.reason_code = reason_code


def sanitize_tenant_id(raw: Optional[str]) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned or not _SAFE_TENANT_RE.fullmatch(cleaned):
        return None
    return cleaned


class TenantMembershipStore:
    """Server-side store mapping actors to their authorized tenants."""

    def __init__(self, store: Optional[Any] = None, store_dir: str = "tenant_memberships_store") -> None:
        self._store = store or ArtifactStore(reports_dir=store_dir)

    @staticmethod
    def _actor_key(actor: str) -> str:
        return re.sub(r"[^A-Za-z0-9._-]", "_", actor.strip().lower())

    def get_allowed_tenants(self, actor: str) -> List[str]:
        if not actor or not actor.strip():
            return []
        rec = self._store.load(self._actor_key(actor))
        if not isinstance(rec, dict):
            return []
        tenants = rec.get("allowed_tenants")
        if not isinstance(tenants, list):
            return []
        result: List[str] = []
        for t in tenants:
            st = sanitize_tenant_id(t)
            if st and st not in result:
                result.append(st)
        return result

    def set_membership(self, actor: str, allowed_tenants: List[str], updated_by: str) -> Dict[str, Any]:
        cleaned_actor = actor.strip().lower()
        if not cleaned_actor:
            raise ValueError("Actor cannot be empty.")
        valid_tenants: List[str] = []
        for t in allowed_tenants:
            st = sanitize_tenant_id(t)
            if not st:
                raise ValueError(f"Invalid tenant identifier: '{t}'.")
            if st not in valid_tenants:
                valid_tenants.append(st)
        record = {
            "actor": cleaned_actor,
            "allowed_tenants": valid_tenants,
            "updated_by": updated_by,
        }
        self._store.save(self._actor_key(cleaned_actor), record)
        return record

    def list_memberships(self) -> List[Dict[str, Any]]:
        return self._store.list_all()


def get_trusted_tenants_for_identity(
    identity: AuthIdentity,
    membership_store: Optional[TenantMembershipStore] = None,
) -> List[str]:
    """Return ordered list of trusted tenant IDs for an authenticated identity."""
    tenants: List[str] = []

    def _add(val: Optional[str]) -> None:
        st = sanitize_tenant_id(val)
        if st and st not in tenants:
            tenants.append(st)

    # 1. Verified claims from JWT or server-side BrowserSession
    _add(identity.tenant_id)
    for t in identity.allowed_tenants:
        _add(t)

    # 2. Server-side environment mapping: AUTH_ALLOWED_TENANTS_<ACTOR>
    actor_clean = _SAFE_ACTOR_ENV_RE.sub("_", identity.actor.strip()).upper()
    env_raw = os.environ.get(f"AUTH_ALLOWED_TENANTS_{actor_clean}", "").strip()
    if env_raw:
        for item in env_raw.split(","):
            _add(item)

    # 3. Server-side persisted membership store
    if membership_store is not None:
        for item in membership_store.get_allowed_tenants(identity.actor):
            _add(item)

    return tenants


def resolve_tenant_context(
    identity: AuthIdentity,
    requested_tenant: Optional[str] = None,
    membership_store: Optional[TenantMembershipStore] = None,
    fail_closed: bool = True,
) -> Optional[str]:
    """Resolve and validate the active tenant_id for an authenticated request.

    Never trusts `requested_tenant` unless it is in the identity's trusted
    tenant list (or the caller is a platform admin explicitly authorized for
    cross-tenant administration when no tenant restriction blocks it).
    """
    trusted = get_trusted_tenants_for_identity(identity, membership_store=membership_store)

    if requested_tenant is not None and str(requested_tenant).strip():
        req_clean = sanitize_tenant_id(str(requested_tenant))
        if not req_clean:
            raise TenantContextError(
                "Invalid tenant identifier format.",
                reason_code="DENY:INVALID_TENANT_FORMAT",
            )
        if req_clean in trusted:
            return req_clean
        raise TenantContextError(
            f"Cross-tenant access denied for tenant '{req_clean}'.",
            reason_code="DENY:CROSS_TENANT_ACCESS",
        )

    if trusted:
        return trusted[0]

    if fail_closed:
        raise TenantContextError(
            "Tenant identity could not be established from verified claims or server-side mappings.",
            reason_code="DENY:TENANT_UNRESOLVED",
        )
    return None


def is_platform_admin(identity: AuthIdentity) -> bool:
    return any(r in ADMIN_ROLES for r in identity.roles)
