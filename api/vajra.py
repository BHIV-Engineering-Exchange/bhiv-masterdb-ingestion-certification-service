"""
VAJRA MasterDB API surface:
  - Wallet endpoints: /wallet/api/register, /wallet/api/login
  - Authenticated VAJRA CRUD/data-access endpoints (/vajra/*)
  - Read-only VAJRA Intelligence endpoints (/vajra/intelligence/*)
"""
from typing import Any, Dict, Optional
import os

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status

from auth.dependencies import get_identity, require_admin_operator
from auth.models import ADMIN_ROLES, OPERATOR_ROLES, AuthIdentity
from services.vajra.adapters import (
    HttpPraveshSSOAdapter,
    PraveshSSOAdapter,
    VajraExternalDependencyUnavailableError,
    VajraWalletAdapter,
)
from services.vajra.models import (
    AuditProvenanceRequest,
    PermissionOptOutRequest,
    TransactionCreateRequest,
    TransactionStatusUpdateRequest,
    VajraIntelligenceEventResponse,
    WalletCreateRequest,
    WalletLoginRequest,
    WalletRegisterRequest,
    WalletSSOLoginRequest,
)
from services.vajra.schema import resolve_vajra_database_url
from services.vajra.service import (
    VajraAuthenticationError,
    VajraConflictError,
    VajraNotFoundError,
    VajraPermissionDeniedError,
    VajraRepositoryService,
)

router = APIRouter(tags=["vajra"])


def _get_vajra_service(request: Request) -> VajraRepositoryService:
    svc: Optional[VajraRepositoryService] = getattr(request.app.state, "vajra_service", None)
    if svc is None:
        db_url = resolve_vajra_database_url(
            database_url=os.environ.get("MASTERDB_DATABASE_URL"),
            storage_dir=os.environ.get("MASTERDB_STORAGE_DIR"),
        )
        svc = VajraRepositoryService(database_url=db_url)
        request.app.state.vajra_service = svc
    return svc


def _issue_wallet_token(request: Request, username: str) -> Dict[str, Any]:
    """Issue a MasterDB JWT for the authenticated wallet user when local issuance is enabled."""
    import main

    auth_svc = getattr(main, "auth_service", None)
    if auth_svc is None:
        return {
            "access_token": None,
            "token_type": "bearer",
            "issued": False,
            "reason": "auth_service_unavailable",
            "required_auth": "RS256",
        }
    if getattr(auth_svc, "is_production", False):
        return {
            "access_token": None,
            "token_type": "bearer",
            "issued": False,
            "reason": "local_token_issuance_disabled_in_production",
            "required_auth": "RS256",
        }
    token, expires_at = auth_svc.issue_token(actor=username, roles=["viewer", "vajra-wallet-user"])
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at,
        "issued": True,
    }


def _is_admin_or_operator(identity: AuthIdentity) -> bool:
    if identity.is_service_identity:
        return False
    env_mode = (os.environ.get("ENVIRONMENT") or os.environ.get("APP_ENV") or "").strip().lower()
    is_prod = env_mode in ("production", "prod")
    admin_actors = set() if is_prod else {
        a.strip().lower()
        for a in os.environ.get("AUTH_ADMIN_ACTORS", "admin,bhiv-admin,ops,kavy").split(",")
        if a.strip()
    }
    return bool(set(identity.roles) & (ADMIN_ROLES | OPERATOR_ROLES)) or (
        identity.actor.lower() in admin_actors
    )


def _resolve_verified_pravesh_username(request: Optional[Request], svc: VajraRepositoryService) -> Optional[str]:
    """Resolve an independently verified Pravesh SSO username from X-Pravesh-Token if provided."""
    if request is None:
        return None
    pravesh_token = (request.headers.get("X-Pravesh-Token") or "").strip()
    if not pravesh_token:
        return None
    sso_adapter = getattr(request.app.state, "pravesh_sso_adapter", None) or HttpPraveshSSOAdapter()
    try:
        claims = sso_adapter.verify_sso_assertion(pravesh_token)
        synced = svc.sync_sso_user(claims)
        return (synced.get("user") or {}).get("username")
    except (VajraAuthenticationError, VajraExternalDependencyUnavailableError):
        return None


