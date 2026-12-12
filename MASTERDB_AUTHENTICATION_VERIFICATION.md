# MASTERDB Authentication & Authorization Verification Report

**Auditor:** DevOps & Backend Security Engineering  
**Repository:** `masterdb-ingestion-certification-service` (`main` @ `284ef75e81ab13573238da79b6fbe1cd974ad8bf` + Dev provisioning & syntax cleanup)  
**Date:** 2026-12-11  

---

## 1. Git Diff Security Audit (Zero Weakening Verified)

All modified files in the working tree were reviewed via `git diff`:

| File | Summary of Changes vs. `HEAD` (`284ef75`) | Security Impact |
|---|---|---|
| `auth/dependencies.py` | Added `require_scope(required_scope)` and `require_capabilities_read = require_scope("masterdb:capabilities:read")` with structured `DENY:INSUFFICIENT_SCOPE` audit logging. | **Strengthened** (fine-grained scope enforcement). |
| `auth/models.py` | Added `ROLE_PERMISSIONS`, `scopes` on `TokenRequest`/`TokenResponse`/`AuthIdentity`, `jti` on `AuthIdentity`, `AuthIdentity.has_scope()`, and domain roles (`ADMIN`, `FOREST_OFFICER`, `FIELD_AGENT`). | **Strengthened** (least-privilege scope model; `viewer`/`dashboard-viewer` map to `[]`). |
| `auth/service.py` | Added thread-safe JTI/SHA-256 token revocation (`revoke_token`, `is_token_revoked`, persistence to `AUTH_REVOCATION_STORE_PATH`), `scopes` parsing, `issue_rs256_token()`, and syntax fix removing duplicate lines at `372`, `385`, `535`, `538–539`. | **Strengthened** (revocation enforced on both RS256 and HS256 paths; RS256/prod gates untouched). |
| `main.py` | Added `POST /admin/tokens/revoke` (`ADMIN_ROLE` gated), upgraded `/capabilities*` read routes from `get_identity` to `require_capabilities_read`, and removed duplicate `identity` params/docstrings at lines `2576–2625`. | **Strengthened** (catalog reads now require `masterdb:capabilities:read`). |
| `services/capability_registry_service.py` | Added `from pathlib import Path` (`line 12`) to fix runtime `NameError` in CMO canonical retrieval. | **No auth impact**. |
| `tests/identity_fixtures.py` & `tests/test_identity_fixtures.py` | Added `scopes`/`jti` parameters to `issue_fixed_test_token()` and `issue_vana_test_token()` (strictly `masterdb-test-fixture`, blocked in production). | **Test-only** (production rejection preserved). |
| `.gitignore` | Added `!.env.dev.example` and `!.env.example` exceptions; `.env*` still ignores `.env` and `.env.dev`. | **Secret hygiene preserved**. |
| `.env.dev.example` & `docker-compose.dev.yml` | New isolated Dev-only template (no secrets) and localhost-only Dev Compose config (`127.0.0.1:8001:8000`, `MDU_BASE_URL=` empty). | **Isolated Dev only; production untouched**. |

### Pre-Existing Code Hygiene Observations (Non-Blocking, No Weakening)
1. `auth/models.py:4,9-11` has initial definitions of `ADMIN_ROLES`/`OPERATOR_ROLES`/`VIEWER_ROLES` shadowed immediately on `lines 12-14` (syntactically valid; no weakening).
2. `auth/service.py:537` evaluates `[r for r in (roles or []) ...]` when `parsed_scopes` is non-empty. If `roles` were a non-list string (e.g., `"admin"`), iterating it yields single characters `['a','d','m','i','n']`, which cannot match any privileged role. Tightening to `roles if isinstance(roles, list) else []` can be done in a future cleanup.

---

## 2. Verification of RS256, Issuer, Audience, Expiry & Entitlement Controls

