# MASTERDB VANA Read-Only Authentication & RBAC Security Audit

**Document Identifier:** `EVID-MASTERDB-VANA-AUTH-AUDIT-001`  
**Date:** 2026-11-18  
**Component:** MASTERDB Capability Registry & Authentication Subsystem  
**Target Endpoint:** `GET /capabilities` (`http://163.128.209.18:30308/capabilities`)  
**Status Matrix:**
- **Inspected & Documented:** Yes
- **Implemented:** Pending baseline approval
- **Tested Locally:** Pending implementation
- **Deployed:** Not deployed
- **Verified in Production:** Pending deployment & approval

---

## 1. Executive Summary

An external security probe against `GET http://163.128.209.18:30308/capabilities` returned:
```http
HTTP/1.1 401 Unauthorized
{"detail": "DENY:MISSING_IDENTITY"}
```
(or `401 Bearer Token Required`). This confirms that the MASTERDB capability catalog endpoint is protected by authentication.

The objective of this engagement is to implement secure, least-privilege, read-only Bearer token authentication for VANA's MASTERDB Catalog Access without granting administrative, write, or unrelated resource permissions.

This audit establishes the pre-modification baseline of MASTERDB's repository structure, authentication architecture, token verification pipelines, RBAC models, endpoint wiring, credential hygiene, and test harness.

---

## 2. Complete Repository Inspection

### 2.1 Directory Structure
The repository `masterdb-ingestion-certification-service` is organized into modular services, security middleware, and tests:
- **`auth/`**: Core identity models, JWT verification, role resolution, and FastAPI security dependencies.
  - `constants.py`: Defines authoritative administrative role `ADMIN_ROLE = "bhiv-admin"`.
  - `models.py`: Defines `AuthIdentity`, `TokenRequest`, `TokenResponse`, and role sets (`ADMIN_ROLES`, `OPERATOR_ROLES`, `VIEWER_ROLES`).
  - `service.py`: `AuthService` handling JWT generation and validation (RS256 and HS256), cryptographic key checks, audience/issuer validation, and structured audit logging.
  - `dependencies.py`: FastAPI dependency injection (`get_identity`, `require_admin_operator`).
- **`security/`**: Enterprise edge security middleware.
  - `middleware.py`: `SecurityMiddleware` for `/production/` routes with RS256 verification and `ReplayMitigationTable`.
  - `public_key.py`: RSA PEM parser enforcing RSA key format and >=2048 bit length.
  - `path_resolution.py`: Path traversal sanitization utilities.
- **`services/`**: Core domain logic services.
  - `capability_registry_service.py`: Capability catalog storage, versioning, contract generation, and access grant lifecycle.
  - `tantra_interface_service.py`: Ecosystem gateway routing capability queries and governance requests.
  - `vana_client.py`: Client for VANA upstream governance queries and data synchronization.
- **`api/`**: Subsystem routers (e.g. `pravah.py`, `production.py`).
- **`tests/`**: Pytest test suite (>960 tests) verifying identity fixtures, RBAC, HMAC/RS256, and integrations.
  - `tests/identity_fixtures.py`: Pre-configured RSA 2048-bit test keys and test token generation fixtures.
  - `tests/test_authentication_security.py`: 32 regression tests for authentication hardening (F-AUTH-01 through F-AUTH-04).
  - `tests/test_auth_service.py`: Unit tests for `AuthService`.
  - `tests/test_capability_discovery.py`: Discovery route tests for `/capabilities`.
  - `tests/test_vana_integration.py`: VANA 6-tuple governance integration tests.

---

## 3. Existing Authentication & Verification Logic