def _require_owner_or_admin(
    identity: AuthIdentity,
    target_user_id: str,
    svc: VajraRepositoryService,
    request: Optional[Request] = None,
) -> Dict[str, Any]:
    user = svc.get_user(target_user_id)
    if identity.is_service_identity:
        verified_sso_user = _resolve_verified_pravesh_username(request, svc)
        if verified_sso_user and user["username"] == verified_sso_user:
            return user
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="DENY:USER_IDENTITY_REQUIRED",
        )
    if _is_admin_or_operator(identity):
        return user
    if user["username"] != identity.actor:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="DENY:OWNERSHIP_REQUIRED",
        )
    return user


# ---------------------------------------------------------------------------
# Wallet Endpoints (/wallet/api/register, /wallet/api/login)
# ---------------------------------------------------------------------------

@router.post("/wallet/api/register", status_code=status.HTTP_201_CREATED)
def wallet_register(body: WalletRegisterRequest, request: Request) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        result = svc.register_wallet_user(body)
    except VajraConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    result["auth"] = _issue_wallet_token(request, result["user"]["username"])
    return result


def _get_pravesh_sso_adapter(request: Request) -> PraveshSSOAdapter:
    adapter: Optional[PraveshSSOAdapter] = getattr(request.app.state, "pravesh_sso_adapter", None)
    if adapter is not None:
        return adapter
    return HttpPraveshSSOAdapter()


def _extract_pravesh_token(request: Request, body: Optional[WalletSSOLoginRequest]) -> str:
    for cookie_name in ("blackhole_token", "bhiv_token"):
        cookie_val = request.cookies.get(cookie_name)
        if cookie_val and cookie_val.strip():
            return cookie_val.strip()
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.lower().startswith("bearer "):
        bearer_val = auth_header[7:].strip()
        if bearer_val:
            return bearer_val
    if body is not None and body.assertion_token and body.assertion_token.strip():
        return body.assertion_token.strip()
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing Pravesh SSO assertion token.",
    )


@router.post("/wallet/api/login")
def wallet_login(body: WalletLoginRequest, request: Request) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        result = svc.authenticate_wallet_user(body)
    except VajraAuthenticationError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    result["auth"] = _issue_wallet_token(request, result["user"]["username"])
    return result


@router.post("/wallet/api/sso/login")
def wallet_sso_login(
    request: Request,
    body: Optional[WalletSSOLoginRequest] = Body(default=None),
) -> Dict[str, Any]:
    """Verify a Pravesh SSO assertion (`blackhole_token`) via GET /me and sync `vajra.users`."""
    svc = _get_vajra_service(request)
    token = _extract_pravesh_token(request, body)
    adapter = _get_pravesh_sso_adapter(request)
    wallet_adapter = VajraWalletAdapter(svc, sso_adapter=adapter)
    try:
        claims = wallet_adapter.verify_sso_login(token)
        result = svc.sync_sso_user(claims)
    except VajraExternalDependencyUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except VajraAuthenticationError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except VajraConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    result["sso"] = {
        "provider": "pravesh",
        "user_id": claims["user_id"],
        "email": claims["email"],
        "roles": claims["roles"],
        "allowedApps": claims["allowedApps"],
    }
    result["auth"] = _issue_wallet_token(request, result["user"]["username"])
    return result


# ---------------------------------------------------------------------------
# Authenticated Users, Wallets, Transactions, Permissions, Audit
# ---------------------------------------------------------------------------

