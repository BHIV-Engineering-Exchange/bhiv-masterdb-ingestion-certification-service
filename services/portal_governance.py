"""
Governed Portal Query, Export, and Security Audit Service.

Provides:
- Governed structured queries with query_id ownership & tenant binding (IDOR-safe)
- Governed CSV exports with one-time SHA-256 hashed download tokens,
  export ownership validation, and reuse prevention
- Structured portal audit log records (actor, tenant_id, dataset_id,
  operation, authorization_result, timestamp, correlation_id) with zero secret
  or credential leakage
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import io
import secrets
import threading
import uuid
from typing import Any, Dict, List, Optional

from services.artifact_store import ArtifactStore


class ExportAccessError(PermissionError):
    def __init__(self, message: str, status_code: int = 403, reason_code: str = "DENY:EXPORT_FORBIDDEN") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.reason_code = reason_code


class QueryAccessError(PermissionError):
    def __init__(self, message: str, status_code: int = 403, reason_code: str = "DENY:QUERY_FORBIDDEN") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.reason_code = reason_code


def _hash_download_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class PortalGovernanceService:
    """Manages governed queries, one-time CSV exports, and sanitized portal audit logs."""

    def __init__(
        self,
        export_store: Optional[Any] = None,
        query_store: Optional[Any] = None,
        audit_store: Optional[Any] = None,
        export_store_dir: str = "portal_exports_store",
        query_store_dir: str = "portal_queries_store",
        audit_store_dir: str = "portal_audit_store",
        export_ttl_seconds: int = 300,
    ) -> None:
        self._export_store = export_store or ArtifactStore(reports_dir=export_store_dir)
        self._query_store = query_store or ArtifactStore(reports_dir=query_store_dir)
        self._audit_store = audit_store or ArtifactStore(reports_dir=audit_store_dir)
        self._export_ttl_seconds = max(30, int(export_ttl_seconds))
        self._lock = threading.Lock()

    # -- Audit Logging -------------------------------------------------------

    def record_audit(
        self,
        *,
        actor: str,
        tenant_id: Optional[str],
        dataset_id: Optional[str],
        operation: str,
        authorization_result: str,
        reason_code: str,
        correlation_id: Optional[str] = None,
        resource_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ts = datetime.now(timezone.utc).isoformat()
        cid = correlation_id or uuid.uuid4().hex
        entry = {
            "audit_id": f"aud-{uuid.uuid4().hex[:12]}",
            "timestamp": ts,
            "actor": actor or "anonymous",
            "tenant_id": tenant_id or "unresolved",
            "dataset_id": dataset_id,
            "resource_id": resource_id,
            "operation": operation,
            "authorization_result": authorization_result,
            "reason_code": reason_code,
            "correlation_id": cid,
        }
        self._audit_store.save(entry["audit_id"], entry)
        return entry

    def list_audit_events(
        self,
        *,
        tenant_id: Optional[str] = None,
        dataset_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        all_entries = self._audit_store.list_all()
        filtered = []
        for item in all_entries:
            if not isinstance(item, dict):
                continue
            if tenant_id and item.get("tenant_id") != tenant_id:
                continue
            if dataset_id and item.get("dataset_id") != dataset_id:
                continue
            filtered.append(item)
        filtered.sort(key=lambda x: str(x.get("timestamp") or ""), reverse=True)
        return filtered[: max(1, min(limit, 500))]

    # -- Governed Queries ----------------------------------------------------

    def execute_query(
        self,
        *,
        actor: str,
        tenant_id: str,
        dataset_id: str,
        records: List[Dict[str, Any]],
        filters: Optional[Dict[str, Any]] = None,
        selected_fields: Optional[List[str]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        matched: List[Dict[str, Any]] = []
        clean_filters = {str(k): v for k, v in (filters or {}).items() if v is not None and str(v) != ""}
        for row in records:
            if not isinstance(row, dict):
                continue
            ok = True
            for fk, fv in clean_filters.items():
                if fk not in row or str(row.get(fk)).lower() != str(fv).lower():
                    ok = False
                    break
            if not ok:
                continue
            if selected_fields:
                row = {k: row[k] for k in selected_fields if k in row}
            matched.append(row)

        total = len(matched)
        page = matched[offset : offset + limit]
        query_id = f"qry-{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        record = {
            "query_id": query_id,
            "dataset_id": dataset_id,
            "tenant_id": tenant_id,
            "actor": actor,
            "filters": clean_filters,
            "selected_fields": list(selected_fields) if selected_fields else None,
            "total_matched": total,
            "returned_count": len(page),
            "limit": limit,
            "offset": offset,
            "created_at": now,
        }
        self._query_store.save(query_id, record)
        return {
            **record,
            "records": page,
        }

    def get_query_metadata(
        self,
        *,
        query_id: str,
        actor: str,
        tenant_id: str,
    ) -> Dict[str, Any]:
        rec = self._query_store.load(query_id)
        if not isinstance(rec, dict):
            raise QueryAccessError("Query not found.", status_code=404, reason_code="DENY:QUERY_NOT_FOUND")
        if rec.get("tenant_id") != tenant_id or rec.get("actor") != actor:
            raise QueryAccessError(
                "Not authorized to access this query.",
                status_code=403,
                reason_code="DENY:QUERY_IDOR_BLOCKED",
            )
        return rec

    # -- Governed CSV Exports ------------------------------------------------

    def create_csv_export(
        self,
        *,
        actor: str,
        tenant_id: str,
        dataset_id: str,
        records: List[Dict[str, Any]],
        selected_fields: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        # Build CSV strictly from already-authorized, field-filtered records
        columns: List[str] = []
        if selected_fields:
            columns = [str(c) for c in selected_fields]
        else:
            for row in records:
                if isinstance(row, dict):
                    for k in row.keys():
                        if k not in columns:
                            columns.append(k)

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
        if columns:
            writer.writeheader()
            for row in records:
                if isinstance(row, dict):
                    writer.writerow({k: row.get(k, "") for k in columns})
        csv_text = buf.getvalue()

        export_id = f"exp-{uuid.uuid4().hex[:12]}"
        raw_token = f"exptok_{secrets.token_urlsafe(24)}"
        now_dt = datetime.now(timezone.utc)
        expires_dt = now_dt + timedelta(seconds=self._export_ttl_seconds)

        stored = {
            "export_id": export_id,
            "dataset_id": dataset_id,
            "tenant_id": tenant_id,
            "actor": actor,
            "format": "csv",
            "row_count": len(records),
            "columns": columns,
            "status": "READY",
            "download_token_hash": _hash_download_token(raw_token),
            "created_at": now_dt.isoformat(),
            "expires_at": expires_dt.isoformat(),
            "downloaded_at": None,
            "csv_content": csv_text,
        }
        self._export_store.save(export_id, stored)
        return {
            "export_id": export_id,
            "dataset_id": dataset_id,
            "tenant_id": tenant_id,
            "format": "csv",
            "row_count": len(records),
            "columns": columns,
            "status": "READY",
            "created_at": stored["created_at"],
            "expires_at": stored["expires_at"],
            "download_url": f"/portal/exports/{export_id}/download?token={raw_token}",
        }

    def consume_csv_export(
        self,
        *,
        export_id: str,
        download_token: Optional[str],
        actor: str,
        tenant_id: str,
    ) -> Dict[str, Any]:
        with self._lock:
            rec = self._export_store.load(export_id)
            if not isinstance(rec, dict):
                raise ExportAccessError("Export not found.", status_code=404, reason_code="DENY:EXPORT_NOT_FOUND")

            if rec.get("tenant_id") != tenant_id or rec.get("actor") != actor:
                raise ExportAccessError(
                    "Not authorized to download this export.",
                    status_code=403,
                    reason_code="DENY:EXPORT_IDOR_BLOCKED",
                )

            if rec.get("status") != "READY":
                raise ExportAccessError(
                    "Export URL has already been used or revoked.",
                    status_code=410,
                    reason_code="DENY:EXPORT_URL_REUSE_BLOCKED",
                )

            expires_at_raw = rec.get("expires_at")
            if expires_at_raw:
                try:
                    exp_dt = datetime.fromisoformat(str(expires_at_raw))
                    if datetime.now(timezone.utc) >= exp_dt:
                        rec["status"] = "EXPIRED"
                        self._export_store.save(export_id, rec)
                        raise ExportAccessError(
                            "Export URL has expired.",
                            status_code=410,
                            reason_code="DENY:EXPORT_EXPIRED",
                        )
                except ValueError:
                    pass

            if not download_token or not isinstance(download_token, str):
                raise ExportAccessError(
                    "Missing export download token.",
                    status_code=403,
                    reason_code="DENY:EXPORT_TOKEN_MISSING",
                )
            supplied_hash = _hash_download_token(download_token.strip())
            expected_hash = str(rec.get("download_token_hash") or "")
            if not expected_hash or not hmac.compare_digest(supplied_hash, expected_hash):
                raise ExportAccessError(
                    "Invalid export download token.",
                    status_code=403,
                    reason_code="DENY:EXPORT_TOKEN_INVALID",
                )

            rec["status"] = "DOWNLOADED"
            rec["downloaded_at"] = datetime.now(timezone.utc).isoformat()
            self._export_store.save(export_id, rec)
            return {
                "export_id": export_id,
                "dataset_id": rec.get("dataset_id"),
                "filename": f"{rec.get('dataset_id', 'dataset')}_{export_id}.csv",
                "csv_content": rec.get("csv_content", ""),
            }