### 3.1 Token Mechanism Verification
- **Token Type:** JSON Web Tokens (JWT) adhering to RFC 7519.
- **Algorithms Supported:**
  - `RS256` (Asymmetric RSA PKCS#1 v1.5 with SHA-256): Mandatory in `production` and `prod` environments. Authoritative public keys must be >= 2048 bits.
  - `HS256` (Symmetric HMAC-SHA256): Permitted strictly in non-production/development mode; explicitly rejected at startup and runtime in production.
- **Claims Verified:**
  - `sub` (Subject / Actor): Required, non-empty string.
  - `iss` (Issuer): Strictly validated against allowed issuers: `{"tantra-sarathi", "masterdb", "masterdb-production"}` (plus `masterdb-test-fixture` and `masterdb-local` in test/dev).
  - `aud` (Audience): Strictly validated against `{"masterdb", "tantra-bridge", "masterdb-production"}` (plus environment overrides).
  - `exp` (Expiration): Enforced by `jwt.decode` (`ExpiredSignatureError` raised on expiration).
  - `iat` (Issued At): Clock skew limited to <= 300 seconds into the future.
  - `nbf` (Not Before): Enforced when present.
  - `roles`: Required list of non-empty strings.

### 3.2 Existing Authentication Middleware & Dependencies
In `auth/dependencies.py`:
- `get_identity`:
  - Parses `Authorization: Bearer <token>` header via `HTTPBearer(auto_error=False)`.
  - Returns `401 Unauthorized` with `DENY:MISSING_IDENTITY` when header is missing.
  - Calls `auth_service.decode_token(credentials)`.
  - Catches `AuthTokenError` and returns `401 Unauthorized` with `DENY:INVALID_CREDENTIALS: <reason>`.
  - Logs structured audit trail via `log_security_decision`.
- `require_admin_operator`:
  - Enforces `identity.roles` contains at least one of `ADMIN_ROLES | OPERATOR_ROLES` or `identity.actor` in `AUTH_ADMIN_ACTORS`. Returns `403 Forbidden` (`DENY:INSUFFICIENT_ROLE`).

---

## 4. Current `/capabilities` Route Analysis

In `main.py` (lines 2552–2562):
```python
@app.get("/capabilities", response_model=List[Capability])
@app.get("/tantra/capabilities", response_model=List[Capability])
def list_capabilities(
    domain: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    identity: AuthIdentity = Depends(get_identity),
) -> List[Capability]:
    """Step 2: Discover governed MASTERDB capabilities through TANTRA integration path."""
    return tantra_interface_service.discover_capabilities(domain=domain, status=status, search=search)
```

### Route Audit Findings:
1. **Authentication Requirement:** The route requires a valid Bearer token (`Depends(get_identity)`). Unauthenticated requests return `401 Unauthorized`.
2. **Missing Fine-Grained Authorization:** The route does NOT check for a dedicated scope or role. Any valid authenticated token (even one with minimal viewer roles) is currently allowed.
3. **Absence of `masterdb:capabilities:read` Scope Enforcement:** There is no check verifying that the token was explicitly scoped for capability catalog consumption.
4. **Write Operations Protection:** `POST /capabilities` is strictly protected by `ADMIN_ROLE` (`bhiv-admin`) in line 2541. `PUT` and `DELETE` are not implemented and return `405 Method Not Allowed`.

---

## 5. RBAC Roles, Domain Roles & Permissions

### Existing Role Sets (`auth/models.py`):
- `ADMIN_ROLES = {"bhiv-admin", "admin"}`
- `OPERATOR_ROLES = {"operator", "bcaes-editor", "ingest:operator", "engineer"}`
- `VIEWER_ROLES = {"viewer", "dashboard-viewer", "ecosystem-reader"}`

### Domain Roles:
- **`ADMIN` / `bhiv-admin`**: Super-administrator; has bypass/wildcard permission across all endpoints.
- **`FOREST_OFFICER`**: Forest governance officer; authorized to inspect forest capabilities and catalogs.
- **`FIELD_AGENT`**: Operational field agent; restricted from broad capability catalog discovery and admin operations.

---

## 6. Secret Management & Environment Handling

- **Secret Handling:**
  - `AUTH_JWT_SECRET` / `JWT_SECRET`: Symmetric secret (non-production only). Refuses fallback in production.
  - `AUTH_JWT_PUBLIC_KEY` / `AUTH_JWT_PUBLIC_KEY_PATH`: Authoritative RS256 public key.
  - `ADMIN_PASSWORD` / `AUTH_PASSWORD`: Server-side passwords required for local token issuance.
  - Secrets are loaded exclusively from environment variables and never logged or serialized into error responses.
- **Production Guard:** Local token issuance (`POST /auth/token`) is prohibited in production mode (`self.is_production` check).

---

## 7. Gaps Identified & Implementation Plan

| Gap ID | Identified Gap | Required Remediation |
|---|---|---|
| **GAP-01** | `AuthIdentity` model has no `scopes` attribute | Extend `AuthIdentity` with `scopes: List[str]` and `has_scope(required_scope)` helper method. |
| **GAP-02** | No `masterdb:capabilities:read` scope enforcement on `GET /capabilities` | Create `require_scope("masterdb:capabilities:read")` FastAPI dependency and wire it to `GET /capabilities` and related catalog read endpoints. |
| **GAP-03** | Lack of JWT revocation mechanism in `AuthService` | Implement thread-safe token revocation registry (tracking `jti` and token SHA-256 digests) with persistent backing in `AuthService`. |
| **GAP-04** | Role-to-scope fallback mapping undefined | Define explicit mapping for existing roles (`ADMIN`, `FOREST_OFFICER`, `ecosystem-reader`, `FIELD_AGENT`, `viewer`) so existing tokens remain backward compatible. |
| **GAP-05** | No administrative tool for issuing scoped VANA tokens | Create `scripts/issue_vana_token.py` administrative script for authorized administrators to issue least-privilege tokens. |
| **GAP-06** | API documentation does not document required scope or 401/403 behavior | Update `openapi.json` and API documentation with exact scope requirements and response specs. |
