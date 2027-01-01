"""
Server-side opaque browser session store & SSO configuration helpers.

Uses MASTERDB's confirmed human-user SSO contract (Pravesh SSO: GET /me with
`blackhole_token` / `bhiv_token`) without inventing unconfirmed OIDC/PKCE
endpoints or exposing raw JWTs to browser JavaScript.

Security invariants:
- Browser receives only an opaque random session ID in an HttpOnly cookie
  (`masterdb_session`) plus a separate non-HttpOnly CSRF token (`masterdb_csrf`)
  for double-submit verification on unsafe HTTP methods (`POST`, `PUT`, `PATCH`,
  `DELETE`).
- Roles are assigned strictly server-side from configured role mappings and
  explicit non-privileged defaults. Privileged roles are NEVER accepted from
  browser payloads or unverified claims.
- Open redirects and redirect loops are rejected by `sanitize_next_path()`.
- When Pravesh SSO URLs are unset, browser SSO endpoints fail closed (HTTP 503)
  instead of falling back to fake or hardcoded authentication.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hmac
import os
import re
import secrets
import threading
import time
from typing import Dict, List, Optional
from urllib.parse import urlparse

from auth.models import AuthIdentity, find_privileged_roles
from services.vajra.schema import is_production_env

SESSION_COOKIE_NAME = "masterdb_session"
CSRF_COOKIE_NAME = "masterdb_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"
UNSAFE_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_DEFAULT_SESSION_TTL_SECONDS = 3600
_SAFE_ACTOR_ENV_RE = re.compile(r"[^A-Za-z0-9_]")
_DISALLOWED_NEXT_PREFIXES = ("/auth/sso/login", "/auth/sso/callback", "/auth/logout")


@dataclass(frozen=True)
class BrowserSession:
    session_id: str
    csrf_token: str
    actor: str
    email: Optional[str]
    roles: List[str]
    scopes: List[str]
    entitlements: List[str]
    provider: str
    created_at: float
    expires_at: float
    issuer: str = "pravesh-sso"
    tenant_id: Optional[str] = None
    allowed_tenants: List[str] = field(default_factory=list)
    extra: Dict[str, str] = field(default_factory=dict)

    def to_identity(self) -> AuthIdentity:
        return AuthIdentity(
            actor=self.actor,
            roles=list(self.roles),
            scopes=list(self.scopes),
            entitlements=list(self.entitlements),
            auth_method="SSO_SESSION",
            issuer=self.issuer,
            is_tantra_verified=False,
            is_service_identity=False,
            tenant_id=self.tenant_id,
            allowed_tenants=list(self.allowed_tenants),
        )

    def to_public_dict(self) -> Dict[str, object]:
        return {
            "authenticated": True,
            "actor": self.actor,
            "email": self.email,
            "roles": list(self.roles),
            "scopes": list(self.scopes),
            "auth_method": "SSO_SESSION",
            "provider": self.provider,
            "issuer": self.issuer,
            "tenant_id": self.tenant_id,
            "allowed_tenants": list(self.allowed_tenants),
            "expires_at": datetime.fromtimestamp(self.expires_at, tz=timezone.utc).isoformat(),
            "csrf_token": self.csrf_token,
        }


class BrowserSessionStore:
    """Thread-safe server-side opaque session registry with TTL expiry."""

    def __init__(self, ttl_seconds: Optional[int] = None) -> None:
        env_ttl = os.environ.get("AUTH_SESSION_TTL_SECONDS", "").strip()
        if ttl_seconds is not None:
            self._ttl_seconds = max(60, int(ttl_seconds))
        elif env_ttl.isdigit():
            self._ttl_seconds = max(60, int(env_ttl))
        else:
            self._ttl_seconds = _DEFAULT_SESSION_TTL_SECONDS
        self._lock = threading.Lock()
        self._sessions: Dict[str, BrowserSession] = {}

    @property
    def ttl_seconds(self) -> int:
        return self._ttl_seconds

    def create_session(
        self,
        *,
        actor: str,
        roles: List[str],
        scopes: Optional[List[str]] = None,
        entitlements: Optional[List[str]] = None,
        email: Optional[str] = None,
        provider: str = "pravesh",
        issuer: str = "pravesh-sso",
        tenant_id: Optional[str] = None,
        allowed_tenants: Optional[List[str]] = None,
        ttl_seconds: Optional[int] = None,
        now: Optional[float] = None,
    ) -> BrowserSession:
        created = time.time() if now is None else float(now)
        ttl = self._ttl_seconds if ttl_seconds is None else max(1, int(ttl_seconds))
        norm_allowed = [t.strip() for t in (allowed_tenants or []) if isinstance(t, str) and t.strip()]
        norm_tenant = tenant_id.strip() if isinstance(tenant_id, str) and tenant_id.strip() else (norm_allowed[0] if norm_allowed else None)
        if norm_tenant and norm_tenant not in norm_allowed:
            norm_allowed.insert(0, norm_tenant)
        session = BrowserSession(
            session_id=secrets.token_urlsafe(32),
            csrf_token=secrets.token_urlsafe(32),
            actor=actor.strip(),
            email=email.strip() if email and email.strip() else None,
            roles=list(roles),
            scopes=list(scopes or []),
            entitlements=list(entitlements or []),
            provider=provider,
            issuer=issuer,
            tenant_id=norm_tenant,
            allowed_tenants=norm_allowed,
            created_at=created,
            expires_at=created + ttl,
        )
        with self._lock:
            self._purge_expired_unlocked(created)
            self._sessions[session.session_id] = session
        return session

    def get_session(self, session_id: Optional[str], now: Optional[float] = None) -> Optional[BrowserSession]:
        if not session_id or not isinstance(session_id, str):
            return None
        check_now = time.time() if now is None else float(now)
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            if check_now >= session.expires_at:
                self._sessions.pop(session_id, None)
                return None
            return session

    def revoke_session(self, session_id: Optional[str]) -> bool:
        if not session_id or not isinstance(session_id, str):
            return False
        with self._lock:
            return self._sessions.pop(session_id, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()

    def _purge_expired_unlocked(self, now: float) -> None:
        expired = [sid for sid, sess in self._sessions.items() if now >= sess.expires_at]
        for sid in expired:
            del self._sessions[sid]


def verify_csrf_token(expected: str, supplied: Optional[str]) -> bool:
    """Constant-time CSRF token comparison."""
    if not expected or not supplied or not isinstance(supplied, str):
        return False
    return hmac.compare_digest(expected.encode("utf-8"), supplied.strip().encode("utf-8"))


def sanitize_next_path(next_path: Optional[str], default: str = "/live-datasets/registry") -> str:
    """Allow only safe same-origin relative paths and block auth redirect loops."""
    if not next_path or not isinstance(next_path, str):
        return default
    candidate = next_path.strip()
    if not candidate or len(candidate) > 512:
        return default
    if any(ch in candidate for ch in ("\r", "\n", "\x00", "\\")):
        return default
    parsed = urlparse(candidate)
    if parsed.scheme or parsed.netloc:
        return default
    if not candidate.startswith("/") or candidate.startswith("//"):
        return default
    path_lower = parsed.path.lower()
    if any(path_lower == p or path_lower.startswith(p + "/") for p in _DISALLOWED_NEXT_PREFIXES):
        return default
    return candidate


def _validate_external_http_url(raw_url: str) -> Optional[str]:
    text = (raw_url or "").strip()
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        return None
    if is_production_env() and parsed.scheme != "https":
        return None
    return text


def get_sso_config() -> Dict[str, Optional[str]]:
    """Read confirmed Pravesh SSO configuration strictly from environment variables."""
    api_url = _validate_external_http_url(
        os.environ.get("PRAVESH_AUTH_API_URL") or os.environ.get("AUTH_API_URL") or ""
    )
    login_url = _validate_external_http_url(
        os.environ.get("AUTH_SSO_LOGIN_URL") or os.environ.get("PRAVESH_LOGIN_URL") or ""
    )
    logout_url = _validate_external_http_url(
        os.environ.get("AUTH_SSO_LOGOUT_URL") or os.environ.get("PRAVESH_LOGOUT_URL") or ""
    )
    required_app = (os.environ.get("AUTH_SSO_REQUIRED_APP") or "masterdb").strip() or "masterdb"
    return {
        "provider": "pravesh",
        "api_url": api_url,
        "login_url": login_url,
        "logout_url": logout_url,
        "required_app": required_app,
    }


def resolve_sso_roles(actor: str, idp_roles: Optional[List[str]] = None) -> List[str]:
    """Map an authenticated SSO user to trusted, least-privilege MASTERDB roles.

    Browser-supplied roles are never passed here. IdP roles cannot self-escalate
    to MASTERDB privileged roles unless explicitly allowed by server-side env
    configuration (`AUTH_SSO_ROLES_<ACTOR>` / `AUTH_SSO_ALLOW_IDP_ADMIN`).
    """
    actor_clean = actor.strip().lower()
    env_key = f"AUTH_SSO_ROLES_{_SAFE_ACTOR_ENV_RE.sub('_', actor_clean).upper()}"
    env_roles_raw = (os.environ.get(env_key) or "").strip()
    if env_roles_raw:
        mapped = [r.strip() for r in env_roles_raw.split(",") if r.strip()]
        if mapped:
            return mapped

    allow_idp_priv = (os.environ.get("AUTH_SSO_ALLOW_IDP_ADMIN") or "").strip().lower() in ("1", "true", "yes")
    safe_roles: List[str] = []
    for role in idp_roles or []:
        if not isinstance(role, str) or not role.strip():
            continue
        cleaned = role.strip()
        if not allow_idp_priv and find_privileged_roles([cleaned], include_rs256_extras=True):
            continue
        if cleaned not in safe_roles:
            safe_roles.append(cleaned)

    if not safe_roles:
        return ["viewer", "ecosystem-reader"]
    if "viewer" not in safe_roles and "ecosystem-reader" not in safe_roles:
        safe_roles.append("ecosystem-reader")
    return safe_roles


def get_cookie_settings() -> Dict[str, object]:
    """Return secure cookie flags appropriate to the active runtime environment."""
    prod = is_production_env()
    secure_env = (os.environ.get("AUTH_COOKIE_SECURE") or "").strip().lower()
    if secure_env in ("1", "true", "yes"):
        secure = True
    elif secure_env in ("0", "false", "no") and not prod:
        secure = False
    else:
        secure = prod

    samesite = (os.environ.get("AUTH_COOKIE_SAMESITE") or "lax").strip().lower()
    if samesite not in ("lax", "strict", "none"):
        samesite = "lax"
    if samesite == "none" and not secure:
        # Browsers reject SameSite=None without Secure.
        samesite = "lax"
    return {"secure": secure, "samesite": samesite}