@router.get("/vajra/users")
def list_vajra_users(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    identity: AuthIdentity = Depends(require_admin_operator),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    return {"users": svc.list_users(limit=limit)}


@router.get("/vajra/users/{user_id}")
def get_vajra_user(
    user_id: str,
    request: Request,
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        return _require_owner_or_admin(identity, user_id, svc, request=request)
    except VajraNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/vajra/wallets", status_code=status.HTTP_201_CREATED)
def create_vajra_wallet(
    body: WalletCreateRequest,
    request: Request,
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        _require_owner_or_admin(identity, body.user_id, svc, request=request)
        return svc.create_wallet(body)
    except VajraNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except VajraPermissionDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except VajraConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/vajra/wallets/{wallet_id}")
def get_vajra_wallet(
    wallet_id: str,
    request: Request,
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        wallet = svc.get_wallet(wallet_id)
        _require_owner_or_admin(identity, wallet["user_id"], svc, request=request)
        return wallet
    except VajraNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/vajra/users/{user_id}/wallets")
def list_user_wallets(
    user_id: str,
    request: Request,
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        _require_owner_or_admin(identity, user_id, svc, request=request)
    except VajraNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"wallets": svc.list_wallets_for_user(user_id)}


@router.post("/vajra/transactions", status_code=status.HTTP_201_CREATED)
def create_vajra_transaction(
    body: TransactionCreateRequest,
    request: Request,
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        _require_owner_or_admin(identity, body.user_id, svc, request=request)
        return svc.create_transaction(body)
    except VajraNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except VajraPermissionDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except VajraConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch("/vajra/transactions/{tx_id}")
def update_vajra_transaction(
    tx_id: str,
    body: TransactionStatusUpdateRequest,
    request: Request,
    identity: AuthIdentity = Depends(require_admin_operator),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        return svc.update_transaction_status(tx_id, body)
    except VajraNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/vajra/transactions")
def list_vajra_transactions(
    request: Request,
    wallet_id: Optional[str] = Query(default=None),
    tx_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    scoped_user_id: Optional[str] = None
    if not _is_admin_or_operator(identity):
        lookup_username = (
            _resolve_verified_pravesh_username(request, svc)
            if identity.is_service_identity
            else identity.actor
        )
        caller = svc.get_user_by_username(lookup_username) if lookup_username else None
        if caller is None:
            return {"transactions": []}
        scoped_user_id = caller["id"]
        if wallet_id:
            try:
                wallet = svc.get_wallet(wallet_id)
            except VajraNotFoundError as exc:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
            if wallet["user_id"] != scoped_user_id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="DENY:OWNERSHIP_REQUIRED")
    return {
        "transactions": svc.list_transactions(
            wallet_id=wallet_id,
            user_id=scoped_user_id,
            status=tx_status,
            limit=limit,
        )
    }


@router.get("/vajra/transactions/{tx_id}")
def get_vajra_transaction(
    tx_id: str,
    request: Request,
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    try:
        tx = svc.get_transaction(tx_id)
        _require_owner_or_admin(identity, tx["user_id"], svc, request=request)
        return tx
    except VajraNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


def _require_admin_or_sarathi_service(identity: AuthIdentity = Depends(get_identity)) -> AuthIdentity:
    """Allow verified admin/operator identities or explicitly policy-authorized Sarathi service callers."""
    if _is_admin_or_operator(identity) or identity.is_service_identity:
        return identity
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="DENY:INSUFFICIENT_ROLE")


@router.post("/vajra/permissions", status_code=status.HTTP_201_CREATED)
def upsert_vajra_permission(
    body: PermissionOptOutRequest,
    request: Request,
    identity: AuthIdentity = Depends(_require_admin_or_sarathi_service),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    effective_body = body
    if identity.is_service_identity:
        from services.vajra.security import pseudonymize_subject
        pravesh_user = _resolve_verified_pravesh_username(request, svc)
        if not pravesh_user:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="DENY:USER_IDENTITY_REQUIRED: Verified X-Pravesh-Token is required for service permission writes.",
            )
        if body.subject not in {pravesh_user, pseudonymize_subject(pravesh_user)}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="DENY:SUBJECT_IDENTITY_MISMATCH: Subject does not match verified Pravesh identity.",
            )
        if body.requester and body.requester != identity.actor:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="DENY:REQUESTER_SPOOFING",
            )
        effective_body = body.model_copy(update={"requester": identity.actor})
    try:
        return svc.upsert_permission(effective_body)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/vajra/permissions")
def list_vajra_permissions(
    request: Request,
    subject: Optional[str] = Query(default=None),
    requester: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    identity: AuthIdentity = Depends(_require_admin_or_sarathi_service),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    effective_requester = requester
    if identity.is_service_identity:
        if not subject or not subject.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit 'subject' is required for service permission reads.",
            )
        if requester and requester.strip() != identity.actor:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="DENY:REQUESTER_SPOOFING")
        effective_requester = identity.actor
    return {"permissions": svc.list_permissions(subject=subject, requester=effective_requester, state=state, limit=limit)}


@router.post("/vajra/audit", status_code=status.HTTP_201_CREATED)
def create_vajra_audit_entry(
    body: AuditProvenanceRequest,
    request: Request,
    identity: AuthIdentity = Depends(_require_admin_or_sarathi_service),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    updates: Dict[str, Any] = {"actor": identity.actor}
    if identity.is_service_identity:
        allowed_statuses = {"completed", "failed", "recorded"}
        if body.status not in allowed_statuses:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Service audit status must be one of {sorted(allowed_statuses)}.",
            )
        if identity.trace_id:
            updates["trace_id"] = identity.trace_id
    bound_body = body.model_copy(update=updates)
    return svc.record_audit_provenance(bound_body)


@router.get("/vajra/audit")
def list_vajra_audit_entries(
    request: Request,
    trace_id: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    identity: AuthIdentity = Depends(_require_admin_or_sarathi_service),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    if identity.is_service_identity:
        rows = svc.list_audit_provenance(trace_id=trace_id, actor=identity.actor, limit=limit)
        permitted_fields = (
            "trace_id",
            "request_id",
            "capability_id",
            "dataset_id",
            "action",
            "status",
            "content_digest",
            "record_count",
            "entry_hash",
            "created_at",
        )
        return {"audit_entries": [{k: r.get(k) for k in permitted_fields} for r in rows]}
    return {"audit_entries": svc.list_audit_provenance(trace_id=trace_id, limit=limit)}


@router.get("/vajra/audit/verify")
def verify_vajra_audit_chain(
    request: Request,
    identity: AuthIdentity = Depends(_require_admin_or_sarathi_service),
) -> Dict[str, Any]:
    svc = _get_vajra_service(request)
    return svc.verify_audit_chain()


# ---------------------------------------------------------------------------
# Read-Only VAJRA Intelligence APIs
# ---------------------------------------------------------------------------

def _resolve_intelligence_requester(identity: AuthIdentity, requester: Optional[str]) -> str:
    """Bind non-admin callers to their own actor and reject requester spoofing."""
    requested = requester.strip() if requester else ""
    if _is_admin_or_operator(identity):
        return requested or identity.actor
    if requested and requested != identity.actor:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="DENY:REQUESTER_SPOOFING",
        )
    return identity.actor


@router.get("/vajra/intelligence/events", response_model=VajraIntelligenceEventResponse)
def intelligence_get_events(
    request: Request,
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    trace_id: Optional[str] = Query(default=None),
    action: Optional[str] = Query(default=None),
    subject: Optional[str] = Query(default=None),
    requester: Optional[str] = Query(default=None),
    scope: Optional[str] = Query(default=None),
    identity: AuthIdentity = Depends(get_identity),
) -> VajraIntelligenceEventResponse:
    """
    Read-only VAJRA Intelligence event retrieval with cursor pagination.
    When subject/scope are provided, performs fail-closed permission verification
    (REVOKE / RESTRICT / missing record denies access with HTTP 403).
    """
    svc = _get_vajra_service(request)
    if bool(subject) != bool(scope):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Both 'subject' and 'scope' are required for permission verification.",
        )
    if not (subject and scope):
        if not _is_admin_or_operator(identity):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Explicit 'subject' and 'scope' are required for permission verification.",
            )
    else:
        effective_requester = _resolve_intelligence_requester(identity, requester)
        try:
            svc.verify_permission_or_raise(subject=subject, requester=effective_requester, scope=scope)
        except VajraPermissionDeniedError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    allowed_actors: Optional[List[str]] = None
    if not _is_admin_or_operator(identity):
        allowed_actors = [subject, effective_requester]
    try:
        page = svc.get_intelligence_events(
            cursor=cursor,
            limit=limit,
            trace_id=trace_id,
            action=action,
            allowed_actors=allowed_actors,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return VajraIntelligenceEventResponse(**page)


@router.get("/vajra/intelligence/permissions/status")
def intelligence_permission_status(
    request: Request,
    subject: str = Query(..., min_length=8),
    scope: str = Query(..., min_length=1),
    requester: Optional[str] = Query(default=None),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    """Read-only permission/opt-out status retrieval (fail-closed)."""
    svc = _get_vajra_service(request)
    effective_requester = _resolve_intelligence_requester(identity, requester)
    return svc.get_permission_status(
        subject=subject,
        requester=effective_requester,
        scope=scope,
    )
