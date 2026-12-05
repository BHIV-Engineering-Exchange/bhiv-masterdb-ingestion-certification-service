# VAJRA MasterDB Integration Contract Audit

**Auditor:** Antigravity (Read-Only Contract Audit)  
**Date:** 2026-12-05  
**Repository:** `bhiv-masterdb-ingestion-certification-service`  
**PR:** `#17` (`Feat/hariom vajra masterdb`)  
**Branch:** `feat/hariom-vajra-masterdb`  
**HEAD:** `b6c91e8` (`fix: harden VAJRA MasterDB authorization`)  
**Companion Repository Cross-Checked:** `bhiv-VAJRA_Blockchain`  

> **Audit Scope & Policy:** Strict read-only audit of source code and tests at HEAD `b6c91e8`. No source code was modified, and no `git add`, `git commit`, `git push`, `git merge`, or deployment action was performed. No secrets are disclosed.

---

## Executive Summary

| Question | Audit Focus | Verdict |
|---|---|---|
| **Q1** | Verify all 5 requested entities in actual code | **VERIFIED** |
| **Q2** | Identify exact auth headers, token requirements, and DB connection configuration needed by `services/wallet` and `core/relay-chain` | **VERIFIED** |
| **Q3** | Verify exact `GET` Intelligence Events response structure, pagination cursor, permission and opt-out status endpoints | **VERIFIED** |
| **Q4** | Identify deployment prerequisites and blockers | **VERIFIED** |

**Test Verification (Post-Remediation on `feat/hariom-vajra-masterdb`):**
- Focused Suite (`pytest tests/test_vajra_masterdb.py tests/test_persistence_security.py tests/test_authentication_security.py tests/test_endpoint_access_matrix.py -v --tb=short`): **141 passed, 0 failed, 3 warnings in 38.30s** (`20/20` in `tests/test_vajra_masterdb.py`).
- Full Regression Suite (`pytest -q`): **987 passed, 0 failed, 4 warnings in 237.58s**.
- Note: Executed outside Windows sandbox (`BypassSandbox`) because FastAPI `TestClient` uses `asyncio.socketpair` loopback.

---

## Q1: Verification of All 5 Requested Entities — **VERIFIED**

All 5 entities are defined as SQLAlchemy 2.0 ORM models under `VajraBase` (`MetaData(schema="vajra")` in `services/vajra/models.py:32,82-83`) and initialized idempotently by `migrate_vajra_schema()` (`services/vajra/schema.py:30-35`). On PostgreSQL, `CREATE SCHEMA IF NOT EXISTS vajra` is executed; on SQLite, `schema_translate_map={"vajra": None}` (`services/vajra/schema.py:25-26`) maps the tables to the default SQLite database.

