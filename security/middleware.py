"""Enterprise security middleware: JWT RS256 + replay mitigation."""
import os
import threading
import time
from typing import Any, Dict, List, Optional

import jwt
from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from security.public_key import load_rsa_public_key, normalize_rsa_public_key_text


def _error_response(request: Request, status_code: int, error_type: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"type": error_type, "message": message, "path": str(request.url.path)}},
    )


class ReplayMitigationTable:
    """Thread-safe ledger of consumed JWT jti values."""

    def __init__(self, max_size: int = 10_000) -> None:
        self._table: Dict[str, float] = {}
        self._lock = threading.Lock()
        self._max_size = max_size

    def register(self, jti: str, exp: float) -> bool:
        with self._lock:
            self._cleanup()
            if jti in self._table:
                return False
            self._table[jti] = float(exp)
            if len(self._table) > self._max_size:
                sorted_items = sorted(self._table.items(), key=lambda kv: kv[1])
                self._table = dict(sorted_items[len(sorted_items) // 2:])
            return True

    def _cleanup(self) -> None:
        now = time.time()
        for jti in [k for k, v in self._table.items() if v < now]:
            del self._table[jti]

    def count(self) -> int:
        with self._lock:
            self._cleanup()
            return len(self._table)


class JWTVerificationError(Exception):
    """Token failed RS256 verification."""


class RS256JWTVerifier:
    def __init__(self, public_key_pem: Optional[str] = None) -> None:
        # Load RSA public key; in production require explicit, valid RSA >=2048-bit key configuration
        pem: Optional[str] = normalize_rsa_public_key_text(public_key_pem) if public_key_pem else None
        if not pem:
            raw_env_key = os.environ.get("AUTH_JWT_PUBLIC_KEY", "")
            pem = normalize_rsa_public_key_text(raw_env_key) if raw_env_key.strip() else None
            if not pem:
                key_path = os.environ.get("AUTH_JWT_PUBLIC_KEY_PATH")
                if key_path and os.path.exists(key_path):
                    with open(key_path, "r", encoding="utf-8") as fh:
                        pem = normalize_rsa_public_key_text(fh.read())

        env_mode = (
            os.environ.get("ENVIRONMENT")
            or os.environ.get("APP_ENV")
            or os.environ.get("MASTERDB_ENV")
            or ""
        ).strip().lower()
        is_production = env_mode in ("production", "prod")
        configured_algs = {
            a.strip().upper()
            for a in (os.environ.get("JWT_ALGORITHM") or "RS256").split(",")
            if a.strip()
        }
        self._configured_algs = configured_algs
        if not pem:
            if is_production and "RS256" in configured_algs:
                raise RuntimeError("AUTH_JWT_PUBLIC_KEY must be set in production for RS256 verification")
            # Fallback key generation for non-production/testing or EdDSA-only environments
            pem = self._generate_fallback_public_key()
        elif is_production:
            try:
                load_rsa_public_key(pem)
            except ValueError as exc:
                raise RuntimeError(f"Authoritative RS256 public key is invalid: {exc}") from exc

        self._public_key_pem = pem
        self._public_key = pem

    @staticmethod
    def _generate_fallback_public_key() -> str:
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives import serialization
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        return private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")

    @property
    def is_production(self) -> bool:
        env_mode = (
            os.environ.get("ENVIRONMENT")
            or os.environ.get("APP_ENV")
            or os.environ.get("MASTERDB_ENV")
            or ""
        ).strip().lower()
        return env_mode in ("production", "prod")

    def verify(self, token: str, consume_replay: bool = True) -> Dict[str, Any]:
        if not token or not str(token).strip():
            raise JWTVerificationError("Token is invalid or badly signed.")

        try:
            unverified_header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError as exc:
            raise JWTVerificationError("Token is invalid or badly signed.") from exc

        alg = unverified_header.get("alg")
        if alg == "EdDSA":
            import sys
            from auth.service import AuthService, AuthTokenError
            try:
                main_mod = sys.modules.get("main")
                auth_svc = getattr(main_mod, "auth_service", None) if main_mod is not None else None
                if auth_svc is None:
                    auth_svc = AuthService()
                identity = auth_svc.decode_token(token, consume_replay=consume_replay)
            except AuthTokenError as exc:
                raise JWTVerificationError(str(exc)) from exc
            return {
                "sub": identity.decision_sub or identity.actor,
                "actor": identity.actor,
                "roles": identity.roles,
                "jti": identity.jti,
                "exp": time.time() + 60,
                "iss": identity.issuer,
                "_auth_identity": identity,
                "_auth_svc": auth_svc,
            }

        if alg != "RS256":
            raise JWTVerificationError("Token is invalid or badly signed.")
        env_alg = os.environ.get("JWT_ALGORITHM")
        active_algs = (
            {a.strip().upper() for a in env_alg.split(",") if a.strip()}
            if env_alg
            else self._configured_algs
        )
        if "RS256" not in active_algs:
            raise JWTVerificationError("RS256 algorithm is disabled by JWT_ALGORITHM configuration.")

        decode_opts: Dict[str, Any] = {"require": ["exp", "sub", "jti"], "verify_aud": False, "verify_nbf": True}
        if self.is_production:
            decode_opts["require"] = ["exp", "iss", "aud", "sub", "jti"]
        try:
            payload = jwt.decode(
                token,
                load_rsa_public_key(self._public_key),
                algorithms=["RS256"],
                options=decode_opts,
            )
        except jwt.ExpiredSignatureError as exc:
            raise JWTVerificationError("Token has expired.") from exc
        except jwt.ImmatureSignatureError as exc:
            raise JWTVerificationError(f"Token is not yet valid (nbf/iat): {exc}") from exc
        except jwt.InvalidTokenError as exc:
            raise JWTVerificationError("Token is invalid or badly signed.") from exc
        except (TypeError, ValueError) as exc:
            raise JWTVerificationError(f"RS256 public key is invalid: {exc}") from exc

        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            raise JWTVerificationError("Token is missing a valid subject (sub).")

        if self.is_production or "iss" in payload:
            iss = payload.get("iss")
            if not isinstance(iss, str) or not iss.strip():
                raise JWTVerificationError("Untrusted or missing token issuer.")
            if self.is_production and iss == "masterdb-test-fixture":
                raise JWTVerificationError(
                    "Test token issuer 'masterdb-test-fixture' is prohibited in production mode."
                )
            env_issuers = [x.strip() for x in (os.environ.get("AUTH_ISSUER") or "").split(",") if x.strip()]
            allowed_issuers = set(env_issuers) if env_issuers else {
                "tantra-sarathi", "masterdb", "masterdb-production"
            }
            if not env_issuers and not self.is_production:
                allowed_issuers.update({"masterdb-test-fixture", "masterdb-local"})
            if self.is_production:
                allowed_issuers.discard("masterdb-test-fixture")
            if iss not in allowed_issuers:
                raise JWTVerificationError(f"Untrusted token issuer: {iss}")

        if self.is_production or "aud" in payload:
            aud = payload.get("aud")
            if isinstance(aud, str):
                aud_list = [aud] if aud.strip() else []
            elif isinstance(aud, list) and all(isinstance(item, str) and item.strip() for item in aud):
                aud_list = aud
            else:
                raise JWTVerificationError("Token audience claim must be a string or a list of strings.")
            if not aud_list:
                raise JWTVerificationError("Token audience claim cannot be empty.")
            env_aud_value = os.environ.get("AUTH_JWT_AUDIENCE") or os.environ.get("AUTH_AUDIENCE") or ""
            env_aud = [x.strip() for x in env_aud_value.split(",") if x.strip()]
            allowed_audiences = set(env_aud) if env_aud else {
                "masterdb", "tantra-bridge", "masterdb-production"
            }
            if not any(a in allowed_audiences for a in aud_list):
                raise JWTVerificationError(f"Untrusted or invalid token audience: {aud}")

        if self.is_production:
            from auth.models import ADMIN_ROLES, OPERATOR_ROLES
            privileged_roles = ADMIN_ROLES | OPERATOR_ROLES | {"masterdb_admin", "governor", "ansh_gov_lead"}
            raw_roles = payload.get("roles") or []
            if isinstance(raw_roles, list):
                found_priv = {str(r).strip().lower() for r in raw_roles if isinstance(r, str)} & privileged_roles
                if found_priv:
                    raise JWTVerificationError(
                        f"Legacy RS256 tokens cannot carry privileged roles in production: {sorted(found_priv)}"
                    )
            if consume_replay:
                import sys
                from auth.service import AuthService
                from auth.sarathi_replay import SarathiReplayError, SarathiReplayStorageError
                main_mod = sys.modules.get("main")
                auth_svc = getattr(main_mod, "auth_service", None) if main_mod is not None else None
                if auth_svc is None:
                    auth_svc = AuthService()
                try:
                    auth_svc._get_replay_store().consume_token(
                        jti=str(payload.get("jti") or ""),
                        decision_sub=sub,
                        evaluator_id=f"rs256:{payload.get('iss') or 'unknown'}",
                        expires_at=float(payload.get("exp") or 0) + 5.0,
                        is_write=False,
                    )
                except (SarathiReplayError, SarathiReplayStorageError) as exc:
                    raise JWTVerificationError(f"DENY:REPLAY: {exc}") from exc

        return payload


class ProductionIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor: str = Field(..., min_length=1)
    roles: List[str] = Field(default_factory=list)
    jti: str = Field(..., min_length=1)


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        verifier: Optional[RS256JWTVerifier] = None,
        replay_table: Optional[ReplayMitigationTable] = None,
    ) -> None:
        super().__init__(app)
        self.verifier = verifier or RS256JWTVerifier()
        self.replay_table = replay_table or ReplayMitigationTable()

    async def dispatch(self, request: Request, call_next):
        if not request.url.path.startswith("/production/"):
            return await call_next(request)
        auth_header = request.headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            return _error_response(request, 401, "auth_error", "Missing bearer token.")

        token = auth_header.split(" ", 1)[1].strip()
        if not token:
            return _error_response(request, 401, "auth_error", "Missing bearer token.")
        verifier = getattr(request.app.state, "verifier", None) or self.verifier
        try:
            payload = verifier.verify(token)
        except JWTVerificationError as exc:
            return _error_response(request, 401, "auth_error", str(exc))

        jti = payload.get("jti")
        exp = payload.get("exp")
        if jti is None or exp is None:
            return _error_response(request, 401, "auth_error", "Token missing jti or exp.")

        if not self.replay_table.register(jti, float(exp)):
            return _error_response(request, 403, "replay_error", "Token replay detected.")

        request.state.identity = ProductionIdentity(
            actor=payload.get("actor") or payload.get("sub", ""),
            roles=payload.get("roles", []),
            jti=jti,
        )
        auth_identity = payload.get("_auth_identity")
        if auth_identity is not None:
            request.state._decoded_identity = auth_identity
            if getattr(auth_identity, "is_service_identity", False):
                from fastapi import HTTPException
                from auth.dependencies import _enforce_sarathi_service_policy
                auth_svc = payload.get("_auth_svc")
                if auth_svc is None:
                    import sys
                    from auth.service import AuthService
                    main_mod = sys.modules.get("main")
                    auth_svc = getattr(main_mod, "auth_service", None) if main_mod is not None else None
                    if auth_svc is None:
                        auth_svc = AuthService()
                try:
                    _enforce_sarathi_service_policy(request, auth_identity, auth_svc)
                except HTTPException as exc:
                    return _error_response(request, exc.status_code, "policy_error", str(exc.detail))

        return await call_next(request)
