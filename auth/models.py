"""
Auth — data models.
"""
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

ADMIN_ROLES = {"bhiv-admin", "admin"}
OPERATOR_ROLES = {"operator", "bcaes-editor", "ingest:operator", "engineer"}
VIEWER_ROLES = {"viewer", "dashboard-viewer", "ecosystem-reader"}
ADMIN_ROLES = {"bhiv-admin", "admin", "ADMIN"}
OPERATOR_ROLES = {"operator", "bcaes-editor", "ingest:operator", "engineer", "FOREST_OFFICER"}
VIEWER_ROLES = {"viewer", "dashboard-viewer", "ecosystem-reader", "FIELD_AGENT"}

# Explicit mapping of roles to permissions / scopes
ROLE_PERMISSIONS: Dict[str, List[str]] = {
    "bhiv-admin": ["*"],
    "admin": ["*"],
    "ADMIN": ["*"],
    "operator": ["masterdb:capabilities:read", "masterdb:catalog:read", "masterdb:ingest:operator"],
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
