"""Durable PostgreSQL/SQLite service for CMO WorkflowRecord persistence."""
from datetime import datetime, timezone
import hashlib
import json
import os
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import desc, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from services.cmo.models import (
    CmoWorkflowAuditORM,
    CmoWorkflowRecordORM,
    WorkflowCreatePayload,
    WorkflowListResponse,
    WorkflowRecordEnvelope,
    WorkflowRecordSchema,
    WorkflowStatus,
    WorkflowUpdatePayload,
)
from services.cmo.schema import configure_cmo_engine, migrate_cmo_schema


class CmoWorkflowValidationError(ValueError):
    """Raised when a workflow payload fails semantic validation."""


class CmoWorkflowNotFoundError(LookupError):
    """Raised when a workflow record does not exist in the caller's tenant."""


class CmoWorkflowConflictError(RuntimeError):
    """Raised on duplicate request_id, idempotency conflict, or finalized workflow."""


class CmoWorkflowPreconditionError(RuntimeError):
    """Raised when If-Match ETag/version does not match the stored version."""


def _canonical_hash(obj: Any) -> str:
    serialized = json.dumps(obj, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


class CmoWorkflowService:
    """Transactional persistence service for CMO WorkflowRecords."""

    def __init__(self, database_url: str, *, auto_migrate: Optional[bool] = None) -> None:
        self.database_url = database_url
        self.engine = configure_cmo_engine(database_url)
        if auto_migrate is None:
            is_prod = (
                os.environ.get("ENVIRONMENT") or os.environ.get("APP_ENV") or os.environ.get("MASTERDB_ENV") or ""
            ).strip().lower() in ("production", "prod")
            is_sqlite = database_url.strip().lower().startswith("sqlite")
            auto_migrate = (not is_prod) or is_sqlite or (
                os.environ.get("CMO_AUTO_MIGRATE", "").strip().lower() in ("true", "1", "yes")
            )
        if auto_migrate:
            migrate_cmo_schema(self.engine)

    def health_check(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    @staticmethod
    def _to_envelope(row: CmoWorkflowRecordORM) -> WorkflowRecordEnvelope:
        rec = WorkflowRecordSchema.model_validate_json(row.record_json)
        return WorkflowRecordEnvelope(tenant_id=row.tenant_id, version=row.version, record=rec)

    def create_workflow(
        self,
        *,
        tenant_id: str,
        actor: str,
        payload: WorkflowCreatePayload,
        idempotency_key: str,
        trace_id: Optional[str] = None,
    ) -> Tuple[WorkflowRecordEnvelope, bool]:
        """Atomically create a WorkflowRecord or return idempotent replay."""
        if not idempotency_key or not idempotency_key.strip():
            raise CmoWorkflowValidationError("Idempotency-Key header is required.")
        idem = idempotency_key.strip()
        rec = payload.record
        if rec.request.request_id != rec.request_id:
            raise CmoWorkflowValidationError("record.request.request_id must match record.request_id.")

        rec_dict = rec.model_dump(mode="json")
        p_hash = _canonical_hash(rec_dict)
        now_iso = datetime.now(timezone.utc).isoformat()
        eff_trace = trace_id or rec.trace_id

        try:
            with Session(self.engine) as session:
                with session.begin():
                    existing_idem = session.execute(
                        select(CmoWorkflowRecordORM).where(
                            CmoWorkflowRecordORM.tenant_id == tenant_id,
                            CmoWorkflowRecordORM.idempotency_key == idem,
                        )
                    ).scalar_one_or_none()
                    if existing_idem is not None:
                        if existing_idem.payload_hash == p_hash:
                            return self._to_envelope(existing_idem), False
                        raise CmoWorkflowConflictError(
                            f"Idempotency-Key '{idem}' was already used with a different payload."
                        )

                    existing_req = session.execute(
                        select(CmoWorkflowRecordORM).where(
                            CmoWorkflowRecordORM.tenant_id == tenant_id,
                            CmoWorkflowRecordORM.request_id == rec.request_id,
                        )
                    ).scalar_one_or_none()
                    if existing_req is not None:
                        raise CmoWorkflowConflictError(
                            f"WorkflowRecord '{rec.request_id}' already exists for tenant '{tenant_id}'."
                        )

                    row = CmoWorkflowRecordORM(
                        tenant_id=tenant_id,
                        request_id=rec.request_id,
                        status=rec.status.value,
                        department=rec.request.department,
                        trace_id=eff_trace,
                        version=1,
                        idempotency_key=idem,
                        payload_hash=p_hash,
                        record_json=json.dumps(rec_dict, sort_keys=True),
                        created_at=rec.created_at,
                        updated_at=rec.updated_at,
                    )
                    session.add(row)
                    session.flush()

                    audit = CmoWorkflowAuditORM(
                        tenant_id=tenant_id,
                        request_id=rec.request_id,
                        action="WORKFLOW_CREATED",
                        actor=actor,
                        version=1,
                        idempotency_key=idem,
                        trace_id=eff_trace,
                        details_json=json.dumps({"status": rec.status.value, "payload_hash": p_hash}),
                        created_at=now_iso,
                    )
                    session.add(audit)
                    return self._to_envelope(row), True
        except IntegrityError as exc:
            # Concurrent race on unique constraint: re-check idempotency
            with Session(self.engine) as session:
                existing_idem = session.execute(
                    select(CmoWorkflowRecordORM).where(
                        CmoWorkflowRecordORM.tenant_id == tenant_id,
                        CmoWorkflowRecordORM.idempotency_key == idem,
                    )
                ).scalar_one_or_none()
                if existing_idem is not None and existing_idem.payload_hash == p_hash:
                    return self._to_envelope(existing_idem), False
            raise CmoWorkflowConflictError(
                f"Concurrent conflict creating WorkflowRecord '{rec.request_id}'."
            ) from exc

    def get_workflow(self, *, tenant_id: str, request_id: str) -> WorkflowRecordEnvelope:
        with Session(self.engine) as session:
            row = session.execute(
                select(CmoWorkflowRecordORM).where(
                    CmoWorkflowRecordORM.tenant_id == tenant_id,
                    CmoWorkflowRecordORM.request_id == request_id,
                )
            ).scalar_one_or_none()
            if row is None:
                raise CmoWorkflowNotFoundError(f"WorkflowRecord '{request_id}' not found.")
            return self._to_envelope(row)

    def list_workflows(
        self,
        *,
        tenant_id: str,
        status: Optional[WorkflowStatus] = None,
        department: Optional[str] = None,
        limit: int = 50,
        cursor: Optional[str] = None,
    ) -> WorkflowListResponse:
        safe_limit = max(1, min(limit, 200))
        with Session(self.engine) as session:
            stmt = select(CmoWorkflowRecordORM).where(CmoWorkflowRecordORM.tenant_id == tenant_id)
            if status is not None:
                stmt = stmt.where(CmoWorkflowRecordORM.status == status.value)
            if department:
                stmt = stmt.where(CmoWorkflowRecordORM.department == department)
            if cursor:
                try:
                    cursor_id = int(cursor)
                except ValueError as exc:
                    raise CmoWorkflowValidationError("Invalid pagination cursor.") from exc
                stmt = stmt.where(CmoWorkflowRecordORM.id < cursor_id)

            stmt = stmt.order_by(desc(CmoWorkflowRecordORM.id)).limit(safe_limit + 1)
            rows = list(session.execute(stmt).scalars().all())
            has_more = len(rows) > safe_limit
            page_rows = rows[:safe_limit]
            next_cursor = str(page_rows[-1].id) if has_more and page_rows else None
            return WorkflowListResponse(
                items=[self._to_envelope(r) for r in page_rows],
                count=len(page_rows),
                next_cursor=next_cursor,
            )

    def update_workflow(
        self,
        *,
        tenant_id: str,
        actor: str,
        request_id: str,
        payload: WorkflowUpdatePayload,
        expected_version: int,
        idempotency_key: str,
        trace_id: Optional[str] = None,
    ) -> WorkflowRecordEnvelope:
        if not idempotency_key or not idempotency_key.strip():
            raise CmoWorkflowValidationError("Idempotency-Key header is required.")
        idem = idempotency_key.strip()
        upd_dict = payload.model_dump(mode="json")
        upd_hash = _canonical_hash(upd_dict)
        now_iso = datetime.now(timezone.utc).isoformat()

        with Session(self.engine) as session:
            with session.begin():
                row = session.execute(
                    select(CmoWorkflowRecordORM)
                    .where(
                        CmoWorkflowRecordORM.tenant_id == tenant_id,
                        CmoWorkflowRecordORM.request_id == request_id,
                    )
                    .with_for_update()
                ).scalar_one_or_none()
                if row is None:
                    raise CmoWorkflowNotFoundError(f"WorkflowRecord '{request_id}' not found.")

                prior_audit = session.execute(
                    select(CmoWorkflowAuditORM).where(
                        CmoWorkflowAuditORM.tenant_id == tenant_id,
                        CmoWorkflowAuditORM.request_id == request_id,
                        CmoWorkflowAuditORM.idempotency_key == idem,
                        CmoWorkflowAuditORM.action == "WORKFLOW_UPDATED",
                    )
                ).scalar_one_or_none()
                if prior_audit is not None:
                    details = json.loads(prior_audit.details_json)
                    if details.get("update_hash") == upd_hash:
                        return self._to_envelope(row)
                    raise CmoWorkflowConflictError(
                        f"Idempotency-Key '{idem}' was already used for a different update."
                    )

                if row.version != expected_version:
                    raise CmoWorkflowPreconditionError(
                        f"Version mismatch: expected {expected_version}, current {row.version}."
                    )

                if row.status in (WorkflowStatus.APPROVED.value, WorkflowStatus.REJECTED.value):
                    raise CmoWorkflowConflictError(
                        f"WorkflowRecord '{request_id}' is already finalized ({row.status})."
                    )

                if payload.status in (WorkflowStatus.APPROVED, WorkflowStatus.REJECTED):
                    if row.status != WorkflowStatus.AWAITING_APPROVAL.value:
                        raise CmoWorkflowConflictError(
                            f"Human decision '{payload.status.value}' requires AWAITING_APPROVAL state, got '{row.status}'."
                        )
                    if payload.approval is None:
                        raise CmoWorkflowValidationError(
                            f"Human decision '{payload.status.value}' requires an approval decision record."
                        )

                rec_dict = json.loads(row.record_json)
                rec_dict["status"] = payload.status.value
                rec_dict["updated_at"] = payload.updated_at
                if payload.approval is not None:
                    if payload.approval.request_id != request_id:
                        raise CmoWorkflowValidationError("approval.request_id must match path request_id.")
                    rec_dict["approval"] = payload.approval.model_dump(mode="json")
                if payload.history is not None:
                    rec_dict["history"] = payload.history

                validated = WorkflowRecordSchema.model_validate(rec_dict)
                row.status = validated.status.value
                row.updated_at = validated.updated_at
                row.version = row.version + 1
                row.record_json = json.dumps(validated.model_dump(mode="json"), sort_keys=True)

                audit = CmoWorkflowAuditORM(
                    tenant_id=tenant_id,
                    request_id=request_id,
                    action="WORKFLOW_UPDATED",
                    actor=actor,
                    version=row.version,
                    idempotency_key=idem,
                    trace_id=trace_id or row.trace_id,
                    details_json=json.dumps({"status": row.status, "update_hash": upd_hash}),
                    created_at=now_iso,
                )
                session.add(audit)
                session.flush()
                return self._to_envelope(row)

    def get_audit_history(self, *, tenant_id: str, request_id: str) -> List[Dict[str, Any]]:
        with Session(self.engine) as session:
            rows = session.execute(
                select(CmoWorkflowAuditORM)
                .where(
                    CmoWorkflowAuditORM.tenant_id == tenant_id,
                    CmoWorkflowAuditORM.request_id == request_id,
                )
                .order_by(CmoWorkflowAuditORM.id.asc())
            ).scalars().all()
            return [
                {
                    "id": r.id,
                    "tenant_id": r.tenant_id,
                    "request_id": r.request_id,
                    "action": r.action,
                    "actor": r.actor,
                    "version": r.version,
                    "trace_id": r.trace_id,
                    "details": json.loads(r.details_json),
                    "created_at": r.created_at,
                }
                for r in rows
            ]
