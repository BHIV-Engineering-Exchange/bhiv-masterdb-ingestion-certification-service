"""
Auth — data models.
"""
from typing import Dict, Iterable, List, Optional, Set

from pydantic import BaseModel, Field

ADMIN_ROLES = {"bhiv-admin", "admin", "ADMIN"}
STEWARD_ROLES = {"dataset_steward", "steward"}
OPERATOR_ROLES = {"operator", "bcaes-editor", "ingest:operator", "engineer", "FOREST_OFFICER", "dataset_steward", "steward"}
VIEWER_ROLES = {"viewer", "dashboard-viewer", "ecosystem-reader", "FIELD_AGENT"}
EXTRA_FORBIDDEN_RS256_ROLES = {"masterdb_admin", "governor", "ansh_gov_lead"}


def normalize_roles(roles: Optional[Iterable[str]]) -> Set[str]:
    """Return stripped lowercase role names from an iterable."""
    return {r.strip().lower() for r in (roles or []) if isinstance(r, str) and r.strip()}


def get_privileged_roles_lower(include_rs256_extras: bool = False) -> Set[str]:
    """Return normalized lowercase privileged roles derived from ADMIN_ROLES and OPERATOR_ROLES."""
    base = ADMIN_ROLES | OPERATOR_ROLES
    if include_rs256_extras:
        base = base | EXTRA_FORBIDDEN_RS256_ROLES
    return normalize_roles(base)


def find_privileged_roles(roles: Optional[Iterable[str]], include_rs256_extras: bool = False) -> Set[str]:
    """Return normalized privileged roles present in the supplied role iterable."""
    return normalize_roles(roles) & get_privileged_roles_lower(include_rs256_extras=include_rs256_extras)


# Explicit mapping of roles to permissions / scopes
ROLE_PERMISSIONS: Dict[str, List[str]] = {
    "bhiv-admin": ["*"],
    "admin": ["*"],
    "ADMIN": ["*"],
    "operator": ["masterdb:capabilities:read", "masterdb:catalog:read", "masterdb:ingest:operator"],
    "engineer": [
        "masterdb:capabilities:read",
        "masterdb:catalog:read",
        "masterdb:datasets:read",
        "masterdb:datasets:preview",
        "masterdb:datasets:query",
        "masterdb:datasets:export",
    ],
    "dataset_steward": [
        "masterdb:capabilities:read",
        "masterdb:catalog:read",
        "masterdb:datasets:read",
        "masterdb:datasets:preview",
        "masterdb:datasets:query",
        "masterdb:datasets:export",
        "masterdb:datasets:manage_metadata",
        "masterdb:datasets:manage_certification",
        "masterdb:datasets:manage_access",
    ],
    "steward": [
        "masterdb:capabilities:read",
        "masterdb:catalog:read",
        "masterdb:datasets:read",
        "masterdb:datasets:preview",
        "masterdb:datasets:query",
        "masterdb:datasets:export",
        "masterdb:datasets:manage_metadata",
        "masterdb:datasets:manage_certification",
        "masterdb:datasets:manage_access",
    ],
    "bcaes-editor": ["masterdb:capabilities:read", "masterdb:catalog:read"],
    "ingest:operator": ["masterdb:capabilities:read"],
    "ecosystem-reader": ["masterdb:capabilities:read"],
    "FOREST_OFFICER": ["masterdb:capabilities:read", "masterdb:forest:read"],
    "FIELD_AGENT": ["masterdb:field:report"],
    "viewer": [],
    "dashboard-viewer": [],
}


class TokenRequest(BaseModel):
    actor: str = Field(..., min_length=1)
    roles: List[str] = Field(default_factory=list)
    scopes: Optional[List[str]] = None
    password: Optional[str] = None


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: Optional[str] = None
    roles: Optional[List[str]] = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    actor: str
    roles: List[str]
    scopes: List[str] = Field(default_factory=list)
    expires_at: str


class AuthIdentity(BaseModel):
    actor: str
    roles: List[str] = Field(default_factory=list)
    scopes: List[str] = Field(default_factory=list)
    entitlements: List[str] = Field(default_factory=list)
    auth_method: str = "RS256"
    issuer: Optional[str] = None
    is_tantra_verified: bool = False
    jti: Optional[str] = None
    is_service_identity: bool = False
    evaluator_id: Optional[str] = None
    decision_sub: Optional[str] = None
    policy_reference: Optional[str] = None
    trace_id: Optional[str] = None
    execution_id: Optional[str] = None
    tenant_id: Optional[str] = None
    allowed_tenants: List[str] = Field(default_factory=list)

    def has_scope(self, required_scope: str) -> bool:
        """Check if identity possesses the required scope or admin privilege."""
        # 1. Admin roles have all permissions
        if any(r in ADMIN_ROLES for r in self.roles):
            return True
        # 2. Wildcard in explicit scopes
        if "*" in self.scopes:
            return True
        # 3. Explicit scope match
        if required_scope in self.scopes:
            return True
        # 4. Check if any assigned role possesses the required scope
        for role in self.roles:
            role_scopes = ROLE_PERMISSIONS.get(role, [])
            if "*" in role_scopes or required_scope in role_scopes:
                return True
        return False