| # | Entity / Table | ORM Model & Location | Key Columns, Constraints & Indexes | Security / Validation Rules |
|---|---|---|---|---|
| 1 | `vajra.users` | `VajraUser` (`services/vajra/models.py:86-97`) | `id` (PK, `usr_*`), `username` (unique, indexed), `email` (indexed), `password_hash`, `password_salt`, `status` (`UserStatus`: `active`/`inactive`/`suspended`), `created_at`, `updated_at`, `last_login_at` (nullable) | `password_hash` and `password_salt` are never serialized (`_user_to_dict` at `services/vajra/service.py:580-589`). Passwords hashed with `argon2-cffi` if installed, else `hashlib.scrypt` (`N=16384, r=8, p=1, dklen=32`) + 16-byte random salt (`services/vajra/security.py:49-97`). |
| 2 | `vajra.wallets` | `VajraWallet` (`services/vajra/models.py:100-118`) | `id` (PK, `wal_*`), `user_id` (FK -> `vajra.users.id` `ON DELETE CASCADE`, indexed), `wallet_name`, `address` (unique, indexed), `public_key` (`Text`), `wallet_type` (`WalletType`: `standard`/`multisig`), `status` (`WalletStatus`: `active`/`frozen`/`revoked`), `key_version` (`Integer`, default `1`), `encrypted_key_meta` (nullable `Text`), `created_at`, `updated_at` | `validate_no_plaintext_private_key()` (`services/vajra/security.py:100-122`) rejects PEM private key headers and JSON keys (`private_key`, `priv_key`, `secret_key`, `mnemonic`, `seed_phrase`) with HTTP `422`. |
| 3 | `vajra.transactions` | `VajraTransaction` (`services/vajra/models.py:121-149`) | `id` (PK, `tx_*`), `user_id` (FK -> `vajra.users.id` `ON DELETE CASCADE`, indexed), `wallet_id` (FK -> `vajra.wallets.id` `ON DELETE CASCADE`, indexed), `tx_hash` (unique, indexed), `type` (indexed), `status` (indexed, `TransactionStatus`: `pending`/`completed`/`failed`), `from_address` (indexed), `to_address` (indexed), `token_symbol`, `amount`, `fee` (default `"0"`), `nonce`, `block_height` (indexed, nullable), `block_hash` (nullable), `created_at` (indexed), `completed_at` (nullable) | `amount` and `fee` validated as non-negative decimals (`services/vajra/models.py:197-204,272-280`). `token_symbol` normalized to uppercase (`services/vajra/service.py:276`). |
| 4 | `vajra.permissions_optout` | `VajraPermissionOptOut` (`services/vajra/models.py:152-168`) | `permission_id` (PK, unique, `perm_*`), `subject` (indexed), `requester` (indexed), `scope` (indexed), `state` (indexed, `PermissionState`: `GRANT`/`USE`/`RESTRICT`/`REVOKE`), `trace_id` (indexed), `reason` (nullable), `evidence_ref` (`String(256)`), `created_at`, `updated_at`. Composite index `ix_vajra_perm_subject_req_scope` on `(subject, requester, scope)` | `validate_no_raw_pii()` rejects raw emails and phone numbers; `validate_evidence_ref()` enforces `sha256:<64hex>`, 64-char hex, `urn:...`, or `ipfs://...` (`services/vajra/security.py:129-145`). |
| 5 | `vajra.audit_and_provenance` | `VajraAuditAndProvenance` (`services/vajra/models.py:171-185`) | `id` (PK, `aud_*`), `trace_id` (indexed), `request_id` (indexed), `capability_id` (indexed), `dataset_id` (indexed), `action` (indexed), `actor` (indexed), `content_digest` (`String(64)`), `entry_hash` (`String(64)`, unique), `record_count`, `status` (indexed), `created_at` (indexed) | `content_digest` validated as 64-char SHA-256 hex (`services/vajra/models.py:316-321`). `entry_hash` is a thread-safe chained SHA-256 over `previous_hash` + canonical row fields (`services/vajra/service.py:436-525`, `services/vajra/security.py:153-181`). |

**Test Evidence:** `test_schema_creation_and_idempotency`, `test_unique_username_wallet_address_and_tx_hash`, `test_reject_plaintext_private_key_in_wallet_registration`, `test_required_fields_and_enum_validation`, `test_permissions_zero_pii_and_states_fail_closed`, `test_audit_chain_verification_and_tamper_detection` in `tests/test_vajra_masterdb.py`.

---

## Q2: Auth Headers, Token Requirements & DB Connection Configuration — **VERIFIED**

### 2.1 Auth Headers & Token Requirements (MasterDB API)
1. **HTTP Header (`auth/dependencies.py:12,16-69`)**:
   - All `/vajra/*` and `/vajra/intelligence/*` routes require `Authorization: Bearer <jwt>`.
   - Missing header -> `401 DENY:MISSING_IDENTITY`.
   - Invalid/expired/malformed token -> `401 DENY:INVALID_CREDENTIALS: <reason>`.
   - Optional correlation headers logged by `get_identity`: `X-Correlation-Id`, `X-Request-Id`, `X-Trace-Id` (`auth/dependencies.py:24-28`).
2. **Production vs Non-Production JWT Algorithm (`auth/service.py:110-137, 327-417`)**:
   - **Production (`ENVIRONMENT` / `APP_ENV` / `MASTERDB_ENV` in `{"production", "prod"}`)**:
     - **RS256 is mandatory.** HS256 tokens are rejected (`auth/service.py:415-416`).
     - Local token issuance (`/auth/token` and `_issue_wallet_token` in `api/vajra.py:52-53`) is **disabled**.
     - MasterDB verifies RS256 signatures against `AUTH_JWT_PUBLIC_KEY` or `AUTH_JWT_PUBLIC_KEY_PATH` (>= 2048-bit RSA public key).
   - **Required RS256 JWT Claims (`auth/service.py:333-404`)**:
     - `sub`: non-empty string (maps to `identity.actor`).
     - `iss`: must match `AUTH_ISSUER` (default: `tantra-sarathi`, `masterdb`, `masterdb-production`; `masterdb-test-fixture` is rejected in production).
     - `aud`: string or list of strings intersecting `AUTH_JWT_AUDIENCE` / `AUTH_AUDIENCE` (default: `masterdb`, `tantra-bridge`, `masterdb-production`).
     - `roles`: non-empty list of non-empty strings.
     - `exp` (required, unexpired), `nbf` (if present, valid), `iat` (if present, `<= now + 300s`).
