"""
Security Middleware & Role-Based Access Control
================================================
Task ID: T-GOV-F01
Candidate: Ansh Gupta (Product Governance: BHIV)
Authority: MasterDB Governance & Constitutional Controls

This module provides complete error boundary protection, role-based authorization,
token authentication, and replay prevention for the MasterDB Convergence API.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set
from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from auth.dependencies import get_identity
from auth.models import AuthIdentity
from auth.service import log_security_decision

logger = logging.getLogger("masterdb.security")

# In-memory storage for token replay prevention
_SPENT_TOKENS: Set[str] = set()
_TOKEN_METADATA: Dict[str, Dict[str, Any]] = {}


class UserRole(str, Enum):
    """Authorized roles for MasterDB Governance platform."""
    GOVERNOR = "governor"
    AUDITOR = "auditor"
    STEWARD = "steward"
    CONSUMER = "consumer"
    MASTERDB_ADMIN = "masterdb_admin"
    ANSH_GOV_LEAD = "ansh_gov_lead"
    ANSH_AUDIT_LEAD = "ansh_audit_lead"
    REVIEWER = "reviewer"
    OPERATOR = "operator"
    PARIKSHAK_EVALUATOR = "parikshak_evaluator"


class SecurityError(Exception):
    """Base exception for security-related rejections."""
    def __init__(self, message: str, status_code: int = status.HTTP_401_UNAUTHORIZED):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class TokenReplayError(SecurityError):
    """Raised when an authentication or verification token is replayed."""
    def __init__(self, token: str):
        super().__init__(f"Token replay detected: {token[:8]}... has already been consumed", status_code=status.HTTP_409_CONFLICT)
        self.token = token


class RoleUnauthorizedError(SecurityError):
    """Raised when a role lacks sufficient privileges for the operation."""
    def __init__(self, required_roles: List[str], current_role: Optional[str]):
        super().__init__(
            f"Unauthorized role: '{current_role}'. Required one of: {required_roles}",
            status_code=status.HTTP_403_FORBIDDEN
        )


def register_used_token(token: str, metadata: Optional[Dict[str, Any]] = None) -> bool:
    """
    Registers a token as spent to prevent replay attacks.
    Returns True if successfully registered, or raises TokenReplayError if already spent.
    """
    if not token or len(token.strip()) < 8:
        raise SecurityError("Invalid token format for registration", status_code=status.HTTP_400_BAD_REQUEST)
        
    cleaned = token.strip()
    if cleaned in _SPENT_TOKENS:
        logger.warning(f"Replay attack prevented for token: {cleaned[:8]}...")
        raise TokenReplayError(cleaned)
        
    _SPENT_TOKENS.add(cleaned)
    if metadata:
        _TOKEN_METADATA[cleaned] = {
            **metadata,
            "registered_at": time.time(),
        }
    return True


def is_token_spent(token: str) -> bool:
    """Checks whether a token has already been marked as spent."""
    return token.strip() in _SPENT_TOKENS


def reset_spent_tokens() -> None:
    """Resets the spent tokens memory (useful for testing suites)."""
    _SPENT_TOKENS.clear()
    _TOKEN_METADATA.clear()


def _sanitize_request_path(path: str) -> str:
    """Redact raw grant tokens from URL paths before returning or logging errors."""
    return re.sub(r"grant-[A-Za-z0-9_-]+", "[REDACTED_GRANT_TOKEN]", str(path))


class ErrorBoundaryMiddleware(BaseHTTPMiddleware):
    """
    Zero unhandled 500 exceptions middleware.
    Catches all internal runtime exceptions, unhandled parse errors,
    and returns deterministic structured JSON responses.
    """
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        trace_id = str(uuid.uuid4())
        safe_path = _sanitize_request_path(request.url.path)
        try:
            response = await call_next(request)
            response.headers["X-Trace-ID"] = trace_id
            return response
        except HTTPException as http_exc:
            safe_detail = _sanitize_request_path(http_exc.detail) if isinstance(http_exc.detail, str) else http_exc.detail
            logger.info(f"HTTPException [{http_exc.status_code}] on {safe_path}: {safe_detail}")
            return JSONResponse(
                status_code=http_exc.status_code,
                content={
                    "status": "error",
                    "error_type": "HTTPException",
                    "status_code": http_exc.status_code,
                    "detail": safe_detail,
                    "trace_id": trace_id,
                    "path": safe_path,
                },
                headers={"X-Trace-ID": trace_id}
            )
        except SecurityError as sec_exc:
            safe_message = _sanitize_request_path(sec_exc.message)
            logger.warning(f"SecurityError [{sec_exc.status_code}] on {safe_path}: {safe_message}")
            return JSONResponse(
                status_code=sec_exc.status_code,
                content={
                    "status": "error",
                    "error_type": type(sec_exc).__name__,
                    "status_code": sec_exc.status_code,
                    "detail": safe_message,
                    "trace_id": trace_id,
                    "path": safe_path,
                },
                headers={"X-Trace-ID": trace_id}
            )
        except Exception as exc:  # Catch-all boundary for unhandled exceptions
            logger.error(f"ErrorBoundary caught unhandled exception on {safe_path}: {_sanitize_request_path(str(exc))}", exc_info=True)
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content={
                    "status": "error",
                    "error_type": "InternalServerError",
                    "status_code": 500,
                    "detail": "An internal boundary error occurred. Protected by ErrorBoundaryMiddleware.",
                    "error_message": _sanitize_request_path(str(exc)),
                    "trace_id": trace_id,
                    "path": safe_path,
                },
                headers={"X-Trace-ID": trace_id}
            )


def require_role(allowed_roles: List[UserRole]) -> Callable:
    """
    FastAPI dependency factory enforcing role authorization from a cryptographically
    verified AuthIdentity. Never trusts X-Role, X-User-Role, raw Authorization
    substrings, or unauthenticated default roles.
    """
    allowed_values = {r.value.lower() for r in allowed_roles}

    async def _role_checker(
        identity: AuthIdentity = Depends(get_identity),
    ) -> str:
        identity_roles = {
            r.strip().lower()
            for r in (identity.roles or [])
            if isinstance(r, str) and r.strip()
        }

        if UserRole.MASTERDB_ADMIN.value in allowed_values and (
            "bhiv-admin" in identity_roles or "admin" in identity_roles
        ):
            return UserRole.MASTERDB_ADMIN.value

        matched = identity_roles & allowed_values
        if matched:
            return sorted(matched)[0]

        log_security_decision(
            logger=logger,
            outcome="DENY",
            reason_code="DENY:INSUFFICIENT_ROLE",
            policy_reference="governance.security.middleware.require_role",
            actor_reference=identity.actor,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Forbidden: roles {sorted(identity_roles)} not in allowed roles {sorted(allowed_values)}",
        )

    return _role_checker
