"""
Engineer Portal API Router (/portal/*).

Implements tenant-aware, dataset-RBAC-enforced, IDOR-protected endpoints for:
- Dataset Catalog (search, filter, pagination)
- Dataset Details (ownership, metadata, permitted columns, operations)
- Data Preview (paginated, field-filtered records)
- Governed Query & CSV Export (one-time download token, ownership validation)
- Dataset Steward metadata/certification/access management
- Administrator tenant membership & sanitized audit log access
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from auth.dependencies import get_identity
from auth.models import ADMIN_ROLES, AuthIdentity
from auth.tenant import (
    TenantContextError,
    TenantMembershipStore,
    get_trusted_tenants_for_identity,
    is_platform_admin,
    resolve_tenant_context,
)
from database_targets.models import TargetDatabase
from services.dataset_authorization import (
    DatasetAuthorizationError,
    DatasetAuthorizationService,
    DatasetPolicy,
)
from services.portal_governance import (
    ExportAccessError,
    PortalGovernanceService,
    QueryAccessError,
)

router = APIRouter(prefix="/portal", tags=["Engineer Portal"])


class PortalQueryRequest(BaseModel):
    filters: Dict[str, Any] = Field(default_factory=dict)
    selected_fields: Optional[List[str]] = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class PortalExportRequest(BaseModel):
    filters: Dict[str, Any] = Field(default_factory=dict)
    selected_fields: Optional[List[str]] = None
    limit: int = Field(default=500, ge=1, le=5000)


class StewardMetadataUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    certification_status: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class StewardPermissionsUpdateRequest(BaseModel):
    allowed_roles: Optional[List[str]] = None
    allowed_actors: Optional[List[str]] = None
    denied_actors: Optional[List[str]] = None
    allowed_operations: Optional[List[str]] = None
    allowed_fields: Optional[List[str]] = None
    restricted_fields: Optional[List[str]] = None
    stewards: Optional[List[str]] = None


class AdminTenantMembershipRequest(BaseModel):
    actor: str = Field(..., min_length=1)
    allowed_tenants: List[str] = Field(default_factory=list)


def _cid(request: Request) -> Optional[str]:
    return (
        request.headers.get("X-Correlation-Id")
        or request.headers.get("X-Request-Id")
        or request.headers.get("X-Trace-Id")
        or getattr(request.state, "request_id", None)
    )


def _get_portal_services(request: Request):
    import main

    authz: DatasetAuthorizationService = getattr(
        request.app.state, "dataset_authz_service", None
    ) or getattr(main, "dataset_authz_service")
    gov: PortalGovernanceService = getattr(
        request.app.state, "portal_governance_service", None
    ) or getattr(main, "portal_governance_service")
    memberships: TenantMembershipStore = getattr(
        request.app.state, "tenant_membership_store", None
    ) or getattr(main, "tenant_membership_store")
    router_svc = getattr(main, "database_router_service")
    pkg_svc = getattr(main, "package_registry_service")
    return authz, gov, memberships, router_svc, pkg_svc


def _resolve_portal_tenant(
    *,
    request: Request,
    identity: AuthIdentity,
    x_tenant_id: Optional[str],
    memberships: TenantMembershipStore,
    gov: PortalGovernanceService,
    operation: str,
    dataset_id: Optional[str] = None,
) -> tuple[str, List[str]]:
    try:
        tenant_id = resolve_tenant_context(
            identity,
            requested_tenant=x_tenant_id,
            membership_store=memberships,
            fail_closed=True,
        )
        trusted = get_trusted_tenants_for_identity(identity, membership_store=memberships)
        return str(tenant_id), trusted
    except TenantContextError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=x_tenant_id or identity.tenant_id,
            dataset_id=dataset_id,
            operation=operation,
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail=f"{exc.reason_code}: {exc}") from exc


def _load_dataset_records(router_svc: Any, dataset_id: str, limit: int = 5000) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for db in TargetDatabase:
        rows = router_svc.list_target_records(
            target_database=db,
            dataset_id=dataset_id,
            limit=limit,
            offset=0,
        )
        if rows:
            records.extend(rows)
    return records


def _extract_columns(records: List[Dict[str, Any]], decision: Any) -> List[str]:
    cols: List[str] = []
    restricted = set(decision.restricted_fields)
    allowed = set(decision.allowed_fields) if decision.allowed_fields is not None else None
    is_privileged = decision.access_level in ("ADMIN", "STEWARD")
    for row in records:
        if not isinstance(row, dict):
            continue
        for k in row.keys():
            if not is_privileged:
                if k in restricted:
                    continue
                if allowed is not None and k not in allowed:
                    continue
            if k not in cols:
                cols.append(k)
    if not cols and decision.allowed_fields:
        return [c for c in decision.allowed_fields if is_privileged or c not in restricted]
    return cols


@router.get("/datasets")
def list_portal_datasets(
    request: Request,
    search: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    owner: Optional[str] = Query(default=None),
    certification_status: Optional[str] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    authz, gov, memberships, _, _ = _get_portal_services(request)
    tenant_id, trusted_tenants = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="catalog_list",
    )

    q = search.strip().lower() if search and search.strip() else None
    cat_norm = category.strip().lower() if category and category.strip() else None
    owner_norm = owner.strip().lower() if owner and owner.strip() else None
    cert_norm = certification_status.strip().upper() if certification_status and certification_status.strip() else None

    authorized_items: List[Dict[str, Any]] = []
    for policy in authz.list_policies():
        if policy.tenant_id != tenant_id:
            continue
        try:
            decision = authz.authorize(
                identity=identity,
                tenant_id=tenant_id,
                dataset_id=policy.dataset_id,
                operation="read",
                allowed_tenants=[tenant_id] if x_tenant_id else trusted_tenants,
            )
        except DatasetAuthorizationError:
            continue

        if cat_norm and policy.category.strip().lower() != cat_norm:
            continue
        if owner_norm and policy.owner.strip().lower() != owner_norm:
            continue
        if cert_norm and policy.certification_status.strip().upper() != cert_norm:
            continue
        if q:
            haystack = " ".join(
                [
                    policy.dataset_id,
                    policy.name or "",
                    policy.description or "",
                    policy.owner,
                    policy.category,
                    policy.certification_status,
                ]
            ).lower()
            if q not in haystack:
                continue

        authorized_items.append(
            {
                "dataset_id": policy.dataset_id,
                "name": policy.name or policy.dataset_id,
                "description": policy.description or "",
                "tenant_id": policy.tenant_id,
                "owner": policy.owner,
                "category": policy.category,
                "certification_status": policy.certification_status,
                "access_level": decision.access_level,
                "available_operations": decision.permitted_operations,
            }
        )

    authorized_items.sort(key=lambda d: str(d["dataset_id"]))
    total = len(authorized_items)
    page = authorized_items[offset : offset + limit]

    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=None,
        operation="catalog_list",
        authorization_result="ALLOW",
        reason_code="ALLOW:CATALOG_LISTED",
        correlation_id=_cid(request),
    )
    return {
        "tenant_id": tenant_id,
        "count": len(page),
        "total": total,
        "limit": limit,
        "offset": offset,
        "datasets": page,
    }


@router.get("/datasets/{dataset_id}")
def get_portal_dataset_detail(
    dataset_id: str,
    request: Request,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    authz, gov, memberships, router_svc, _ = _get_portal_services(request)
    tenant_id, trusted_tenants = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="dataset_detail",
        dataset_id=dataset_id,
    )

    try:
        decision = authz.authorize(
            identity=identity,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="read",
            allowed_tenants=[tenant_id] if x_tenant_id else trusted_tenants,
        )
    except DatasetAuthorizationError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="dataset_detail",
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail=f"{exc.reason_code}: Access restricted.") from exc

    policy = authz.get_policy(dataset_id)
    if policy is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    records = _load_dataset_records(router_svc, dataset_id, limit=50)
    columns = _extract_columns(records, decision)

    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        operation="dataset_detail",
        authorization_result="ALLOW",
        reason_code=decision.reason_code,
        correlation_id=_cid(request),
    )
    return {
        "dataset_id": policy.dataset_id,
        "name": policy.name or policy.dataset_id,
        "description": policy.description or "",
        "tenant_id": policy.tenant_id,
        "owner": policy.owner,
        "category": policy.category,
        "certification_status": policy.certification_status,
        "metadata": dict(policy.metadata),
        "columns": columns,
        "access_level": decision.access_level,
        "available_operations": decision.permitted_operations,
        "record_count": len(_load_dataset_records(router_svc, dataset_id, limit=5000)),
        "updated_at": policy.updated_at,
    }


@router.get("/datasets/{dataset_id}/preview")
def preview_portal_dataset(
    dataset_id: str,
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    authz, gov, memberships, router_svc, _ = _get_portal_services(request)
    tenant_id, trusted_tenants = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="data_preview",
        dataset_id=dataset_id,
    )

    try:
        decision = authz.authorize(
            identity=identity,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="preview",
            allowed_tenants=[tenant_id] if x_tenant_id else trusted_tenants,
        )
    except DatasetAuthorizationError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="data_preview",
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail=f"{exc.reason_code}: Preview not permitted.") from exc

    all_records = _load_dataset_records(router_svc, dataset_id, limit=5000)
    total = len(all_records)
    sliced = all_records[offset : offset + limit]
    filtered = [authz.filter_record_fields(r, decision) for r in sliced]

    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        operation="data_preview",
        authorization_result="ALLOW",
        reason_code=decision.reason_code,
        correlation_id=_cid(request),
    )
    return {
        "dataset_id": dataset_id,
        "tenant_id": tenant_id,
        "count": len(filtered),
        "total": total,
        "limit": limit,
        "offset": offset,
        "columns": _extract_columns(filtered, decision),
        "records": filtered,
    }


@router.post("/datasets/{dataset_id}/query")
def query_portal_dataset(
    dataset_id: str,
    payload: PortalQueryRequest,
    request: Request,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    authz, gov, memberships, router_svc, _ = _get_portal_services(request)
    tenant_id, trusted_tenants = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="query_execute",
        dataset_id=dataset_id,
    )

    try:
        decision = authz.authorize(
            identity=identity,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="query",
            allowed_tenants=[tenant_id] if x_tenant_id else trusted_tenants,
        )
    except DatasetAuthorizationError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="query_execute",
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail=f"{exc.reason_code}: Query not permitted.") from exc

    # Reject explicit requests for restricted or unauthorized fields
    if payload.selected_fields and decision.access_level not in ("ADMIN", "STEWARD"):
        restricted = set(decision.restricted_fields)
        allowed = set(decision.allowed_fields) if decision.allowed_fields is not None else None
        for f in payload.selected_fields:
            if f in restricted or (allowed is not None and f not in allowed):
                gov.record_audit(
                    actor=identity.actor,
                    tenant_id=tenant_id,
                    dataset_id=dataset_id,
                    operation="query_execute",
                    authorization_result="DENY",
                    reason_code="DENY:UNAUTHORIZED_FIELD_ACCESS",
                    correlation_id=_cid(request),
                )
                raise HTTPException(
                    status_code=403,
                    detail=f"DENY:UNAUTHORIZED_FIELD_ACCESS: Field '{f}' is restricted.",
                )

    raw_records = _load_dataset_records(router_svc, dataset_id, limit=5000)
    safe_records = [authz.filter_record_fields(r, decision) for r in raw_records]
    result = gov.execute_query(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        records=safe_records,
        filters=payload.filters,
        selected_fields=payload.selected_fields,
        limit=payload.limit,
        offset=payload.offset,
    )
    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        resource_id=result["query_id"],
        operation="query_execute",
        authorization_result="ALLOW",
        reason_code=decision.reason_code,
        correlation_id=_cid(request),
    )
    return result


@router.get("/queries/{query_id}")
def get_portal_query(
    query_id: str,
    request: Request,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    _, gov, memberships, _, _ = _get_portal_services(request)
    tenant_id, _ = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="query_read",
    )
    try:
        rec = gov.get_query_metadata(query_id=query_id, actor=identity.actor, tenant_id=tenant_id)
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=rec.get("dataset_id"),
            resource_id=query_id,
            operation="query_read",
            authorization_result="ALLOW",
            reason_code="ALLOW:QUERY_OWNERSHIP_VERIFIED",
            correlation_id=_cid(request),
        )
        return rec
    except QueryAccessError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=None,
            resource_id=query_id,
            operation="query_read",
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=exc.status_code, detail=f"{exc.reason_code}: {exc}") from exc


@router.post("/datasets/{dataset_id}/export")
def create_portal_export(
    dataset_id: str,
    payload: PortalExportRequest,
    request: Request,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    authz, gov, memberships, router_svc, _ = _get_portal_services(request)
    tenant_id, trusted_tenants = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="export_create",
        dataset_id=dataset_id,
    )

    try:
        decision = authz.authorize(
            identity=identity,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="export",
            allowed_tenants=[tenant_id] if x_tenant_id else trusted_tenants,
        )
    except DatasetAuthorizationError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="export_create",
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail=f"{exc.reason_code}: Export not permitted.") from exc

    raw_records = _load_dataset_records(router_svc, dataset_id, limit=payload.limit)
    safe_records = [authz.filter_record_fields(r, decision) for r in raw_records]
    if payload.filters:
        safe_records = [
            r
            for r in safe_records
            if all(str(r.get(k, "")).lower() == str(v).lower() for k, v in payload.filters.items() if v is not None and str(v) != "")
        ]

    export_info = gov.create_csv_export(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        records=safe_records,
        selected_fields=payload.selected_fields,
    )
    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        resource_id=export_info["export_id"],
        operation="export_create",
        authorization_result="ALLOW",
        reason_code=decision.reason_code,
        correlation_id=_cid(request),
    )
    return export_info


@router.get("/exports/{export_id}/download")
def download_portal_export(
    export_id: str,
    request: Request,
    token: Optional[str] = Query(default=None),
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Response:
    _, gov, memberships, _, _ = _get_portal_services(request)
    tenant_id, _ = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="export_download",
    )
    try:
        consumed = gov.consume_csv_export(
            export_id=export_id,
            download_token=token,
            actor=identity.actor,
            tenant_id=tenant_id,
        )
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=consumed.get("dataset_id"),
            resource_id=export_id,
            operation="export_download",
            authorization_result="ALLOW",
            reason_code="ALLOW:EXPORT_DOWNLOADED",
            correlation_id=_cid(request),
        )
        return Response(
            content=consumed["csv_content"],
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="{consumed["filename"]}"',
                "Cache-Control": "no-store",
            },
        )
    except ExportAccessError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=None,
            resource_id=export_id,
            operation="export_download",
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=exc.status_code, detail=f"{exc.reason_code}: {exc}") from exc


@router.patch("/datasets/{dataset_id}/metadata")
def update_steward_dataset_metadata(
    dataset_id: str,
    payload: StewardMetadataUpdateRequest,
    request: Request,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    authz, gov, memberships, _, _ = _get_portal_services(request)
    tenant_id, trusted_tenants = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="metadata_update",
        dataset_id=dataset_id,
    )
    try:
        decision = authz.authorize(
            identity=identity,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="manage_metadata",
            allowed_tenants=[tenant_id] if x_tenant_id else trusted_tenants,
        )
    except DatasetAuthorizationError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="metadata_update",
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail=f"{exc.reason_code}: Metadata management denied.") from exc

    policy = authz.get_policy(dataset_id)
    assert policy is not None
    if payload.name is not None:
        policy.name = payload.name
    if payload.description is not None:
        policy.description = payload.description
    if payload.category is not None:
        policy.category = payload.category
    if payload.certification_status is not None:
        policy.certification_status = payload.certification_status
    if payload.metadata is not None:
        policy.metadata.update(payload.metadata)
    policy.updated_by = identity.actor
    updated = authz.upsert_policy(policy)

    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        operation="metadata_update",
        authorization_result="ALLOW",
        reason_code=decision.reason_code,
        correlation_id=_cid(request),
    )
    return updated.model_dump(mode="json")


@router.post("/datasets/{dataset_id}/permissions")
def update_steward_dataset_permissions(
    dataset_id: str,
    payload: StewardPermissionsUpdateRequest,
    request: Request,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    authz, gov, memberships, _, _ = _get_portal_services(request)
    tenant_id, trusted_tenants = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="permission_update",
        dataset_id=dataset_id,
    )
    try:
        decision = authz.authorize(
            identity=identity,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="manage_access",
            allowed_tenants=[tenant_id] if x_tenant_id else trusted_tenants,
        )
    except DatasetAuthorizationError as exc:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="permission_update",
            authorization_result="DENY",
            reason_code=exc.reason_code,
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail=f"{exc.reason_code}: Permission management denied.") from exc

    policy = authz.get_policy(dataset_id)
    assert policy is not None
    if payload.allowed_roles is not None:
        policy.allowed_roles = list(payload.allowed_roles)
    if payload.allowed_actors is not None:
        policy.allowed_actors = list(payload.allowed_actors)
    if payload.denied_actors is not None:
        policy.denied_actors = list(payload.denied_actors)
    if payload.allowed_operations is not None:
        policy.allowed_operations = list(payload.allowed_operations)
    if payload.allowed_fields is not None:
        policy.allowed_fields = list(payload.allowed_fields)
    if payload.restricted_fields is not None:
        policy.restricted_fields = list(payload.restricted_fields)
    if payload.stewards is not None:
        if not is_platform_admin(identity):
            raise HTTPException(
                status_code=403,
                detail="DENY:ADMIN_REQUIRED: Only administrators may reassign dataset stewards.",
            )
        policy.stewards = list(payload.stewards)
    policy.updated_by = identity.actor
    updated = authz.upsert_policy(policy)

    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        operation="permission_update",
        authorization_result="ALLOW",
        reason_code=decision.reason_code,
        correlation_id=_cid(request),
    )
    return updated.model_dump(mode="json")


@router.post("/admin/datasets/policy")
def admin_upsert_dataset_policy(
    policy: DatasetPolicy,
    request: Request,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    authz, gov, memberships, _, _ = _get_portal_services(request)
    tenant_id, trusted_tenants = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="admin_policy_upsert",
        dataset_id=policy.dataset_id,
    )
    if not is_platform_admin(identity):
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=policy.dataset_id,
            operation="admin_policy_upsert",
            authorization_result="DENY",
            reason_code="DENY:INSUFFICIENT_ROLE",
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail="DENY:INSUFFICIENT_ROLE: Administrator role required.")
    if policy.tenant_id not in trusted_tenants:
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=policy.dataset_id,
            operation="admin_policy_upsert",
            authorization_result="DENY",
            reason_code="DENY:CROSS_TENANT_POLICY_WRITE",
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail="DENY:CROSS_TENANT_POLICY_WRITE")
    policy.updated_by = identity.actor
    saved = authz.upsert_policy(policy)
    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=policy.dataset_id,
        operation="admin_policy_upsert",
        authorization_result="ALLOW",
        reason_code="ALLOW:ADMIN_POLICY_SAVED",
        correlation_id=_cid(request),
    )
    return saved.model_dump(mode="json")


@router.post("/admin/tenants/memberships")
def admin_set_tenant_membership(
    payload: AdminTenantMembershipRequest,
    request: Request,
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    _, gov, memberships, _, _ = _get_portal_services(request)
    tenant_id, _ = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="admin_tenant_membership_update",
    )
    if not is_platform_admin(identity):
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=None,
            operation="admin_tenant_membership_update",
            authorization_result="DENY",
            reason_code="DENY:INSUFFICIENT_ROLE",
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail="DENY:INSUFFICIENT_ROLE: Administrator role required.")
    try:
        saved = memberships.set_membership(
            actor=payload.actor,
            allowed_tenants=payload.allowed_tenants,
            updated_by=identity.actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=None,
        resource_id=payload.actor,
        operation="admin_tenant_membership_update",
        authorization_result="ALLOW",
        reason_code="ALLOW:TENANT_MEMBERSHIP_UPDATED",
        correlation_id=_cid(request),
    )
    return saved


@router.get("/audit")
def list_portal_audit(
    request: Request,
    dataset_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    x_tenant_id: Optional[str] = Header(default=None, alias="X-Tenant-Id"),
    identity: AuthIdentity = Depends(get_identity),
) -> Dict[str, Any]:
    _, gov, memberships, _, _ = _get_portal_services(request)
    tenant_id, _ = _resolve_portal_tenant(
        request=request,
        identity=identity,
        x_tenant_id=x_tenant_id,
        memberships=memberships,
        gov=gov,
        operation="audit_read",
        dataset_id=dataset_id,
    )
    if not is_platform_admin(identity):
        gov.record_audit(
            actor=identity.actor,
            tenant_id=tenant_id,
            dataset_id=dataset_id,
            operation="audit_read",
            authorization_result="DENY",
            reason_code="DENY:INSUFFICIENT_ROLE",
            correlation_id=_cid(request),
        )
        raise HTTPException(status_code=403, detail="DENY:INSUFFICIENT_ROLE: Administrator role required.")
    events = gov.list_audit_events(tenant_id=tenant_id, dataset_id=dataset_id, limit=limit)
    gov.record_audit(
        actor=identity.actor,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        operation="audit_read",
        authorization_result="ALLOW",
        reason_code="ALLOW:AUDIT_READ",
        correlation_id=_cid(request),
    )
    return {"tenant_id": tenant_id, "count": len(events), "events": events}