3. **Caller-Specific Requirements**:
   - **`services/wallet`**:
     - `POST /wallet/api/register` and `POST /wallet/api/login` (`api/vajra.py:91-118`) are unauthenticated (username + password in JSON body). In non-production, they return `auth.access_token` (HS256); in production, `auth` is omitted (`api/vajra.py:52-53`).
     - User-scoped routes (`GET /vajra/users/{user_id}`, `POST /vajra/wallets`, `GET /vajra/wallets/{wallet_id}`, `GET /vajra/users/{user_id}/wallets`, `POST /vajra/transactions`, `GET /vajra/transactions`, `GET /vajra/transactions/{tx_id}`) enforce `_require_owner_or_admin()` (`api/vajra.py:73-84`): `identity.actor` must equal `user["username"]` OR caller must hold an admin/operator role.
     - Pravesh SSO contract (`services/vajra/adapters.py:53-114`, aligned with `bhiv-VAJRA_Blockchain/services/wallet/jwt_auth.go:33-86`): sends `Cookie: blackhole_token=<token>` and `Accept: application/json` to `GET {PRAVESH_AUTH_API_URL or AUTH_API_URL}/me` and requires `"vajra"` in `user.allowedApps`.
   - **`core/relay-chain`**:
     - Service/ledger routes (`PATCH /vajra/transactions/{tx_id}`, `POST /vajra/audit`, `GET /vajra/audit/verify`, `POST /vajra/permissions`, `GET /vajra/permissions`, `GET /vajra/users`) require `Depends(require_admin_operator)` (`api/vajra.py:129,216,276,292,302,323`).
     - Its RS256 token MUST carry at least one role in `ADMIN_ROLES` (`{"bhiv-admin", "admin"}`) or `OPERATOR_ROLES` (`{"operator", "bcaes-editor", "ingest:operator", "engineer"}`), or have `sub` listed in `AUTH_ADMIN_ACTORS` (`auth/models.py:8-9`, `auth/dependencies.py:76-82`).
     - `POST /vajra/audit` binds `actor = identity.actor` (`api/vajra.py:305`), overriding any caller-supplied `actor`.
     - Existing `bhiv-VAJRA_Blockchain/core/relay-chain/api/governance_integration_handlers.go:41-42,93-100,253-275` reads `MASTERDB_API_URL` / `MASTERDB_BASE_URL` and `MASTERDB_JWT_TOKEN` and sends `Authorization: Bearer <token>`, but currently only proxies legacy governance routes.

### 2.2 DB Connection Configuration
- **External Services (`services/wallet`, `core/relay-chain`)**: Per `main.py:519-521`, external services **do not** connect directly to MasterDB PostgreSQL with raw DB credentials; they communicate over HTTPS/HTTP to MasterDB's authenticated API (`MASTERDB_API_URL` / `MASTERDB_BASE_URL`).
- **MasterDB Server**:
  - Configured via `MASTERDB_DATABASE_URL` (`main.py:522,552`), e.g. `postgresql://masterdb:<password>@postgres:5432/masterdb` (using `SQLAlchemy==2.0.51` and `psycopg2-binary==2.9.12` from `requirements.txt:15-16`).
  - `VajraRepositoryService` (`services/vajra/service.py:101-105`) calls `configure_vajra_engine(database_url)` and `migrate_vajra_schema(self._engine)` at startup to create the `vajra` schema and all 5 tables.
  - Note: `bhiv-VAJRA_Blockchain/services/wallet/.env.example` still configures local `POSTGRES_*` (`blackhole_wallet`) and `BADGER_*` stores; neither Go service has live MasterDB `/vajra/*` client wiring yet.

---

## Q3: `GET` Intelligence Events, Pagination Cursor, Permission & Opt-Out Status Endpoints — **VERIFIED**

