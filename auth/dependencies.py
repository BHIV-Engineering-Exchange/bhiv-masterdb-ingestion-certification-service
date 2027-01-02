"""FastAPI dependency wiring for auth. Kept separate from auth/service.py so the service class has no FastAPI import and stays unit-testable on its own."""
import logging
import os
import re
from typing import Dict, Optional, Tuple

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from auth.browser_session import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    UNSAFE_HTTP_METHODS,
    verify_csrf_token,
)
from auth.models import AuthIdentity, find_privileged_roles
from services.vajra.schema import is_production_env
from auth.sarathi_registry import POLICY_OPERATION_MAP, SarathiAuthorizationError
from auth.sarathi_replay import SarathiReplayError, SarathiReplayStorageError
from auth.service import AuthService, AuthTokenError, log_security_decision

# Route-level Sarathi service identity policy, operation, and write-replay bindings.
# Service identities are denied on any unmapped route (fail closed).
_SARATHI_ROUTE_BINDINGS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("GET", "/production/health", ("masterdb.read@v1",)),
    ("GET", "/production/audit", ("masterdb.vajra.audit.read@v1",)),
    ("GET", "/tantra/capabilities/", ("masterdb.read@v1", "masterdb.capabilities.read@v1")),
    ("GET", "/tantra/capabilities", ("masterdb.read@v1", "masterdb.capabilities.read@v1")),
    ("POST", "/tantra/access/request", ("masterdb.tantra.access.request@v1",)),
    ("POST", "/access/request", ("masterdb.tantra.access.request@v1",)),
    ("POST", "/capabilities/access/request", ("masterdb.tantra.access.request@v1",)),
    ("GET", "/cmo/workflows", ("masterdb.cmo.workflows.read@v1",)),
    ("POST", "/cmo/workflows", ("masterdb.cmo.workflows.write@v1",)),
    ("PATCH", "/cmo/workflows/", ("masterdb.cmo.workflows.write@v1",)),
    ("POST", "/pravah/events", ("masterdb.pravah.events.write@v1",)),
    ("GET", "/pravah/ledger", ("masterdb.pravah.ledger.read@v1",)),
    ("GET", "/pravah/events/", ("masterdb.pravah.ledger.read@v1",)),
    ("GET", "/pravah/state/", ("masterdb.pravah.ledger.read@v1",)),
    ("GET", "/vajra/intelligence/events", ("masterdb.vajra.read@v1",)),
    ("GET", "/vajra/intelligence/permissions/status", ("masterdb.vajra.read@v1",)),
    ("GET", "/vajra/users/", ("masterdb.vajra.read@v1",)),
    ("GET", "/vajra/wallets/", ("masterdb.vajra.read@v1",)),
    ("POST", "/vajra/wallets", ("masterdb.vajra.write@v1",)),
    ("GET", "/vajra/transactions/", ("masterdb.vajra.read@v1",)),
    ("POST", "/vajra/transactions", ("masterdb.vajra.write@v1",)),
    ("PATCH", "/vajra/transactions/", ("masterdb.vajra.write@v1",)),
    ("GET", "/vajra/permissions", ("masterdb.vajra.permissions.read@v1",)),
    ("POST", "/vajra/permissions", ("masterdb.vajra.permissions.write@v1",)),
    ("GET", "/vajra/audit/verify", ("masterdb.vajra.audit.read@v1",)),
    ("GET", "/vajra/audit", ("masterdb.vajra.audit.read@v1",)),
    ("POST", "/vajra/audit", ("masterdb.vajra.audit.write@v1",)),
)


def _sanitize_request_path(path: str) -> str:
    """Redact raw grant tokens from URL paths before emitting security decision logs."""
    return re.sub(r"grant-[A-Za-z0-9_-]+", "[REDACTED_GRANT_TOKEN]", str(path))


