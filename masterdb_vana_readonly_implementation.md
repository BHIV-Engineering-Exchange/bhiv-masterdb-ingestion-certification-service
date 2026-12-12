# MASTERDB VANA Read-Only Bearer Token Access Implementation Report

**Document Identifier:** `EVID-MASTERDB-VANA-IMPL-001`  
**Date:** 2026-11-18  
**Author:** MASTERDB Platform & Security Engineering  
**Scope Identifier:** `masterdb:capabilities:read`  
**Target Identity:** `vana-service`  
**Target Protected Endpoint:** `GET /capabilities`  

---

## 1. Lifecycle Status Matrix

| Dimension | Implemented | Tested Locally | Deployed | Verified in Production | Pending Approval |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`AuthIdentity` Scope Model & `has_scope` Helper** | **YES** | **YES** | NO | NO | YES |
| **`require_capabilities_read` Dependency** | **YES** | **YES** | NO | NO | YES |
| **`GET /capabilities` Route-Level Protection** | **YES** | **YES** | NO | NO | YES |
| **Token Revocation Ledger (JTI & Hash Registry)** | **YES** | **YES** | NO | NO | YES |
| **Administrative CLI (`scripts/issue_vana_token.py`)** | **YES** | **YES** | NO | NO | YES |
| **Admin Revocation Endpoint (`POST /admin/tokens/revoke`)** | **YES** | **YES** | NO | NO | YES |
| **OpenAPI Specification & Contract Updates** | **YES** | **YES** | NO | NO | YES |
| **Automated Verification Test Suite (15 Tests)** | **YES** | **YES** | NO | NO | YES |

---

## 2. Architecture & Design Decisions

### 2.1 Least-Privilege & Scoped Authorization
Prior to this implementation, `GET /capabilities` only verified identity presence via `Depends(get_identity)` without fine-grained scope authorization. Furthermore, VANA services lacked a dedicated read-only role or scope, meaning any integration attempt either failed due to missing identity (401) or risked over-privileged access if assigned administrative roles.

To achieve strict least-privilege:
1. **Dedicated Scope:** A fine-grained permission scope `masterdb:capabilities:read` was created.
2. **Identity Decoupling:** The VANA service identity is restricted to `vana-service` with scope `masterdb:capabilities:read` and role `vana-service`. It is explicitly NOT granted `bhiv-admin`, `admin`, `operator`, or write roles.
3. **Multi-Layer Defense:** Enforced both at the HTTP method level and the route dependency level.

### 2.2 Data Model Changes (`auth/models.py`)
1. **`AuthIdentity`**:
   - Added `scopes: List[str] = Field(default_factory=list)`
   - Added `jti: Optional[str] = None`
   - Added `has_scope(self, required_scope: str) -> bool`:
     - Returns `True` if caller holds an administrative role (`bhiv-admin`, `admin`, `ADMIN`).
     - Returns `True` if `*` is in explicit scopes.
     - Returns `True` if `required_scope` is explicitly present in `self.scopes`.
     - Returns `True` if any assigned role maps to the scope via `ROLE_PERMISSIONS`.
2. **`ROLE_PERMISSIONS` Mapping**:
   - `ADMIN_ROLES` (`bhiv-admin`, `admin`, `ADMIN`): Wildcard `["*"]`
   - `operator`, `bcaes-editor`, `ingest:operator`, `ecosystem-reader`: Possess `masterdb:capabilities:read` (backward compatibility preserved)
   - `FOREST_OFFICER`: Possesses `masterdb:capabilities:read` and `masterdb:forest:read`
   - `FIELD_AGENT`: Operational field role; does **not** have `masterdb:capabilities:read`
   - `viewer`, `dashboard-viewer`: Empty default scopes `[]`
3. **`TokenRequest` & `TokenResponse`**:
   - Added optional `scopes` field to `TokenRequest` and `TokenResponse`.

### 2.3 Dependency Injection (`auth/dependencies.py`)
Implemented `require_scope(required_scope: str)`:
- Extracts correlation and trace headers (`X-Correlation-Id`, `X-Request-Id`, `X-Trace-Id`).
- Evaluates `identity.has_scope(required_scope)`.
- If missing, emits a structured audit record (`DENY:INSUFFICIENT_SCOPE`) and raises:
  ```python
  HTTPException(status_code=403, detail=f"DENY:INSUFFICIENT_SCOPE: Missing required scope '{required_scope}'")
  ```
