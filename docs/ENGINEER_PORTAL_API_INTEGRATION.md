# MASTERDB Engineer Portal — API Integration Documentation

## Authentication & Session Endpoints (Existing)
- `GET /auth/sso/status` — Public SSO configuration metadata (`manual_token_entry_required: false`).
- `GET /auth/sso/login?next=/portal` — Redirects to Pravesh SSO login.
- `GET /auth/sso/callback` / `POST /auth/sso/callback` — Exchanges Pravesh assertion (`blackhole_token`/`bhiv_token`) for `HttpOnly` `masterdb_session` + `masterdb_csrf` cookies with server-resolved `roles` and `tenant_id`.
- `GET /auth/session` / `GET /auth/me` — Returns active session metadata (no secrets/JWTs).
- `POST /auth/logout` — Requires `X-CSRF-Token`; revokes server-side session and clears cookies.

## Engineer Portal Endpoints (`/portal/*`)
All `/portal/*` endpoints require `get_identity` (SSO session cookie or RS256/EdDSA Bearer JWT) and resolve `tenant_id` fail-closed from trusted claims or server-side mappings.

- `GET /portal` — Serves the React Engineer Portal SPA (`frontend/engineer-portal.html`).
- `GET /portal/datasets` — Paginated, searchable, filterable (`category`, `owner`, `certification_status`, `limit`, `offset`) catalog of datasets authorized for the caller's tenant and role.
- `GET /portal/datasets/{dataset_id}` — Dataset details, tenant ownership, metadata, permitted columns, access level, and available operations.
- `GET /portal/datasets/{dataset_id}/preview` — Paginated, field-filtered record preview (`limit`, `offset`).
- `POST /portal/datasets/{dataset_id}/query` — Governed structured query returning `query_id` and paginated records.
- `GET /portal/queries/{query_id}` — Returns query metadata only to the owning `(actor, tenant_id)`.
- `POST /portal/datasets/{dataset_id}/export` — Creates a governed CSV export (`export_id`) with a one-time `download_url`.
- `GET /portal/exports/{export_id}/download?token=...` — Validates `(actor, tenant_id)` ownership and SHA-256 token hash, streams `text/csv`, and marks the export consumed (preventing URL reuse).
- `PATCH /portal/datasets/{dataset_id}/metadata` — Dataset Steward (assigned) / Admin metadata & certification update.
- `POST /portal/datasets/{dataset_id}/permissions` — Dataset Steward (assigned) / Admin dataset access policy update.
- `POST /portal/admin/tenants/memberships` — Admin-only tenant membership management.
- `POST /portal/admin/datasets/policy` — Admin-only dataset policy onboarding within authorized tenant(s).
- `GET /portal/audit` — Admin-only sanitized portal audit log scoped to caller's tenant.