### 3.1 `GET /vajra/intelligence/events` (`api/vajra.py:333-384`)
- **Auth:** `Depends(get_identity)` (`Authorization: Bearer <jwt>`).
- **Read-Only Enforcement:** Only `GET` is registered; `POST` returns `405 Method Not Allowed` (`tests/test_vajra_masterdb.py:399`).
- **Query Parameters:**
  - `cursor` (`Optional[str]`)
  - `limit` (`int`, default `20`, `1 <= limit <= 100`)
  - `trace_id` (`Optional[str]`)
  - `action` (`Optional[str]`)
  - `subject` (`Optional[str]`), `requester` (`Optional[str]`), `scope` (`Optional[str]`)
- **Permission Verification Gate (`api/vajra.py:351-371`):**
  - Providing only one of `subject` or `scope` -> `400 Bad Request`.
  - Omitting both `subject` and `scope` -> permitted **only** for admin/operator; non-admin callers receive `403 Forbidden`.
  - Providing both `subject` and `scope` -> `effective_requester` is `(requester or identity.actor)` for admin/operator, or strictly `identity.actor` for non-admin (prevents requester spoofing). Calls `svc.verify_permission_or_raise()`: `GRANT` or `USE` allows; `RESTRICT`, `REVOKE`, or missing record returns `403 Forbidden`.
- **Exact Response Structure (`VajraIntelligenceEventResponse`, `services/vajra/models.py:324-328`, `services/vajra/service.py:570-573,660-675`):**
  ```json
  {
    "events": [
      {
        "event_id": "aud_...",
        "trace_id": "trace-0",
        "request_id": "req-0",
        "capability_id": "cap-vajra-ledger",
        "dataset_id": "vajra.transactions",
        "action": "tx_committed",
        "actor": "relay-chain",
        "content_digest": "<64-char sha256 hex>",
        "entry_hash": "<64-char sha256 hex>",
        "record_count": 1,
        "status": "committed",
        "created_at": "2026-12-05T03:31:00+00:00"
      }
    ],
    "next_cursor": "<urlsafe-base64-string or null>"
  }
  ```
- **Pagination Cursor (`services/vajra/service.py:73-88, 546-573`):**
  - Ordering: `ORDER BY created_at DESC, id DESC`.
  - Fetches `limit + 1` rows; `next_cursor` is `None` when `len(rows) <= limit`, otherwise `base64.urlsafe_b64encode(json.dumps({"ts": created_at.isoformat(), "id": row_id}))`.
  - Keyset filter: `(created_at < cursor_ts) OR (created_at == cursor_ts AND id < cursor_id)`.
  - Malformed cursor raises `ValueError` -> `400 Bad Request` (`"Invalid pagination cursor."`).

### 3.2 Permission & Opt-Out Status Endpoints
1. **`GET /vajra/intelligence/permissions/status` (`api/vajra.py:386-401`, `services/vajra/service.py:378-402`)**:
   - Auth: `Depends(get_identity)`.
   - Required query params: `subject` (`min_length=8`), `scope` (`min_length=1`); optional `requester` (defaults to `identity.actor`).
   - Fail-closed `200` response when no record exists:
     ```json
     {
       "allowed": false,
       "state": "DENY_NOT_FOUND",
       "subject": "...",
       "requester": "...",
       "scope": "...",
       "reason": "No matching permission record found (fail-closed)."
     }
     ```
   - When record exists: returns `permission_id`, `subject`, `requester`, `scope`, `state`, `trace_id`, `reason`, `evidence_ref`, `created_at`, `updated_at`, and `"allowed": true` (`GRANT`/`USE`) or `"allowed": false` (`RESTRICT`/`REVOKE`).
2. **`POST /vajra/permissions` (`api/vajra.py:272-282`)**:
   - Auth: `Depends(require_admin_operator)`.
   - Upserts `(subject, requester, scope)` with `state` (`GRANT`/`USE`/`RESTRICT`/`REVOKE`), `trace_id`, optional `reason`, and `evidence_ref`. Enforces zero raw PII and cryptographic `evidence_ref`.
3. **`GET /vajra/permissions` (`api/vajra.py:285-295`)**:
   - Auth: `Depends(require_admin_operator)`.
   - Filters by optional `subject`, `requester`, `state`, `limit` (`1..200`, default `50`). Returns `{"permissions": [...]}`.

**Test Evidence:** `test_intelligence_cursor_pagination_and_audit_chain`, `test_intelligence_permission_status_endpoint`, `test_intelligence_events_requires_subject_and_scope_for_non_admin`, `test_permissions_zero_pii_and_states_fail_closed`, `test_permissions_listing_requires_admin_operator` in `tests/test_vajra_masterdb.py`.