| Control | Implementation Location | Verified Behavior |
|---|---|---|
| **RS256 Mandatory in Production** | `auth/service.py:26,122-138,556-557` | `JWT_ALGORITHM` defaults to `RS256`; production rejects `HS256` at startup and runtime (`"HS256 symmetric tokens are rejected in production mode."`). |
| **RSA Key Strength & Format** | `auth/service.py:69-81`, `security/public_key.py:14-38` | `AUTH_JWT_PUBLIC_KEY` / `AUTH_JWT_PUBLIC_KEY_PATH` must be valid PEM or base64 DER `SubjectPublicKeyInfo` RSA key **>= 2048 bits**. |
| **`/production/*` Edge Middleware** | `security/middleware.py:57-167` | Enforces `RS256` + `require: ["exp", "sub", "jti"]` + `ReplayMitigationTable` anti-replay on all `/production/*` routes. |
| **Issuer (`iss`) Validation** | `auth/service.py:494-510` | Requires `iss` in `{"tantra-sarathi", "masterdb", "masterdb-production"}` (+ `AUTH_ISSUER`; `masterdb-local` and `masterdb-test-fixture` allowed in non-prod only, explicitly banned in prod). |
| **Audience (`aud`) Validation** | `auth/service.py:513-521` | Requires non-empty `aud` overlapping `{"masterdb", "tantra-bridge", "masterdb-production"}` (+ `AUTH_JWT_AUDIENCE`). |
| **Expiry (`exp`), `nbf`, `iat` Skew** | `auth/service.py:457-464,482-486` | Rejects expired tokens (`ExpiredSignatureError`), immature `nbf` tokens (`ImmatureSignatureError`), and `iat > time.time() + 300`. |
| **Revocation (`jti` / Token Hash)** | `auth/service.py:170-237,469-479,566-576` | Checks `jti` and SHA-256 token hash against thread-safe `_revoked_tokens` (persisted via `AUTH_REVOCATION_STORE_PATH` / `MASTERDB_STORAGE_DIR`). |
| **TANTRA Verification Gate** | `auth/service.py:544`, `main.py:2640,2667` | `is_tantra_verified` is `True` only for RS256 tokens with trusted issuers; HS256 always has `is_tantra_verified=False`. Production capability grants/retrieval require `is_tantra_verified=True`. |
| **D4 Application Entitlement** | `services/capability_registry_service.py:101-139,868-881` | Deny-by-default. Actor `cmo-agent` cannot request `application_id: "CMO_AGENT"` unless `AUTH_ENTITLED_APPS_CMO_AGENT` explicitly includes `CMO_AGENT`. Admin roles do not bypass D4 checks. |
| **Server-Side Role Resolution** | `auth/service.py:257-370` | Caller-supplied `roles` on `POST /auth/token` are ignored; `bhiv-admin`/`admin` require `ADMIN_PASSWORD` and actor in `AUTH_ADMIN_ACTORS`. `POST /auth/token` is disabled (`403`) in production. |

---

## 3. CMO Actor Permission Matrix for the Five Read Operations

For CMO integration (`sub: "cmo-agent"`), `ROLE_PERMISSIONS` (`auth/models.py:17-29`) maps `"ecosystem-reader"` -> `["masterdb:capabilities:read"]`, whereas `"cmo-agent"` alone has no default entry in `ROLE_PERMISSIONS` and `"viewer"` maps to `[]`.  
**Therefore, the CMO token MUST include `roles: ["cmo-agent", "ecosystem-reader"]` and/or `scopes: ["masterdb:capabilities:read"]`** (in Dev `.env.dev.example`, `AUTH_ROLES_CMO_AGENT=ecosystem-reader,cmo-agent` enforces this for local tokens).

