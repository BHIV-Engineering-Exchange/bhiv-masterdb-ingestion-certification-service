# MASTERDB Tenant Security Implementation Report

**Date:** 2026-12-30  
**Scope:** Tenant-aware authentication, dataset-level RBAC, IDOR prevention, and audit logging.

---

## 1. Tenant-Aware Authentication (`auth/tenant.py`, `auth/service.py`, `auth/browser_session.py`)

- **Trusted Claim & Mapping Resolution:**
  - `AuthService.decode_token` extracts `tenant_id` / `allowed_tenants` (and `sarathi:tenant_id` / `sarathi:allowed_tenants`) from verified RS256, EdDSA, and HS256 JWTs.
  - `_create_sso_browser_session` resolves tenant context from trusted Pravesh claims, `AUTH_ALLOWED_TENANTS_<ACTOR>`, and `TenantMembershipStore`, storing it in the server-side `BrowserSession`.
- **Anti-Spoofing & Fail-Closed Enforcement:**
  - `resolve_tenant_context()` **never** trusts frontend-supplied `X-Tenant-Id` headers directly. If `X-Tenant-Id` is supplied and is not in the caller's resolved `allowed_tenants`, it fails with HTTP 403 (`DENY:CROSS_TENANT_ACCESS`).
  - If no tenant can be resolved from verified claims or server-side mappings, `resolve_tenant_context(..., fail_closed=True)` raises `TenantContextError` → HTTP 403 (`DENY:TENANT_UNRESOLVED`).

## 2. Dataset Ownership & Least-Privilege RBAC (`services/dataset_authorization.py`)

- **Independent Dataset Policies (`DatasetPolicy`):**
  - Every dataset policy specifies `tenant_id`, `owner`, `stewards`, `allowed_roles`, `allowed_actors`, `denied_actors`, `allowed_operations`, `allowed_fields`, and `restricted_fields`.
  - Belonging to the owning tenant does **not** grant dataset access unless the caller's role or actor is explicitly authorized by the dataset's policy.
- **Role Separation:**
  - `engineer`: permitted `read`, `preview`, `query`, `export`, `stream` (subject to dataset policy). Denied `manage_metadata`, `manage_access`, and admin operations.
  - `dataset_steward` / `steward`: permitted `manage_metadata`, `manage_certification`, and `manage_access` **only** on datasets where they are listed in `stewards` or `owner`. Cannot reassign stewards or access `/portal/audit`.
  - `bhiv-admin` / `admin`: permitted administrative operations (`POST /portal/admin/tenants/memberships`, `POST /portal/admin/datasets/policy`, `GET /portal/audit`) strictly scoped to their authorized tenant(s).
- **Field-Level Enforcement:**
  - `DatasetAuthorizationService.filter_record_fields()` strips `restricted_fields` and enforces `allowed_fields` projection for non-steward/non-admin callers across details, preview, query, and CSV export.

## 3. IDOR Prevention

- **Dataset IDs (`/portal/datasets/{dataset_id}*`):** Validated against resolved `tenant_id` and dataset-level `DatasetPolicy` on every request.
- **Query IDs (`GET /portal/queries/{query_id}`):** Bound to `(actor, tenant_id)`; cross-user or cross-tenant access returns HTTP 403 (`DENY:QUERY_IDOR_BLOCKED`).
- **Export IDs & Download URLs (`GET /portal/exports/{export_id}/download`):**
  - Bound to `(actor, tenant_id)` and a one-time `exptok_*` token stored only as SHA-256 (`download_token_hash`).
  - Verified with `hmac.compare_digest()`; once consumed (`status = "DOWNLOADED"`) or expired, reuse is blocked with HTTP 410 (`DENY:EXPORT_URL_REUSE_BLOCKED`).
- **Ingestion Jobs (`GET /ingest/jobs/{job_id}`, `GET /ingest/jobs`):** Restricted to job owner (`job.actor == identity.actor`) or admin/operator roles.
- **Upload Jobs & Access Grants:** Existing ownership checks on `/upload/*` and SHA-256 hashed `tok_*` grant lookups on `/access/*` preserved.

## 4. Audit Logging & Persistence (`services/portal_governance.py`, `main.py`)

- Every portal operation (`catalog_list`, `dataset_detail`, `data_preview`, `query_execute`, `query_read`, `export_create`, `export_download`, `metadata_update`, `permission_update`, `admin_*`, `audit_read`) records:
  - `actor`, `tenant_id`, `dataset_id`, `resource_id`, `operation`, `authorization_result` (`ALLOW`/`DENY`), `reason_code`, `timestamp`, and `correlation_id`.
- Passwords, JWTs, private keys, CSRF tokens, session IDs, and raw export download tokens are never persisted in audit records.
- Persistence uses `SqlArtifactStore` (`MASTERDB_DATABASE_URL`) in production/SQL mode (enforced fail-closed by `main.py`) and `_persist_path(...)` in local non-SQL mode.
