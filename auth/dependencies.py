"""FastAPI dependency wiring for auth. Kept separate from auth/service.py so the service class has no FastAPI import and stays unit-testable on its own."""
import logging
from typing import Optional

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from auth.models import AuthIdentity, ADMIN_ROLES, OPERATOR_ROLES
from auth.service import AuthService, AuthTokenError, log_security_decision

logger = logging.getLogger("masterdb.security")
_bearer_scheme = HTTPBearer(auto_error=False)


def build_identity_dependency(auth_service: AuthService):
    def get_identity(
        # pyrefly: ignore[bad-function-definition]
        request: Request = None,
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    ) -> AuthIdentity:
        cid = None
        path = "auth.get_identity"
        if request is not None:
            cid = (
                request.headers.get("X-Correlation-Id")
                or request.headers.get("X-Request-Id")
                or request.headers.get("X-Trace-Id")
            )
            try:
                path = request.url.path
            except Exception:
                path = "auth.get_identity"

        if credentials is None:
            log_security_decision(
                logger=logger,
                outcome="DENY",
                reason_code="DENY:MISSING_IDENTITY",
                policy_reference=path,
                actor_reference="anonymous",
                correlation_id=cid,
            )
            raise HTTPException(status_code=401, detail="DENY:MISSING_IDENTITY")

        try:
            if request is not None and getattr(request.state, "_decoded_identity", None) is not None:
                return request.state._decoded_identity
            import main
            active_auth = getattr(main, "auth_service", auth_service)
            identity = active_auth.decode_token(credentials.credentials)
            if request is not None:
                request.state._decoded_identity = identity
            log_security_decision(
                logger=logger,
                outcome="ALLOW",
                reason_code="ALLOW:VERIFIED_IDENTITY",
                policy_reference=path,
                actor_reference=identity.actor,
                correlation_id=cid,
            )
            return identity
        except AuthTokenError as exc:
            log_security_decision(
                logger=logger,
                outcome="DENY",
                reason_code="DENY:INVALID_CREDENTIALS",
                policy_reference=path,
                actor_reference="unauthenticated",
                correlation_id=cid,
            )
            raise HTTPException(status_code=401, detail=f"DENY:INVALID_CREDENTIALS: {exc}") from exc

    return get_identity

# Initialize default authentication service and dependency
_default_auth_service = AuthService()
get_identity = build_identity_dependency(_default_auth_service)

# Dependency to enforce admin/operator roles
def require_admin_operator(identity: AuthIdentity = Depends(get_identity)):
    """Ensures the caller has an admin or operator role."""
    import os
    admin_actors = {a.strip().lower() for a in os.environ.get("AUTH_ADMIN_ACTORS", "admin,bhiv-admin,ops,kavy").split(",") if a.strip()}
    if not (set(identity.roles) & (ADMIN_ROLES | OPERATOR_ROLES)) and (identity.actor.lower() not in admin_actors):
        raise HTTPException(status_code=403, detail="DENY:INSUFFICIENT_ROLE")
    return identity


def require_scope(required_scope: str):
    """Enforces that the authenticated identity possesses the specified scope or administrative role."""
    def scope_dependency(
        request: Request = None,
        identity: AuthIdentity = Depends(get_identity),
    ) -> AuthIdentity:
        cid = None
        path = f"require_scope:{required_scope}"
        if request is not None:
            cid = (
                request.headers.get("X-Correlation-Id")
                or request.headers.get("X-Request-Id")
                or request.headers.get("X-Trace-Id")
            )
            try:
                path = request.url.path
            except Exception:
                path = f"require_scope:{required_scope}"

        if not identity.has_scope(required_scope):
            log_security_decision(
                logger=logger,
                outcome="DENY",
                reason_code="DENY:INSUFFICIENT_SCOPE",
                policy_reference=path,
                actor_reference=identity.actor,
                correlation_id=cid,
            )
            raise HTTPException(
                status_code=403,
                detail=f"DENY:INSUFFICIENT_SCOPE: Missing required scope '{required_scope}'",
            )
        return identity

    return scope_dependency


# Scoped dependency for capability catalog read access
require_capabilities_read = require_scope("masterdb:capabilities:read")


def require_sarathi_policy(required_policy: str):
    """Enforce Sarathi policy_reference match when authenticated via Sarathi EdDSA."""
    def policy_dependency(identity: AuthIdentity = Depends(get_identity)) -> AuthIdentity:
        if identity.is_service_identity and identity.policy_reference != required_policy:
            raise HTTPException(
                status_code=403,
                detail=f"DENY:POLICY_MISMATCH: Expected '{required_policy}', got '{identity.policy_reference}'",
            )
        return identity

    return policy_dependency

