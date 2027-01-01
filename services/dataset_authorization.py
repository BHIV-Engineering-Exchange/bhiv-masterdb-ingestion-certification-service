"""
Dataset-level Ownership, Tenant Isolation, and RBAC Authorization Service.

Security invariants:
- Tenant isolation is enforced on every dataset operation: a principal whose
  resolved tenant context does not match the dataset's owning tenant is denied
  (HTTP 403), even if they hold privileged roles within another tenant.
- Dataset-level permissions are evaluated independently of tenant membership:
  belonging to the owning tenant alone does NOT grant access to a dataset.
- Least-privilege role separation:
  * engineer: read, preview, query, export (only when dataset policy permits)
  * dataset_steward / steward: manage_metadata, manage_certification,
    manage_access ONLY on datasets where the principal is an assigned steward
    or owner
  * admin / bhiv-admin: administrative operations within authorized tenant(s)
- Field-level restrictions strip unauthorized columns before records leave
  the backend.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

from pydantic import BaseModel, Field

from auth.models import ADMIN_ROLES, AuthIdentity, STEWARD_ROLES, normalize_roles
from services.artifact_store import ArtifactStore

ALL_DATASET_OPERATIONS = (
    "read",
    "preview",
    "query",
    "export",
    "stream",
    "manage_metadata",
    "manage_certification",
    "manage_access",
)

ENGINEER_OPERATIONS = frozenset({"read", "preview", "query", "export", "stream"})
STEWARD_OPERATIONS = frozenset(
    {
        "read",
        "preview",
        "query",
        "export",
        "stream",
        "manage_metadata",
        "manage_certification",
        "manage_access",
    }
)
VIEWER_OPERATIONS = frozenset({"read"})


class DatasetAuthorizationError(PermissionError):
    """Raised when a principal is not authorized for the requested dataset operation."""

    def __init__(self, message: str, reason_code: str = "DENY:DATASET_ACCESS_DENIED") -> None:
        super().__init__(message)
        self.reason_code = reason_code


class DatasetPolicy(BaseModel):
    dataset_id: str
    tenant_id: str
    owner: str
    name: Optional[str] = None
    description: Optional[str] = None
    category: str = "general"
    certification_status: str = "REGISTERED"
    stewards: List[str] = Field(default_factory=list)
    allowed_roles: List[str] = Field(default_factory=lambda: ["engineer", "dataset_steward", "steward", "bhiv-admin", "admin"])
    allowed_actors: List[str] = Field(default_factory=list)
    denied_actors: List[str] = Field(default_factory=list)
    allowed_operations: List[str] = Field(default_factory=lambda: ["read", "preview", "query", "export"])
    allowed_fields: Optional[List[str]] = None
    restricted_fields: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_by: str = "system"


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason_code: str
    access_level: str
    permitted_operations: List[str]
    restricted_fields: List[str]
    allowed_fields: Optional[List[str]]


class DatasetAuthorizationService:
    """Persists and evaluates dataset-level ownership, tenant, and RBAC policies."""

    def __init__(self, store: Optional[Any] = None, store_dir: str = "dataset_policies_store") -> None:
        self._store = store or ArtifactStore(reports_dir=store_dir)

    def get_policy(self, dataset_id: str) -> Optional[DatasetPolicy]:
        raw = self._store.load(dataset_id)
        if not isinstance(raw, dict):
            return None
        return DatasetPolicy(**raw)

    def upsert_policy(self, policy: DatasetPolicy) -> DatasetPolicy:
        policy.updated_at = datetime.now(timezone.utc).isoformat()
        self._store.save(policy.dataset_id, policy.model_dump(mode="json"))
        return policy

    def list_policies(self) -> List[DatasetPolicy]:
        items = []
        for raw in self._store.list_all():
            if isinstance(raw, dict) and raw.get("dataset_id") and raw.get("tenant_id"):
                items.append(DatasetPolicy(**raw))
        return items

    def _effective_role_operations(
        self,
        identity: AuthIdentity,
        policy: DatasetPolicy,
    ) -> tuple[Set[str], str]:
        actor_lower = identity.actor.strip().lower()
        roles_lower = normalize_roles(identity.roles)
        admin_lower = normalize_roles(ADMIN_ROLES)
        steward_lower = normalize_roles(STEWARD_ROLES)

        is_admin = bool(roles_lower & admin_lower)
        is_owner = actor_lower == policy.owner.strip().lower()
        is_assigned_steward = bool(roles_lower & steward_lower) and (
            is_owner or actor_lower in {s.strip().lower() for s in policy.stewards}
        )
        is_engineer = "engineer" in roles_lower or "operator" in roles_lower
        is_explicit_actor = actor_lower in {a.strip().lower() for a in policy.allowed_actors}
        policy_roles_lower = {r.strip().lower() for r in policy.allowed_roles}
        has_allowed_role = bool(roles_lower & policy_roles_lower)

        if is_admin:
            return set(ALL_DATASET_OPERATIONS), "ADMIN"
        if is_assigned_steward or is_owner:
            allowed_ops = set(policy.allowed_operations) | {"manage_metadata", "manage_certification", "manage_access"}
            return allowed_ops & set(STEWARD_OPERATIONS), "STEWARD"
        if not (is_explicit_actor or has_allowed_role):
            return set(), "NONE"
        if is_engineer:
            return set(policy.allowed_operations) & set(ENGINEER_OPERATIONS), "ENGINEER"
        if is_explicit_actor:
            return set(policy.allowed_operations) & set(ENGINEER_OPERATIONS), "AUTHORIZED_USER"
        return set(policy.allowed_operations) & set(VIEWER_OPERATIONS), "VIEWER"

    def authorize(
        self,
        *,
        identity: AuthIdentity,
        tenant_id: str,
        dataset_id: str,
        operation: str,
        allowed_tenants: Optional[List[str]] = None,
    ) -> AuthorizationDecision:
        policy = self.get_policy(dataset_id)
        if policy is None:
            raise DatasetAuthorizationError(
                f"No authorization policy registered for dataset '{dataset_id}'.",
                reason_code="DENY:DATASET_POLICY_MISSING",
            )

        tenant_set = set(allowed_tenants or [tenant_id])
        if policy.tenant_id not in tenant_set:
            raise DatasetAuthorizationError(
                f"Cross-tenant access denied for dataset '{dataset_id}'.",
                reason_code="DENY:CROSS_TENANT_DATASET_ACCESS",
            )

        actor_lower = identity.actor.strip().lower()
        if actor_lower in {d.strip().lower() for d in policy.denied_actors}:
            raise DatasetAuthorizationError(
                f"Actor '{identity.actor}' is explicitly denied access to dataset '{dataset_id}'.",
                reason_code="DENY:ACTOR_EXPLICITLY_DENIED",
            )

        permitted_ops, access_level = self._effective_role_operations(identity, policy)
        if operation not in permitted_ops:
            raise DatasetAuthorizationError(
                f"Actor '{identity.actor}' lacks '{operation}' permission for dataset '{dataset_id}'.",
                reason_code=f"DENY:INSUFFICIENT_DATASET_PERMISSION:{operation.upper()}",
            )

        return AuthorizationDecision(
            allowed=True,
            reason_code="ALLOW:DATASET_AUTHORIZED",
            access_level=access_level,
            permitted_operations=sorted(permitted_ops),
            restricted_fields=list(policy.restricted_fields),
            allowed_fields=list(policy.allowed_fields) if policy.allowed_fields is not None else None,
        )

    @staticmethod
    def filter_record_fields(
        record: Dict[str, Any],
        decision: AuthorizationDecision,
    ) -> Dict[str, Any]:
        """Strip restricted fields and enforce allowed_fields projection."""
        if not isinstance(record, dict):
            return {}
        if decision.access_level in ("ADMIN", "STEWARD"):
            return dict(record)
        restricted = set(decision.restricted_fields)
        allowed = set(decision.allowed_fields) if decision.allowed_fields is not None else None
        filtered: Dict[str, Any] = {}
        for k, v in record.items():
            if k in restricted:
                continue
            if allowed is not None and k not in allowed:
                continue
            filtered[k] = v
        return filtered