def _match_sarathi_route_policies(method: str, path: str) -> Optional[Tuple[str, ...]]:
    m = (method or "GET").upper()
    p = path or "/"
    if m == "POST" and p.startswith("/tantra/capabilities/") and p.endswith("/retrieve"):
        return ("masterdb.tantra.retrieve@v1",)
    for rule_method, prefix, policies in _SARATHI_ROUTE_BINDINGS:
        if m != rule_method:
            continue
        if prefix.endswith("/") and p.startswith(prefix):
            return policies
        if p == prefix or p.startswith(prefix + "/"):
            return policies
    return None


def _enforce_sarathi_service_policy(request: Optional[Request], identity: AuthIdentity, active_auth: AuthService) -> None:
    if not identity.is_service_identity or request is None:
        return
    if getattr(request.state, "_sarathi_policy_checked", False):
        return
    method = getattr(request, "method", "GET")
    path = getattr(getattr(request, "url", None), "path", "")
    safe_path = _sanitize_request_path(path)
    policy = identity.policy_reference or ""
    allowed_policies = _match_sarathi_route_policies(method, path)
    if not allowed_policies:
        log_security_decision(
            logger=logger,
            outcome="DENY",
            reason_code="DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE",
            policy_reference=policy or safe_path,
            actor_reference=identity.actor,
            correlation_id=identity.trace_id,
            trace_id=identity.trace_id,
            execution_id=identity.execution_id,
            jti=identity.jti,
        )
        raise HTTPException(status_code=403, detail="DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE")
    if policy not in allowed_policies:
        log_security_decision(
            logger=logger,
            outcome="DENY",
            reason_code="DENY:POLICY_MISMATCH",
            policy_reference=policy or safe_path,
            actor_reference=identity.actor,
            correlation_id=identity.trace_id,
            trace_id=identity.trace_id,
            execution_id=identity.execution_id,
            jti=identity.jti,
        )
        raise HTTPException(
            status_code=403,
            detail=f"DENY:POLICY_MISMATCH: Route requires one of {list(allowed_policies)}, got '{policy}'",
        )
    meta: Dict[str, object] = POLICY_OPERATION_MAP.get(policy, {})
    req_op = str(meta.get("operation") or "") or None
    try:
        active_auth._sarathi_registry.authorize_caller(
            evaluator_id=identity.evaluator_id or identity.actor,
            policy_reference=policy,
            required_operation=req_op,
        )
    except SarathiAuthorizationError as exc:
        log_security_decision(
            logger=logger,
            outcome="DENY",
            reason_code="DENY:SARATHI_POLICY_DENIED",
            policy_reference=policy or path,
            actor_reference=identity.actor,
            correlation_id=identity.trace_id,
            trace_id=identity.trace_id,
            execution_id=identity.execution_id,
            jti=identity.jti,
        )
        raise HTTPException(status_code=403, detail=f"DENY:SARATHI_POLICY_DENIED: {exc}") from exc

    is_grant_create = method.upper() == "POST" and path in (
        "/tantra/access/request",
        "/access/request",
        "/capabilities/access/request",
    )
    is_retrieve_read = (
        method.upper() == "POST"
        and path.startswith("/tantra/capabilities/")
        and path.endswith("/retrieve")
    )
    is_write = bool(meta.get("is_write", False)) or is_grant_create or (
        method.upper() in ("POST", "PUT", "PATCH", "DELETE") and not is_retrieve_read
    )
    if is_write:
        try:
            active_auth._get_replay_store().record_write_decision(
                decision_sub=identity.decision_sub or identity.actor,
                jti=identity.jti or "",
                evaluator_id=identity.evaluator_id or identity.actor,
            )
        except SarathiReplayError as exc:
            log_security_decision(
                logger=logger,
                outcome="DENY",
                reason_code="DENY:REPLAY",
                policy_reference=policy or path,
                actor_reference=identity.actor,
                correlation_id=identity.trace_id,
                trace_id=identity.trace_id,
                execution_id=identity.execution_id,
                jti=identity.jti,
            )
            raise HTTPException(status_code=401, detail=f"DENY:REPLAY: {exc}") from exc
        except SarathiReplayStorageError as exc:
            raise HTTPException(status_code=401, detail=f"DENY:REPLAY_STORAGE_UNAVAILABLE: {exc}") from exc
    log_security_decision(
        logger=logger,
        outcome="ALLOW",
        reason_code="ALLOW:SARATHI_POLICY_AUTHORIZED",
        policy_reference=policy or path,
        actor_reference=identity.actor,
        correlation_id=identity.trace_id,
        trace_id=identity.trace_id,
        execution_id=identity.execution_id,
        jti=identity.jti,
    )
    request.state._sarathi_policy_checked = True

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
                path = _sanitize_request_path(request.url.path)
            except Exception:
                path = "auth.get_identity"

        if credentials is None:
            session_id = request.cookies.get(SESSION_COOKIE_NAME) if request is not None else None
            if session_id:
                import main
                session_store = getattr(main, "browser_session_store", None)
                session = session_store.get_session(session_id) if session_store is not None else None
                if session is None:
                    log_security_decision(
                        logger=logger,
                        outcome="DENY",
                        reason_code="DENY:SESSION_EXPIRED_OR_INVALID",
                        policy_reference=path,
                        actor_reference="anonymous",
                        correlation_id=cid,
                    )
                    raise HTTPException(status_code=401, detail="DENY:SESSION_EXPIRED_OR_INVALID")
                method = (getattr(request, "method", "GET") or "GET").upper()
                if method in UNSAFE_HTTP_METHODS:
                    supplied_csrf = request.headers.get(CSRF_HEADER_NAME)
                    if not verify_csrf_token(session.csrf_token, supplied_csrf):
                        log_security_decision(
                            logger=logger,
                            outcome="DENY",
                            reason_code="DENY:CSRF_INVALID",
                            policy_reference=path,
                            actor_reference=session.actor,
                            correlation_id=cid,
                        )
                        raise HTTPException(status_code=403, detail="DENY:CSRF_INVALID")
                identity = session.to_identity()
                request.state._decoded_identity = identity
                request.state._browser_session = session
                log_security_decision(
                    logger=logger,
                    outcome="ALLOW",
                    reason_code="ALLOW:VERIFIED_SSO_SESSION",
                    policy_reference=path,
                    actor_reference=identity.actor,
                    correlation_id=cid,
                )
                return identity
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
            import main
            active_auth = getattr(main, "auth_service", auth_service)
            if request is not None and getattr(request.state, "_decoded_identity", None) is not None:
                identity = request.state._decoded_identity
                _enforce_sarathi_service_policy(request, identity, active_auth)
                return identity
            identity = active_auth.decode_token(credentials.credentials)
            _enforce_sarathi_service_policy(request, identity, active_auth)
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
    is_prod = is_production_env()
    admin_actors = set() if is_prod else {
        a.strip().lower()
        for a in os.environ.get("AUTH_ADMIN_ACTORS", "admin,bhiv-admin,ops,kavy").split(",")
        if a.strip()
    }
    if not find_privileged_roles(identity.roles) and (identity.actor.lower() not in admin_actors):
        raise HTTPException(status_code=403, detail="DENY:INSUFFICIENT_ROLE")
    return identity


def require_pravah_event_writer(identity: AuthIdentity = Depends(get_identity)) -> AuthIdentity:
    """Allow privileged human admin/operator OR narrowly scoped Sarathi service writer (never grants admin role)."""
    if identity.is_service_identity:
        if identity.policy_reference != "masterdb.pravah.events.write@v1":
            raise HTTPException(
                status_code=403,
                detail="DENY:POLICY_MISMATCH: Service caller requires masterdb.pravah.events.write@v1.",
            )
        return identity
    return require_admin_operator(identity)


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
                path = _sanitize_request_path(request.url.path)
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

