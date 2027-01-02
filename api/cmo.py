"""CMO WorkflowRecord persistence API router (/cmo/workflows)."""
import os
import re
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status

from auth.dependencies import get_identity
from auth.models import AuthIdentity
from services.cmo.models import (
    WorkflowCreatePayload,
    WorkflowListResponse,
    WorkflowRecordEnvelope,
    WorkflowStatus,
    WorkflowUpdatePayload,
)
from services.cmo.service import (
    CmoWorkflowConflictError,
    CmoWorkflowNotFoundError,
    CmoWorkflowPreconditionError,
    CmoWorkflowService,
    CmoWorkflowValidationError,
)

router = APIRouter(prefix="/cmo", tags=["CMO Workflows"])


def _get_cmo_service(request: Request) -> CmoWorkflowService:
    svc: Optional[CmoWorkflowService] = getattr(request.app.state, "cmo_service", None)
    if svc is None:
        raise HTTPException(status_code=503, detail="CMO persistence service is unavailable.")
    return svc


def _authorize_cmo_principal(identity: AuthIdentity) -> None:
    """Enforce least-privilege CMO_AGENT application entitlement without requiring broad admin roles."""
    is_prod = (
        os.environ.get("ENVIRONMENT") or os.environ.get("APP_ENV") or os.environ.get("MASTERDB_ENV") or ""
    ).strip().lower() in ("production", "prod")
    if is_prod and not identity.is_tantra_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Production CMO workflow access requires a verified TANTRA asymmetric JWT.",
        )

    import main
    registry = getattr(main, "capability_registry_service", None)
    entitled_cmo = bool(
        registry and registry._is_actor_entitled_to_application(identity.actor, identity.roles, "CMO_AGENT")
    )
    if not entitled_cmo:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Actor '{identity.actor}' is not entitled for CMO_AGENT workflow persistence.",
        )


_SAFE_TENANT_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")


def _validate_request_id(request_id: str) -> str:
    if not isinstance(request_id, str) or not _SAFE_REQUEST_ID_RE.fullmatch(request_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid request_id: must match ^[A-Za-z0-9._:/-]{1,128}$.",
        )
    return request_id


def _resolve_tenant_id(identity: AuthIdentity, requested_tenant: Optional[str]) -> str:
    """Derive tenant_id from verified JWT identity and reject malformed or unauthorized cross-tenant headers."""
    actor_clean = re.sub(r"[^A-Za-z0-9_]", "_", identity.actor.strip()).upper()
    allowed_env = os.environ.get(f"AUTH_ALLOWED_TENANTS_{actor_clean}", "").strip()
    default_tenant = f"tenant:{identity.actor.strip().lower()}"
    if allowed_env:
        allowed = [t.strip() for t in allowed_env.split(",") if t.strip()]
    elif identity.is_service_identity:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Service identity '{identity.actor}' lacks explicit AUTH_ALLOWED_TENANTS_{actor_clean} configuration.",
        )
    else:
        allowed = [default_tenant]

    if requested_tenant is not None:
        req_t = requested_tenant.strip()
        if not req_t or not _SAFE_TENANT_RE.fullmatch(req_t):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Malformed X-Tenant-Id header.",
            )
        if req_t not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Cross-tenant access denied for tenant '{req_t}'.",
            )
        return req_t
    return allowed[0]


def _parse_if_match(if_match: Optional[str]) -> int:
    if not if_match or not if_match.strip():
        raise HTTPException(status_code=422, detail="If-Match header is required.")
    raw = if_match.strip()
    if raw.startswith("W/"):
        raw = raw[2:].strip()
    raw = raw.strip('"').strip("'")
    try:
        ver = int(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="If-Match must be a valid integer ETag version.") from exc
    if ver < 1:
        raise HTTPException(status_code=422, detail="If-Match version must be >= 1.")
    return ver


@router.post("/workflows", response_model=WorkflowRecordEnvelope)
def create_cmo_workflow(
    payload: WorkflowCreatePayload,
    request: Request,
    response: Response,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    x_trace_id: Optional[str] = Header(default=None, alias="X-Trace-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> WorkflowRecordEnvelope:
    _authorize_cmo_principal(identity)
    _validate_request_id(payload.record.request_id)
    tenant_id = _resolve_tenant_id(identity, x_tenant_id)
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(status_code=422, detail="Idempotency-Key header is required.")

    svc = _get_cmo_service(request)
    try:
        envelope, created = svc.create_workflow(
            tenant_id=tenant_id,
            actor=identity.actor,
            payload=payload,
            idempotency_key=idempotency_key,
            trace_id=x_trace_id,
        )
    except CmoWorkflowValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except CmoWorkflowConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    response.headers["ETag"] = f'"{envelope.version}"'
    return envelope


@router.get("/workflows", response_model=WorkflowListResponse)
def list_cmo_workflows(
    request: Request,
    status_filter: Optional[WorkflowStatus] = Query(default=None, alias="status"),
    department: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[str] = Query(default=None),
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> WorkflowListResponse:
    _authorize_cmo_principal(identity)
    tenant_id = _resolve_tenant_id(identity, x_tenant_id)
    svc = _get_cmo_service(request)
    try:
        return svc.list_workflows(
            tenant_id=tenant_id,
            status=status_filter,
            department=department,
            limit=limit,
            cursor=cursor,
        )
    except CmoWorkflowValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/workflows/{request_id}", response_model=WorkflowRecordEnvelope)
def get_cmo_workflow(
    request_id: str,
    request: Request,
    response: Response,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> WorkflowRecordEnvelope:
    _authorize_cmo_principal(identity)
    request_id = _validate_request_id(request_id)
    tenant_id = _resolve_tenant_id(identity, x_tenant_id)
    svc = _get_cmo_service(request)
    try:
        envelope = svc.get_workflow(tenant_id=tenant_id, request_id=request_id)
    except CmoWorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    response.headers["ETag"] = f'"{envelope.version}"'
    return envelope


@router.patch("/workflows/{request_id}", response_model=WorkflowRecordEnvelope)
def update_cmo_workflow(
    request_id: str,
    payload: WorkflowUpdatePayload,
    request: Request,
    response: Response,
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    x_trace_id: Optional[str] = Header(default=None, alias="X-Trace-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> WorkflowRecordEnvelope:
    _authorize_cmo_principal(identity)
    request_id = _validate_request_id(request_id)
    tenant_id = _resolve_tenant_id(identity, x_tenant_id)
    expected_version = _parse_if_match(if_match)
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(status_code=422, detail="Idempotency-Key header is required.")

    svc = _get_cmo_service(request)
    try:
        envelope = svc.update_workflow(
            tenant_id=tenant_id,
            actor=identity.actor,
            request_id=request_id,
            payload=payload,
            expected_version=expected_version,
            idempotency_key=idempotency_key,
            trace_id=x_trace_id,
        )
    except CmoWorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CmoWorkflowPreconditionError as exc:
        raise HTTPException(status_code=412, detail=str(exc)) from exc
    except CmoWorkflowConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CmoWorkflowValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    response.headers["ETag"] = f'"{envelope.version}"'
    return envelope