- Defined singleton dependency:
  ```python
  require_capabilities_read = require_scope("masterdb:capabilities:read")
  ```

### 2.4 Route Wiring (`main.py`)
The following read-only routes now require `require_capabilities_read`:
- `GET /capabilities`
- `GET /tantra/capabilities`
- `GET /capabilities/{capability_id}`
- `GET /tantra/capabilities/{capability_id}`
- `GET /capabilities/{capability_id}/contract`
- `GET /tantra/capabilities/{capability_id}/contract`
- `GET /capabilities/{capability_id}/versions`

All mutating and administrative routes remain restricted:
- `POST /capabilities/register` and `POST /capabilities`: Require `ADMIN_ROLE` (`bhiv-admin`).
- `PUT /capabilities` and `DELETE /capabilities`: Unmapped methods return `405 Method Not Allowed`.
- `GET /admin/configuration` and `POST /admin/restore`: Require `ADMIN_ROLE`.
- `POST /validate` and `POST /certify`: Require `require_admin_operator`.

### 2.5 Token Revocation Architecture (`auth/service.py`)
1. **Thread-Safe Revocation Table:**
   - In-memory thread-safe `_revoked_tokens` set protected by `threading.Lock()`.
   - Supports revocation by JWT ID (`jti`), full JWT string, or SHA-256 token digest.
   - Automatically synchronizes with persistent storage (`revoked_tokens.json`) if `AUTH_REVOCATION_STORE_PATH` or `MASTERDB_STORAGE_DIR` is configured.
2. **Validation Enforcement:**
   - `decode_token` checks incoming tokens against the revocation table in both RS256 and HS256 code paths.
   - If revoked, emits audit event `DENY:REVOKED_TOKEN` and raises `AuthTokenError("Token has been revoked.")`.
   - Results in `HTTP 401 Unauthorized`.
3. **Administrative Endpoint:**
   - Added `POST /admin/tokens/revoke` restricted strictly to `ADMIN_ROLE`.

---

## 3. Administrative Token Provisioning (`scripts/issue_vana_token.py`)

A production-grade CLI tool was created at `scripts/issue_vana_token.py`.
- **Key Features:**
  - Never commits keys or credentials to Git.
  - Generates cryptographically secure `jti` (UUID4).
  - Explicit expiration timestamp (`exp`).
  - Sets subject `sub=vana-service`, roles `["vana-service"]`, and scopes `["masterdb:capabilities:read"]`.
  - Production mode enforces asymmetric `RS256` signing via private key file (`--private-key-path` or `AUTH_JWT_PRIVATE_KEY_PATH`).
  - Staging/dev mode supports `HS256` symmetric signing via `AUTH_JWT_SECRET`.
  - Secure output: writes to protected destination or prints directly to stdout; never writes token text into application logs.

---

## 4. Security Verification Summary

| Threat / Scenario | Defense Mechanism | Verified Result |
|---|---|:---:|
| **Tokenless discovery probe** | `get_identity` missing Bearer check | HTTP 401 (`DENY:MISSING_IDENTITY`) |
| **Forged or tampered token** | Cryptographic signature validation | HTTP 401 (`DENY:INVALID_CREDENTIALS`) |
| **Expired token** | `exp` claim verification | HTTP 401 (`Token has expired.`) |
| **Valid token lacking scope** | `require_capabilities_read` enforcement | HTTP 403 (`DENY:INSUFFICIENT_SCOPE`) |
| **VANA token catalog write (POST)** | Route-level `ADMIN_ROLE` check | HTTP 403 (`Only bhiv-admin may register capabilities.`) |
| **VANA token mutation (PUT/DELETE)** | HTTP method routing & permission gate | HTTP 405 Method Not Allowed / 403 |
| **VANA token accessing admin endpoint** | `ADMIN_ROLE` requirement on `/admin/*` | HTTP 403 (`DENY:INSUFFICIENT_ROLE`) |
| **Revoked token reuse** | Revocation ledger check in `decode_token` | HTTP 401 (`Token has been revoked.`) |
| **Privilege escalation via request body** | Server-side role resolution | Attempted role injection ignored |