---

## Q4: Deployment Prerequisites and Blockers — **VERIFIED**

### 4.1 Deployment Prerequisites
1. **PostgreSQL Backend:** Set `MASTERDB_DATABASE_URL` to a live PostgreSQL instance (`postgresql://...`). `docker-compose.yml` provides `postgres:16-alpine` and `requirements.txt` includes `psycopg2-binary==2.9.12` and `SQLAlchemy==2.0.51`.
2. **Production JWT & RS256 Configuration (`ENVIRONMENT=production`):**
   - `AUTH_JWT_PUBLIC_KEY` or `AUTH_JWT_PUBLIC_KEY_PATH` (RSA >= 2048-bit public key).
   - `AUTH_JWT_SECRET` (required at startup by `AuthService.__init__` in `auth/service.py:113-117`).
   - `AUTH_ISSUER` and `AUTH_JWT_AUDIENCE` matching the external RS256 issuer (e.g., `tantra-sarathi`).
3. **Pravesh SSO Endpoint:** Set `PRAVESH_AUTH_API_URL` or `AUTH_API_URL` for `HttpPraveshSSOAdapter` (`services/vajra/adapters.py:62-68`).
4. **VAJRA Client Service Config:** Configure `MASTERDB_API_URL` / `MASTERDB_BASE_URL` and RS256 service tokens (with `operator`/`admin` role for `core/relay-chain`) in `bhiv-VAJRA_Blockchain`.

### 4.2 Blocker & Remediation Status (`VERIFIED` / `BLOCKED` / `PENDING`)

| Item | Status | Evidence / Rationale |
|---|---|---|
| **Production `/wallet/api/register` & `/wallet/api/login` token response** | **VERIFIED** | `_issue_wallet_token()` (`api/vajra.py`) now returns explicit `{"access_token": null, "token_type": "bearer", "issued": false, "reason": "local_token_issuance_disabled_in_production", "required_auth": "RS256"}` in production instead of silently omitting `"auth"`. Verified by `test_production_wallet_register_and_login_auth_contract`. |
| **Silent in-memory SQLite fallback in production** | **VERIFIED** | `resolve_vajra_database_url()` (`services/vajra/schema.py`) and `VajraRepositoryService.__init__()` (`services/vajra/service.py`) fail closed on ephemeral/missing DB in production (or derive `vajra.db` inside `MASTERDB_STORAGE_DIR` when configured). Wired into `main.py` and `api/vajra.py:_get_vajra_service()`. Verified by `test_vajra_refuses_silent_in_memory_fallback_in_production`. |
| **VAJRA DB health check in `/ready`** | **VERIFIED** | `/ready` (`main.py`) now invokes `vajra_service.ping()` and reports `checks["vajra_db"]` (`"ok"` or `"error: ..."` with HTTP `503`). Verified by `test_ready_endpoint_reports_vajra_db_health`. |
| **Blockchain HTTP client integration in this repo** | **BLOCKED** | `bhiv-VAJRA_Blockchain` (`services/wallet`, `core/relay-chain`, `bridge`, `vajra-intelligence`) is a separate repository; MasterDB is the server exposing `/wallet/api/*` and `/vajra/*`. Implementing outbound blockchain calls or inventing a `/wallet/api/sso/login` route in MasterDB without an agreed external contract is out of scope / unsafe. |
| **Live PostgreSQL `vajra` schema DDL execution** | **PENDING** | `CREATE SCHEMA IF NOT EXISTS vajra` (`services/vajra/schema.py`) is verified by inspection and SQLite `schema_translate_map`; requires a live PostgreSQL instance (`MASTERDB_DATABASE_URL`) in deployment. |
| **Live Pravesh SSO & `bhiv-VAJRA_Blockchain` Go-service wiring** | **PENDING** | `HttpPraveshSSOAdapter` (`services/vajra/adapters.py`) is verified with `httpx.MockTransport`; live `AUTH_API_URL` and Go-service HTTP client wiring in `bhiv-VAJRA_Blockchain` remain external dependencies. |
| **Optional `argon2-cffi` & User/Wallet `PATCH` routes** | **PENDING** | `hashlib.scrypt` fallback is active (`services/vajra/security.py`); `PATCH` lifecycle routes for `users`/`wallets` can be added if requested by VAJRA team. |
