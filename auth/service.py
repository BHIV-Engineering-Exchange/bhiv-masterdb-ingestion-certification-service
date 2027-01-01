"""
Auth — JWT issuance and verification.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Dict, List, Optional
import uuid

import jwt

from auth.models import AuthIdentity
from auth.sarathi_registry import POLICY_OPERATION_MAP, SarathiAuthorizationError, SarathiCallerRegistry
from auth.sarathi_replay import (
    SarathiReplayError,
    SarathiReplayStorageError,
    SarathiReplayStore,
    get_sarathi_replay_store,
)
from security.public_key import (
    load_rsa_public_key,
    normalize_rsa_public_key_text,
    parse_pinned_ed25519_keys,
    validate_sarathi_kid,
)

logger = logging.getLogger("masterdb.auth")

# ---------------------------------------------------------------------------
# Configuration – algorithm selection (environment controlled)
# ---------------------------------------------------------------------------
_JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "RS256").upper()
_ALLOWED_SINGLE_ALGORITHMS = {"RS256", "EDDSA", "HS256"}


def _parse_configured_algorithms(raw_alg: Optional[str]) -> set:
    text = (raw_alg or "RS256").strip().upper()
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts or any(p not in _ALLOWED_SINGLE_ALGORITHMS for p in parts):
        raise RuntimeError(f"Unsupported JWT_ALGORITHM={raw_alg}")
    return set(parts)


_CONFIGURED_ALGORITHMS = _parse_configured_algorithms(_JWT_ALGORITHM)

# The constant used by the rest of the module – we keep the old name for backward
# compatibility but force it to reflect the configured algorithm.
_ALGORITHM = _JWT_ALGORITHM

_DEFAULT_EXPIRY_MINUTES = 60
_SARATHI_DEFAULT_ISSUER = "https://sarathi.bhiv.internal/authority"
_SARATHI_DEFAULT_AUDIENCE = "masterdb"
_SARATHI_MAX_LIFETIME_SECONDS = 60
_SARATHI_LEEWAY_SECONDS = 5
_SAFE_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")


class AuthTokenError(Exception):
    """Raised for a missing, malformed, expired, or badly-signed token."""


def log_security_decision(
    logger: logging.Logger,
    outcome: str,
    reason_code: str,
    policy_reference: str,
    actor_reference: Optional[str] = None,
    correlation_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    execution_id: Optional[str] = None,
    jti: Optional[str] = None,
) -> Dict[str, Any]:
    """Structured security decision logger following MASTERDB audit conventions."""
    cid = correlation_id or trace_id or uuid.uuid4().hex
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "correlation_id": cid,
        "request_id": cid,
        "outcome": outcome,
        "reason_code": reason_code,
        "policy_reference": policy_reference,
        "actor_reference": actor_reference or "anonymous",
    }
    if trace_id:
        record["trace_id"] = trace_id
    if execution_id:
        record["execution_id"] = execution_id
    if jti:
        record["jti"] = jti
    msg = json.dumps(record, sort_keys=True)
    if outcome == "DENY":
        logger.warning("SECURITY_DECISION: %s", msg)
    else:
        logger.info("SECURITY_DECISION: %s", msg)
    return record


def validate_rsa_public_key(key_material: str) -> None:
    """Validate an authoritative RSA >=2048-bit public key (PEM or base64 DER SPKI)."""
    if not isinstance(key_material, str) or not normalize_rsa_public_key_text(key_material):
        raise RuntimeError("Authoritative RS256 public key is empty.")
    try:
        load_rsa_public_key(key_material)
    except ValueError as exc:
        msg = str(exc).lower()
        if "2048" in msg:
            raise RuntimeError(f"Authoritative RS256 public key has insufficient key size (< 2048 bits): {exc}") from exc
        raise RuntimeError(f"Authoritative RS256 public key is malformed or invalid: {exc}") from exc
    except Exception as exc:
        raise RuntimeError(f"Authoritative RS256 public key is malformed or invalid: {exc}") from exc


class AuthService:
    def __init__(
        self,
        secret_key: Optional[str] = None,
        expiry_minutes: Optional[int] = None,
        public_key_pem: Optional[str] = None,
        sarathi_pinned_keys: Optional[str] = None,
        sarathi_issuer: Optional[str] = None,
        sarathi_audience: Optional[str] = None,
        sarathi_registry: Optional[SarathiCallerRegistry] = None,
        sarathi_replay_store: Optional[SarathiReplayStore] = None,
    ) -> None:
        self._public_key_pem = public_key_pem
        if not self._public_key_pem:
            raw_env_pubkey = os.environ.get("AUTH_JWT_PUBLIC_KEY") or ""
            env_pubkey = normalize_rsa_public_key_text(raw_env_pubkey) if raw_env_pubkey.strip() else ""
            if env_pubkey:
                self._public_key_pem = env_pubkey
            else:
                key_path = os.environ.get("AUTH_JWT_PUBLIC_KEY_PATH")
                if key_path and os.path.exists(key_path):
                    try:
                        with open(key_path, "r", encoding="utf-8") as fh:
                            self._public_key_pem = normalize_rsa_public_key_text(fh.read())
                    except Exception as exc:
                        logger.warning("Could not read AUTH_JWT_PUBLIC_KEY_PATH: %s", exc)

        env_secret = (os.environ.get("AUTH_JWT_SECRET") or os.environ.get("JWT_SECRET") or "").strip()
        env_mode = (
            os.environ.get("ENVIRONMENT")
            or os.environ.get("APP_ENV")
            or os.environ.get("MASTERDB_ENV")
            or ""
        ).strip().lower()
        is_production = env_mode in ("production", "prod")

        # 1. Enforce production has a configured secret before algorithm check
        if is_production and not (secret_key or env_secret):
            raise RuntimeError(
                "AUTH_JWT_SECRET must be configured in production mode. "
                "Refusing to start with an ephemeral random secret."
            )

        # 2. Enforce production rejects HS256 configuration
        configured_alg = os.environ.get("JWT_ALGORITHM")
        configured_algs = _parse_configured_algorithms(configured_alg) if configured_alg else {"RS256"}
        self._configured_algs = configured_algs
        if is_production and "HS256" in configured_algs:
            raise RuntimeError("Production environment must use RS256 or EdDSA algorithm for JWTs")

        # 2b. Load Sarathi EdDSA pinned keys, issuer, audience, caller registry, and replay store
        self._sarathi_issuer = (
            sarathi_issuer or os.environ.get("AUTH_SARATHI_ISSUER") or _SARATHI_DEFAULT_ISSUER
        ).strip()
        self._sarathi_audience = (
            sarathi_audience or os.environ.get("AUTH_SARATHI_AUDIENCE") or _SARATHI_DEFAULT_AUDIENCE
        ).strip()

        raw_sarathi_keys = sarathi_pinned_keys
        if not raw_sarathi_keys:
            raw_sarathi_keys = (os.environ.get("AUTH_SARATHI_PINNED_KEYS") or "").strip()
            if not raw_sarathi_keys:
                sarathi_keys_path = (os.environ.get("AUTH_SARATHI_PINNED_KEYS_PATH") or "").strip()
                if sarathi_keys_path:
                    if not os.path.exists(sarathi_keys_path):
                        raise RuntimeError(
                            f"AUTH_SARATHI_PINNED_KEYS_PATH file does not exist: {sarathi_keys_path}"
                        )
                    with open(sarathi_keys_path, "r", encoding="utf-8") as fh:
                        raw_sarathi_keys = fh.read().strip()

        try:
            self._sarathi_pinned_keys = parse_pinned_ed25519_keys(raw_sarathi_keys)
        except ValueError as exc:
            raise RuntimeError(f"Authoritative Sarathi Ed25519 pinned keys are invalid: {exc}") from exc

        sarathi_raw_flag = (os.environ.get("AUTH_SARATHI_ENABLED") or "").strip().lower()
        sarathi_flag = sarathi_raw_flag in ("1", "true", "yes")
        if sarathi_raw_flag in ("0", "false", "no"):
            self._sarathi_enabled = "EDDSA" in configured_algs
        else:
            self._sarathi_enabled = bool(
                "EDDSA" in configured_algs or sarathi_flag or sarathi_pinned_keys
            )

        self._sarathi_registry = sarathi_registry if sarathi_registry is not None else SarathiCallerRegistry.from_env()
        self._sarathi_replay_store = sarathi_replay_store

        # 3. Enforce production has authoritative asymmetric public key(s)
        if is_production:
            if "RS256" in configured_algs:
                if not self._public_key_pem:
                    raise RuntimeError("AUTH_JWT_PUBLIC_KEY or AUTH_JWT_PUBLIC_KEY_PATH must be configured in production mode.")
                try:
                    validate_rsa_public_key(self._public_key_pem)
                except RuntimeError as exc:
                    msg = str(exc).lower()
                    if "insufficient" in msg or "2048" in msg:
                        raise RuntimeError(f"Authoritative RS256 public key has insufficient key size: {exc}") from exc
                    raise RuntimeError(f"Authoritative RS256 public key is malformed or invalid: {exc}") from exc
                except Exception as exc:
                    raise RuntimeError(f"Authoritative RS256 public key is malformed or invalid: {exc}") from exc

            if ("EDDSA" in configured_algs or sarathi_flag) and not self._sarathi_pinned_keys:
                raise RuntimeError("AUTH_SARATHI_PINNED_KEYS or AUTH_SARATHI_PINNED_KEYS_PATH must be configured when EdDSA is enabled in production.")
            if self._sarathi_enabled and sarathi_replay_store is None:
                from services.vajra.schema import resolve_vajra_database_url
                replay_db_url = resolve_vajra_database_url(
                    database_url=os.environ.get("MASTERDB_DATABASE_URL"),
                    storage_dir=os.environ.get("MASTERDB_STORAGE_DIR"),
                )
                if replay_db_url.startswith("sqlite"):
                    raise RuntimeError(
                        "Production Sarathi EdDSA requires a shared PostgreSQL database "
                        "(MASTERDB_DATABASE_URL), not SQLite."
                    )

        if secret_key is not None:
            if not str(secret_key).strip():
                raise RuntimeError("JWT secret key cannot be empty.")
            self._secret_key = secret_key
        elif env_secret:
            self._secret_key = env_secret
        else:
            if is_production:
                raise RuntimeError(
                    "AUTH_JWT_SECRET must be configured in production mode. "
                    "Refusing to start with an ephemeral random secret."
                )
            self._secret_key = secrets.token_hex(32)
            logger.warning(
                "AUTH_JWT_SECRET not set — generated a random per-process secret (non-production mode only). "
                "Tokens issued by this process instance will not validate after a "
                "restart or against any other process/worker. Set AUTH_JWT_SECRET "
                "in the environment before treating this as production-hardened."
            )

        if expiry_minutes is not None:
            self._expiry_minutes = expiry_minutes
        else:
            env_expiry = os.environ.get("AUTH_JWT_EXPIRY_MINUTES") or os.environ.get("JWT_EXPIRATION")
            try:
                self._expiry_minutes = int(env_expiry) if env_expiry else _DEFAULT_EXPIRY_MINUTES
            except ValueError:
                self._expiry_minutes = _DEFAULT_EXPIRY_MINUTES

        # Thread-safe token revocation registry
        self._revocation_lock = threading.Lock()
        self._revoked_tokens: set = set()
        self._revocation_store_path = os.environ.get("AUTH_REVOCATION_STORE_PATH")
        if not self._revocation_store_path:
            storage_root = os.environ.get("MASTERDB_STORAGE_DIR")
            if storage_root:
                self._revocation_store_path = os.path.join(storage_root, "revoked_tokens.json")
        self._load_revocations()

    @staticmethod
    def _compute_token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _load_revocations(self) -> None:
        if self._revocation_store_path and os.path.exists(self._revocation_store_path):
            try:
                with open(self._revocation_store_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                    if isinstance(data, list):
                        self._revoked_tokens = set(data)
            except Exception as exc:
                logger.warning("Could not load token revocations from %s: %s", self._revocation_store_path, exc)

    def _save_revocations(self) -> None:
        if self._revocation_store_path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self._revocation_store_path)), exist_ok=True)
                with open(self._revocation_store_path, "w", encoding="utf-8") as fh:
                    json.dump(sorted(list(self._revoked_tokens)), fh, indent=2)
            except Exception as exc:
                logger.warning("Could not persist token revocations to %s: %s", self._revocation_store_path, exc)

    def revoke_token(self, token_or_jti: str, reason: str = "") -> None:
        """Revoke a token by jti, full token string, or token hash."""
        if not token_or_jti or not str(token_or_jti).strip():
            raise AuthTokenError("Token or JTI to revoke cannot be empty.")
        val = token_or_jti.strip()
        with self._revocation_lock:
            # If it looks like a JWT (header.payload.signature), compute hash and inspect jti
            if val.count(".") == 2:
                self._revoked_tokens.add(self._compute_token_hash(val))
                try:
                    unverified = jwt.decode(val, options={"verify_signature": False})
                    jti = unverified.get("jti")
                    if jti:
                        self._revoked_tokens.add(str(jti))
                except Exception:
                    pass
            else:
                self._revoked_tokens.add(val)
            self._save_revocations()

        log_security_decision(
            logger=logger,
            outcome="ALLOW",
            reason_code="ALLOW:TOKEN_REVOKED",
            policy_reference="auth.service.revoke_token",
            actor_reference=val[:16],
        )

    def is_token_revoked(self, jti: Optional[str] = None, token: Optional[str] = None) -> bool:
        """Check if a token or jti is in the revocation ledger."""
        with self._revocation_lock:
            if jti and str(jti) in self._revoked_tokens:
                return True
            if token and self._compute_token_hash(token) in self._revoked_tokens:
                return True
        return False

    @property
    def is_production(self) -> bool:
        env_mode = (
            os.environ.get("ENVIRONMENT")
            or os.environ.get("APP_ENV")
            or os.environ.get("MASTERDB_ENV")
            or ""
        ).strip().lower()
        return env_mode in ("production", "prod")

    @property
    def public_key_pem(self) -> Optional[str]:
        return self._public_key_pem

    @public_key_pem.setter
    def public_key_pem(self, value: Optional[str]) -> None:
        self._public_key_pem = value.strip() if value else None

    def resolve_roles(self, actor: str, is_admin: bool = False) -> List[str]:
        """Resolves trusted server-side roles for an actor from environment configuration or defaults.

        Privileged roles (bhiv-admin, admin) are NEVER granted based solely on caller-controlled
        actor names. They require verified administrative credentials (is_admin=True).
        """
        actor_clean = actor.strip().lower()

        if is_admin:
            return ["bhiv-admin", "operator", "admin", "ingest:operator", "bcaes-editor"]

        # 1. Environment variable override for specific actor, e.g. AUTH_ROLES_KAVY="operator,ingest:relationaldb"
        env_key = f"AUTH_ROLES_{re.sub(r'[^A-Za-z0-9_]', '_', actor_clean).upper()}"
        if os.environ.get(env_key):
            assigned = [r.strip() for r in os.environ[env_key].split(",") if r.strip()]
            # Privileged roles cannot be granted via actor-name environment mapping without admin credentials
            safe_roles = [r for r in assigned if r not in {"bhiv-admin", "admin", "ADMIN"}]
            if safe_roles:
                return safe_roles

        # 2. Configured operator actors list (if explicitly set in environment, no default fallback)
        operator_actors_env = os.environ.get("AUTH_OPERATOR_ACTORS", "").strip()
        if operator_actors_env:
            operator_actors_clean = [a.strip().lower() for a in operator_actors_env.split(",") if a.strip()]
            if actor_clean in operator_actors_clean:
                return ["operator", "bcaes-editor", "ingest:operator"]

        # Default standard roles for normal actors
        return ["viewer", "dashboard-viewer"]

    def authenticate(
        self, actor: str, password: Optional[str] = None, roles: Optional[List[str]] = None
    ) -> tuple:
        """Authenticate actor/credentials and return (token, expires_at_iso, assigned_roles).

        Fails closed if authentication password environment variables are not configured.
        Caller-supplied roles are ignored; roles are assigned only via verified server-side mechanisms.
        """
        if self.is_production:
            raise AuthTokenError("Local token issuance is prohibited in production mode.")

        if not (os.environ.get("AUTH_JWT_SECRET") or os.environ.get("JWT_SECRET")):
            raise AuthTokenError("AUTH_JWT_SECRET is not explicitly configured; refusing fallback.")

        if not actor or not str(actor).strip():
            raise AuthTokenError("Actor/username cannot be empty.")

        actor_clean = actor.strip().lower()

        allowed_actors_env = os.environ.get("AUTH_ALLOWED_ACTORS")
        if allowed_actors_env is None:
            raise AuthTokenError("AUTH_ALLOWED_ACTORS must be configured for local token issuance.")
        allowed_actors = [a.strip().lower() for a in allowed_actors_env.split(",") if a.strip()]
        if actor_clean not in allowed_actors:
            raise AuthTokenError(f"Actor '{actor}' is not authorized for local token issuance.")

        auth_pw = os.environ.get("AUTH_PASSWORD") or os.environ.get("MASTERDB_AUTH_PASSWORD")
        admin_pw = os.environ.get("ADMIN_PASSWORD")

        if not auth_pw and not admin_pw:
            log_security_decision(
                logger=logger,
                outcome="DENY",
                reason_code="DENY:SERVER_AUTH_NOT_CONFIGURED",
                policy_reference="auth.service.authenticate",
                actor_reference=actor,
            )
            raise AuthTokenError(
                "Authentication is not configured on the server. Privileged token issuance requires a configured server authentication password."
            )

        is_admin_auth = False
        authenticated = False

        admin_actors = os.environ.get("AUTH_ADMIN_ACTORS", "admin,bhiv-admin,ops,kavy").split(",")
        admin_actors_clean = [a.strip().lower() for a in admin_actors if a.strip()]

        if admin_pw and password and hmac.compare_digest(str(password), str(admin_pw)):
            authenticated = True
            if actor_clean in admin_actors_clean:
                is_admin_auth = True
        elif auth_pw and password and hmac.compare_digest(str(password), str(auth_pw)):
            if not admin_pw and actor_clean in admin_actors_clean:
                log_security_decision(
                    logger=logger,
                    outcome="DENY",
                    reason_code="DENY:MISSING_ADMIN_PASSWORD",
                    policy_reference="auth.service.authenticate",
                    actor_reference=actor,
                )
                raise AuthTokenError("DENY:MISSING_ADMIN_PASSWORD")
            authenticated = True

        if not authenticated:
            log_security_decision(
                logger=logger,
                outcome="DENY",
                reason_code="DENY:INVALID_CREDENTIALS",
                policy_reference="auth.service.authenticate",
                actor_reference=actor,
            )
            raise AuthTokenError("Invalid credentials.")

        # Ignore caller-supplied roles for public authentication; obtain trusted server-side roles
        trusted_roles = self.resolve_roles(actor, is_admin=is_admin_auth)
        token, expires_at = self.issue_token(actor.strip(), trusted_roles)
        log_security_decision(
            logger=logger,
            outcome="ALLOW",
            reason_code="ALLOW:AUTHENTICATED",
            policy_reference="auth.service.authenticate",
            actor_reference=actor,
        )
        return token, expires_at, trusted_roles

    def issue_token(
        self,
        actor: str,
        roles: Optional[List[str]] = None,
        scopes: Optional[List[str]] = None,
        expiry_minutes: Optional[int] = None,
        jti: Optional[str] = None,
    ) -> tuple:
        """Returns (token, expires_at_iso)."""
        if not actor or not str(actor).strip():
            raise AuthTokenError("Token actor/subject cannot be empty.")

        exp_minutes = expiry_minutes if expiry_minutes is not None else self._expiry_minutes
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=exp_minutes)
        token_jti = jti or uuid.uuid4().hex
        payload = {
            "sub": str(actor).strip(),
            "roles": roles or [],
            "scopes": scopes or [],
            "iss": "masterdb-local",
            "aud": "masterdb",
            "exp": expires_at,
            "iat": datetime.now(timezone.utc),
            "jti": token_jti,
        }
        token = jwt.encode(payload, self._secret_key, algorithm="HS256")
        return token, expires_at.isoformat()

    def issue_rs256_token(
        self,
        actor: str,
        private_key_pem: str,
        roles: Optional[List[str]] = None,
        scopes: Optional[List[str]] = None,
        expiry_minutes: Optional[int] = None,
        issuer: str = "masterdb",
        audience: str = "masterdb",
        jti: Optional[str] = None,
    ) -> tuple:
        """Issues an RS256 token signed by the provided authoritative private key."""
        if not actor or not str(actor).strip():
            raise AuthTokenError("Token actor/subject cannot be empty.")
        if not private_key_pem or not str(private_key_pem).strip():
            raise AuthTokenError("Private key cannot be empty.")

        exp_minutes = expiry_minutes if expiry_minutes is not None else self._expiry_minutes
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=exp_minutes)
        token_jti = jti or uuid.uuid4().hex
        payload = {
            "sub": str(actor).strip(),
            "roles": roles or [],
            "scopes": scopes or [],
            "iss": issuer,
            "aud": audience,
            "exp": expires_at,
            "iat": now,
            "nbf": now - timedelta(seconds=2),
            "jti": token_jti,
        }
        token = jwt.encode(payload, private_key_pem, algorithm="RS256")
        return token, expires_at.isoformat()

    def _get_replay_store(self) -> SarathiReplayStore:
        if self._sarathi_replay_store is not None:
            return self._sarathi_replay_store
        return get_sarathi_replay_store()

    @staticmethod
    def _validate_safe_identifier(value: Any, field_name: str) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str) or not _SAFE_TRACE_ID_RE.fullmatch(value):
            raise AuthTokenError(f"Invalid characters or length in {field_name}.")
        return value

    @staticmethod
    def _extract_tenant_claims(payload: Dict[str, Any]) -> tuple:
        from auth.tenant import sanitize_tenant_id

        raw_tenant = payload.get("tenant_id") or payload.get("sarathi:tenant_id")
        tenant_id = sanitize_tenant_id(raw_tenant) if isinstance(raw_tenant, str) else None
        raw_allowed = payload.get("allowed_tenants") or payload.get("tenants") or payload.get("sarathi:allowed_tenants") or []
        allowed: List[str] = []
        if isinstance(raw_allowed, str):
            raw_allowed = [x.strip() for x in raw_allowed.split(",") if x.strip()]
        if isinstance(raw_allowed, list):
            for item in raw_allowed:
                st = sanitize_tenant_id(item) if isinstance(item, str) else None
                if st and st not in allowed:
                    allowed.append(st)
        if tenant_id and tenant_id not in allowed:
            allowed.insert(0, tenant_id)
        if not tenant_id and allowed:
            tenant_id = allowed[0]
        return tenant_id, allowed

    def _decode_sarathi_eddsa_token(
        self,
        token: str,
        unverified_header: Dict[str, Any],
        required_policy: Optional[str] = None,
        required_operation: Optional[str] = None,
        is_write: bool = False,
        consume_replay: bool = True,
        now: Optional[float] = None,
    ) -> AuthIdentity:
        if not self._sarathi_enabled or not self._sarathi_pinned_keys:
            raise AuthTokenError("Sarathi EdDSA authentication is not configured.")

        raw_kid = unverified_header.get("kid")
        try:
            kid = validate_sarathi_kid(raw_kid)
        except ValueError as exc:
            raise AuthTokenError(f"Sarathi token kid is missing or invalid: {exc}") from exc

        pinned_key = self._sarathi_pinned_keys.get(kid)
        if pinned_key is None:
            raise AuthTokenError(f"Unknown Sarathi signing key kid: {kid}")

        try:
            payload = jwt.decode(
                token,
                pinned_key,
                algorithms=["EdDSA"],
                issuer=self._sarathi_issuer,
                audience=self._sarathi_audience,
                leeway=_SARATHI_LEEWAY_SECONDS,
                options={
                    "require": ["exp", "nbf", "iat", "iss", "aud", "jti", "sub"],
                    "verify_exp": False,
                    "verify_nbf": False,
                },
            )
        except jwt.InvalidTokenError as exc:
            raise AuthTokenError(f"Sarathi token is invalid or badly signed: {exc}") from exc

        try:
            iat = float(payload["iat"])
            nbf = float(payload["nbf"])
            exp = float(payload["exp"])
        except (TypeError, ValueError, KeyError) as exc:
            raise AuthTokenError("Sarathi token timestamps are invalid.") from exc

        if nbf != iat:
            raise AuthTokenError("Sarathi token nbf must equal iat.")
        if exp <= iat or (exp - iat) > _SARATHI_MAX_LIFETIME_SECONDS:
            raise AuthTokenError("Sarathi token lifetime exceeds 60 seconds or is non-positive.")

        check_now = time.time() if now is None else float(now)
        if not (nbf - _SARATHI_LEEWAY_SECONDS <= check_now <= exp + _SARATHI_LEEWAY_SECONDS):
            raise AuthTokenError("Sarathi token is expired or not yet valid.")

        sub = payload.get("sub")
        jti = payload.get("jti")
        if not isinstance(sub, str) or not sub.strip():
            raise AuthTokenError("Sarathi token is missing a valid decision sub.")
        if not isinstance(jti, str) or not jti.strip():
            raise AuthTokenError("Sarathi token is missing a valid jti.")

        if payload.get("sarathi:verdict") != "ALLOW":
            raise AuthTokenError("Sarathi token verdict must be exactly ALLOW.")

        trace_id = self._validate_safe_identifier(payload.get("sarathi:trace_id"), "sarathi:trace_id")
        execution_id = self._validate_safe_identifier(payload.get("sarathi:execution_id"), "sarathi:execution_id")

        if self.is_token_revoked(jti=jti, token=token):
            log_security_decision(
                logger=logger,
                outcome="DENY",
                reason_code="DENY:REVOKED_TOKEN",
                policy_reference="auth.service._decode_sarathi_eddsa_token",
                actor_reference=str(payload.get("sarathi:evaluator_id") or "unknown"),
            )
            raise AuthTokenError("Token has been revoked.")

        evaluator_id = payload.get("sarathi:evaluator_id")
        policy_ref = payload.get("sarathi:policy_reference")
        try:
            caller = self._sarathi_registry.authorize_caller(
                evaluator_id=evaluator_id,
                policy_reference=policy_ref,
                required_policy=required_policy,
                required_operation=required_operation,
            )
        except SarathiAuthorizationError as exc:
            raise AuthTokenError(str(exc)) from exc

        if consume_replay:
            try:
                self._get_replay_store().consume_token(
                    jti=jti,
                    decision_sub=sub,
                    evaluator_id=caller.evaluator_id,
                    expires_at=exp + _SARATHI_LEEWAY_SECONDS,
                    is_write=bool(is_write),
                    now=check_now,
                )
            except SarathiReplayError as exc:
                raise AuthTokenError(f"DENY:REPLAY: {exc}") from exc
            except SarathiReplayStorageError as exc:
                raise AuthTokenError(f"DENY:REPLAY_STORAGE_UNAVAILABLE: {exc}") from exc

            log_security_decision(
                logger=logger,
                outcome="ALLOW",
                reason_code="ALLOW:VERIFIED_SARATHI_IDENTITY",
                policy_reference=str(policy_ref),
                actor_reference=caller.evaluator_id,
                correlation_id=trace_id,
                trace_id=trace_id,
                execution_id=execution_id,
                jti=jti.strip(),
            )
        tenant_id, allowed_tenants = self._extract_tenant_claims(payload)
        return AuthIdentity(
            actor=caller.evaluator_id,
            roles=list(caller.roles),
            scopes=list(caller.scopes),
            entitlements=list(caller.entitlements),
            auth_method="EdDSA",
            issuer=self._sarathi_issuer,
            is_tantra_verified=True,
            jti=jti.strip(),
            is_service_identity=True,
            evaluator_id=caller.evaluator_id,
            decision_sub=sub.strip(),
            policy_reference=str(policy_ref).strip(),
            trace_id=trace_id,
            execution_id=execution_id,
            tenant_id=tenant_id,
            allowed_tenants=allowed_tenants,
        )

    def decode_token(
        self,
        token: str,
        required_policy: Optional[str] = None,
        required_operation: Optional[str] = None,
        is_write: bool = False,
        consume_replay: bool = True,
        now: Optional[float] = None,
    ) -> AuthIdentity:
        if not token or not str(token).strip():
            raise AuthTokenError("Token cannot be empty.")

        try:
            unverified_header = jwt.get_unverified_header(token)
            alg = unverified_header.get("alg")
        except Exception as exc:
            raise AuthTokenError("Token is invalid or badly signed.") from exc

        env_alg = os.environ.get("JWT_ALGORITHM")
        active_algs = _parse_configured_algorithms(env_alg) if env_alg else self._configured_algs

        if alg == "EdDSA":
            sarathi_raw_now = (os.environ.get("AUTH_SARATHI_ENABLED") or "").strip().lower()
            if sarathi_raw_now in ("0", "false", "no") and "EDDSA" not in active_algs:
                raise AuthTokenError("EdDSA algorithm is disabled by JWT_ALGORITHM configuration.")
            if env_alg and "EDDSA" not in active_algs and sarathi_raw_now not in ("1", "true", "yes") and not self._sarathi_enabled:
                raise AuthTokenError("EdDSA algorithm is disabled by JWT_ALGORITHM configuration.")
            if not env_alg and not self._sarathi_enabled:
                raise AuthTokenError("EdDSA algorithm is disabled by JWT_ALGORITHM configuration.")
            return self._decode_sarathi_eddsa_token(
                token=token,
                unverified_header=unverified_header,
                required_policy=required_policy,
                required_operation=required_operation,
                is_write=is_write,
                consume_replay=consume_replay,
                now=now,
            )

        if alg == "RS256":
            if "RS256" not in active_algs:
                raise AuthTokenError("RS256 algorithm is disabled by JWT_ALGORITHM configuration.")
            public_key = self._public_key_pem or os.environ.get("AUTH_JWT_PUBLIC_KEY")
            if not public_key:
                raise AuthTokenError("Asymmetric RS256 token received but AUTH_JWT_PUBLIC_KEY is not configured.")
            decode_opts: Dict[str, Any] = {"verify_aud": False, "verify_nbf": True}
            if self.is_production:
                decode_opts["require"] = ["exp", "iss", "aud", "sub", "jti"]
            try:
                rsa_public_key = load_rsa_public_key(public_key)
                payload = jwt.decode(
                    token,
                    rsa_public_key,
                    algorithms=["RS256"],
                    options=decode_opts,
                )
            except jwt.ExpiredSignatureError as exc:
                raise AuthTokenError("Token has expired.") from exc
            except jwt.ImmatureSignatureError as exc:
                raise AuthTokenError(f"Token is not yet valid (nbf/iat): {exc}") from exc
            except jwt.InvalidTokenError as exc:
                raise AuthTokenError(f"Token is invalid or badly signed: {exc}") from exc
            except (TypeError, ValueError) as exc:
                raise AuthTokenError(f"RS256 public key is invalid: {exc}") from exc

            # Revocation check
            jti = payload.get("jti")
            if self.is_token_revoked(jti=jti, token=token):
                sub_claim = payload.get("sub", "unknown")
                log_security_decision(
                    logger=logger,
                    outcome="DENY",
                    reason_code="DENY:REVOKED_TOKEN",
                    policy_reference="auth.service.decode_token",
                    actor_reference=str(sub_claim),
                )
                raise AuthTokenError("Token has been revoked.")

            # iat skew validation (>300s in future)
            iat = payload.get("iat")
            if iat is not None:
                iat_ts = iat.timestamp() if isinstance(iat, datetime) else float(iat)
                if iat_ts > time.time() + 300:
                    raise AuthTokenError("Token issued in the future (iat skew exceeds limit).")

            # sub validation: strictly required, non-empty string, no actor/trace_id fallbacks
            sub = payload.get("sub")
            if not sub or not isinstance(sub, str) or not sub.strip():
                raise AuthTokenError("Token is missing a subject (actor).")

            # iss validation
            iss = payload.get("iss")
            if not isinstance(iss, str) or not iss.strip():
                raise AuthTokenError("Untrusted or missing token issuer: missing")
            if self.is_production and iss == "masterdb-test-fixture":
                raise AuthTokenError("Test token issuer 'masterdb-test-fixture' is prohibited in production mode.")
            if iss == self._sarathi_issuer:
                raise AuthTokenError("Sarathi authority issuer requires EdDSA, not RS256.")

            env_issuers = [x.strip() for x in (os.environ.get("AUTH_ISSUER") or "").split(",") if x.strip()]
            allowed_issuers = set(env_issuers) if env_issuers else {
                "tantra-sarathi", "masterdb", "masterdb-production"
            }
            if not env_issuers and not self.is_production:
                allowed_issuers.update({"masterdb-test-fixture", "masterdb-local"})
            if self.is_production:
                allowed_issuers.discard("masterdb-test-fixture")

            if iss not in allowed_issuers:
                raise AuthTokenError(f"Untrusted or missing token issuer: {iss}")

            # aud validation
            aud = payload.get("aud")
            if not aud:
                raise AuthTokenError("Token is missing required audience claim.")
            if isinstance(aud, str):
                aud_list = [aud]
            elif isinstance(aud, list) and all(isinstance(item, str) for item in aud):
                aud_list = aud
            else:
                raise AuthTokenError("Token audience claim must be a string or a list of strings.")
            env_aud_value = os.environ.get("AUTH_JWT_AUDIENCE") or os.environ.get("AUTH_AUDIENCE") or ""
            env_aud = [x.strip() for x in env_aud_value.split(",") if x.strip()]
            allowed_audiences = set(env_aud) if env_aud else {
                "masterdb", "tantra-bridge", "masterdb-production"
            }
            if not any(a in allowed_audiences for a in aud_list):
                raise AuthTokenError(f"Untrusted or invalid token audience: {aud}")

            # roles validation
            # Parse scopes claim
            raw_scopes = payload.get("scopes") or payload.get("scope") or []
            if isinstance(raw_scopes, str):
                parsed_scopes = [s.strip() for s in raw_scopes.split(" ") if s.strip()]
            elif isinstance(raw_scopes, list):
                parsed_scopes = [str(s).strip() for s in raw_scopes if str(s).strip()]
            else:
                parsed_scopes = []

            # roles validation (either valid roles or valid scopes must be present)
            roles = payload.get("roles")
            if (roles is None or not isinstance(roles, list)) and not parsed_scopes:
                raise AuthTokenError("Token is missing required roles claim.")
            valid_roles = [r for r in (roles or []) if isinstance(r, str) and r.strip()]
            if not valid_roles and not parsed_scopes:
                raise AuthTokenError("Token contains no valid roles.")

            if self.is_production:
                from auth.models import find_privileged_roles
                found_priv = find_privileged_roles(valid_roles, include_rs256_extras=True)
                if found_priv:
                    raise AuthTokenError(
                        f"Legacy RS256 tokens cannot carry privileged roles in production: {sorted(found_priv)}"
                    )
                if not isinstance(jti, str) or not jti.strip():
                    raise AuthTokenError("Production RS256 token is missing required jti claim.")
                if consume_replay:
                    exp_val = payload.get("exp")
                    if exp_val is None:
                        raise AuthTokenError("Production RS256 token is missing required exp claim.")
                    try:
                        self._get_replay_store().consume_token(
                            jti=jti,
                            decision_sub=sub,
                            evaluator_id=f"rs256:{iss}",
                            expires_at=float(exp_val) + _SARATHI_LEEWAY_SECONDS,
                            is_write=False,
                        )
                    except SarathiReplayError as exc:
                        raise AuthTokenError(f"DENY:REPLAY: {exc}") from exc
                    except SarathiReplayStorageError as exc:
                        raise AuthTokenError(f"DENY:REPLAY_STORAGE_UNAVAILABLE: {exc}") from exc

            is_tantra = iss in ("tantra-sarathi", "masterdb-test-fixture", "masterdb", "masterdb-production")
            tenant_id, allowed_tenants = self._extract_tenant_claims(payload)
            return AuthIdentity(
                actor=sub.strip(),
                roles=valid_roles,
                scopes=parsed_scopes,
                auth_method="RS256",
                issuer=iss,
                is_tantra_verified=is_tantra,
                jti=str(jti) if jti else None,
                tenant_id=tenant_id,
                allowed_tenants=allowed_tenants,
            )

        elif alg == "HS256":
            if self.is_production:
                raise AuthTokenError("HS256 symmetric tokens are rejected in production mode.")
            try:
                payload = jwt.decode(token, self._secret_key, algorithms=["HS256"], options={"verify_aud": False})
            except jwt.ExpiredSignatureError as exc:
                raise AuthTokenError("Token has expired.") from exc
            except jwt.InvalidTokenError as exc:
                raise AuthTokenError("Token is invalid or badly signed.") from exc

            # Revocation check
            jti = payload.get("jti")
            if self.is_token_revoked(jti=jti, token=token):
                sub_claim = payload.get("sub", "unknown")
                log_security_decision(
                    logger=logger,
                    outcome="DENY",
                    reason_code="DENY:REVOKED_TOKEN",
                    policy_reference="auth.service.decode_token",
                    actor_reference=str(sub_claim),
                )
                raise AuthTokenError("Token has been revoked.")

            sub = payload.get("sub")
            if not sub or not isinstance(sub, str) or not sub.strip():
                raise AuthTokenError("Token is missing a subject (actor).")

            raw_scopes = payload.get("scopes") or payload.get("scope") or []
            if isinstance(raw_scopes, str):
                parsed_scopes = [s.strip() for s in raw_scopes.split(" ") if s.strip()]
            elif isinstance(raw_scopes, list):
                parsed_scopes = [str(s).strip() for s in raw_scopes if str(s).strip()]
            else:
                parsed_scopes = []

            tenant_id, allowed_tenants = self._extract_tenant_claims(payload)
            return AuthIdentity(
                actor=sub.strip(),
                roles=payload.get("roles", []),
                scopes=parsed_scopes,
                auth_method="HS256",
                issuer=payload.get("iss", "masterdb-local"),
                is_tantra_verified=False,
                jti=str(jti) if jti else None,
                tenant_id=tenant_id,
                allowed_tenants=allowed_tenants,
            )
        else:
            raise AuthTokenError(f"Unsupported algorithm: {alg}")