| # | Read Operation | Target GET Endpoint(s) | Route Auth Dependency (`main.py`) | Authorized with CMO Token (`cmo-agent` + `ecosystem-reader` / `masterdb:capabilities:read`)? | Unauthenticated / Unscoped Result |
|---|---|---|---|---|---|
| **1** | **Discovery** | `GET /capabilities`<br>`GET /capabilities/{id}`<br>`GET /discovery/packages`<br>`GET /datasets` | `require_capabilities_read`<br>`require_capabilities_read`<br>`get_identity`<br>`get_identity` | **Yes (`200 OK`)** — `cap-cmo-marketing-intelligence` is seeded at startup.<br>(`/discovery/packages` & `/datasets` return empty list unless packages registered.) | `401` if no token;<br>`403 DENY:INSUFFICIENT_SCOPE` on `/capabilities*` if missing scope/role. |
| **2** | **Schema** | `GET /capabilities/{id}/contract`<br>`GET /datasets/{id}/schema`<br>`GET /mdu/schema/{id}` | `require_capabilities_read`<br>None (`main.py:1652`)<br>None (`main.py:1381`) | **Yes (`200 OK`)** — `/capabilities/cap-cmo-marketing-intelligence/contract` returns contract + schema ref. `/datasets/ds-cmo-marketing-001/schema` returns placeholder/registry fallback when MDU unset. | `401`/`403` on `/capabilities/*/contract`; `/datasets/*/schema` open in `main.py`. |
| **3** | **Provenance** | `GET /datasets/{id}/provenance`<br>`GET /packages/{package_id}/lineage`<br>`GET /provenance/{package_id}` | None (`main.py:1667`)<br>None (`main.py:1342`)<br>None (`main.py:1783`) | **Permitted by auth (`200` if seeded, `404` if unseeded)** — `ds-cmo-marketing-001` is not auto-seeded in `PackageRegistryService` at startup. | Returns `404` when `package_id`/`dataset_id` is not registered in `PackageRegistryService`. |
| **4** | **Relationships** | `GET /bcaes/relationships/{object_id}`<br>`GET /bcaes/dependencies/{object_id}`<br>`GET /shared/{service}/{id}/resolve` | None (`main.py:1901`)<br>None (`main.py:1909`)<br>None (`main.py:1617`) | **Permitted by auth (`200` if seeded, `404` if unseeded)** — CMO objects are not auto-seeded in `bcaes_registry` at startup. | Returns `404` for unknown `object_id`. |
| **5** | **Validation** | `GET /status/{dataset_id}`<br>`GET /report/{dataset_id}`<br>`GET /tantra/certification/{dataset_id}`<br>`GET /bcaes/validate/architecture` | None (`main.py:949`)<br>None (`main.py:957`)<br>None (`main.py:1437`)<br>None (`main.py:1952`) | **Permitted by auth (`200` on `/bcaes/validate/*`; `404` on `/status/*` & `/report/*` unless validation report seeded)**. | Returns `404` when no report exists for `dataset_id`. |

> [!NOTE]
> `POST /validate`, `POST /access/request`, and `POST /capabilities/cap-cmo-marketing-intelligence/retrieve` are write/POST endpoints and are excluded from GET-only validation. Notice also that `GET /datasets/*/schema`, `GET /datasets/*/provenance`, `GET /status/*`, `GET /report/*`, and `GET /bcaes/*` currently do not attach `Depends(get_identity)` in `main.py`; therefore, Dev deployment must remain localhost-bound or network-restricted.

---

## 4. Automated Test & Dev Configuration Verification Evidence

### 4.1 Compilation, Compose & `.env.dev` Verification
```text
python -m py_compile auth/service.py auth/models.py auth/dependencies.py security/middleware.py security/public_key.py main.py
-> Exit code 0

docker compose -f docker-compose.dev.yml config --quiet
-> Exit code 0

git check-ignore -v .env.dev
-> .gitignore:27:.env*	.env.dev
```

Loaded `.env.dev` against `AuthService` and `CapabilityRegistryService`:
- `is_production: False`
- `public_key_configured: False` (fail-closed pending TANTRA Sarathi public key)
- `resolve_roles('cmo-agent')`: `['cmo-agent', 'ecosystem-reader']`
- `_is_actor_entitled_to_application('cmo-agent', ..., 'CMO_AGENT')`: `True`
- `_is_actor_entitled_to_application('cmo-agent', ..., 'OTHER_APP')`: `False`

### 4.2 Authentication, RS256, Issuer/Audience & CMO Entitlement Suites
```text
python -m pytest -q tests/test_auth_service.py tests/test_authentication_security.py tests/test_vana_readonly_auth.py tests/test_trusted_jwt_identity_boundary.py tests/test_fixed_test_identity_boundary.py tests/test_capability_authorization.py tests/test_cross_service_contract.py tests/test_cmo_data_validation.py
-> 128 passed in 338.69s
```

### 4.3 Live TANTRA Sarathi Public Key Probe
Read-only `GET` probes against `https://sarathi-9n5g.onrender.com` and `https://tantra-core.onrender.com`:
- `GET https://sarathi-9n5g.onrender.com/health` -> `200 OK` (`{"bridge_active":true,"service_status":"READY","service_version":"8.0.0","status":"healthy"}`)
- `GET https://tantra-core.onrender.com/health` -> `200 OK` (`{"service":"core","status":"healthy"}`)
- `/.well-known/jwks.json`, `/jwks.json`, `/.well-known/openid-configuration`, `/auth/public-key`, `/public-key`, `/api/jwks`, `/api/public-key`, `/keys/public.pem`, `/docs`, `/openapi.json` -> `HTTP 404` (no public key exposed externally).
