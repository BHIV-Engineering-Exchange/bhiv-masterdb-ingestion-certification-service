# MASTERDB Dev Credential & Bearer Token Investigation Report

**Audit Role:** Senior Backend Engineer & DevOps Security Auditor  
**Repository Inspected:** `c:\Users\desktop\Desktop\masterdb-ingestion-certification-service`  
**Local Git Remote (`origin`):** `https://github.com/Kavychangela/masterdb-ingestion-certification-service.git` (Prompt reference: `https://github.com/BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`)  
**Current Branch / HEAD:** `main` @ `284ef75e81ab13573238da79b6fbe1cd974ad8bf` (with uncommitted local modifications)  
**Prompt-Supplied Production Endpoint:** `https://kosha.blackholeinfiverse.com`  
**Audit Date:** 2026-12-11  

> [!IMPORTANT]
> **Security & Verification Boundary:** This investigation inspected repository files, `.env.example`, `.github/workflows/cicd.yml`, `docker-compose.yml`, `Dockerfile`, authentication/authorization modules, API route definitions, and variable names in `.env` and the process environment. No passwords, tokens, or private keys were printed, generated, or committed, and no live authentication or mutating HTTP requests were executed against production or external endpoints.

---

## Executive Summary Table (Phase 5)

| Investigation | Result | Notes |
|---|---|---|
| Dev URL | Not found | No deployed Dev/Staging base URL exists in repo configs or CI/CD. Only local dev (`http://127.0.0.1:8000` / `:30308`), a shared VM labeled Staging & Production (`http://163.128.209.18:30308`), and Render production (`https://bhiv-masterdb-ingestion-certification.onrender.com`) are documented. |
| Production URL | Verified | Production URLs are documented and probed in repo deployment artifacts (`https://bhiv-masterdb-ingestion-certification.onrender.com`, VM `http://163.128.209.18:30308`); prompt-supplied `https://kosha.blackholeinfiverse.com` has 0 occurrences in this repo (only MDU `https://parakosha.blackholeinfiverse.com` appears). |
| Bearer token configured | No | `MASTERDB_BEARER_TOKEN` does not exist in `.env`, `.env.example`, process env, or CI/CD workflows. |
| Token provisioning process | Found | Non-production HS256/RS256 provisioning exists via `POST /auth/token` (when server auth env vars are set) and `scripts/issue_vana_token.py`; production RS256 tokens require TANTRA Sarathi (`sarathi-9n5g.onrender.com`) or authoritative RSA private key signing. |
| Actor authentication | Verified | Implemented in `auth/service.py` (`AuthService.authenticate()`) and `main.py` (`POST /auth/token`) with fail-closed `AUTH_ALLOWED_ACTORS` allowlist and server-side password/role validation in non-production; prohibited in production (`403`). |
| RS256 configuration | Verified | Enforced in `auth/service.py` and `security/middleware.py`: `JWT_ALGORITHM` defaults to `RS256`, production rejects `HS256`, requires >=2048-bit RSA `AUTH_JWT_PUBLIC_KEY` / `_PATH`, and validates `iss`, `aud`, `exp`, `nbf`, `iat`, `sub`, `roles`/`scopes`. |
| Read permissions | Verified | Enforced in `main.py`, `auth/dependencies.py`, `auth/models.py`, and `services/capability_registry_service.py` (`get_identity`, `require_capabilities_read`, `ROLE_PERMISSIONS`, and D4 entitlement `AUTH_ENTITLED_APPS_<ACTOR>`). *(Note: local working tree has uncommitted duplicate-line syntax errors; no live auth test run.)* |
| Secret manager location | Identified | GitHub Actions Secrets (`.github/workflows/cicd.yml` -> `MASTERDB_ENV_FILE`, `POSTGRES_PASSWORD`, `VM_*`, `DOCKER_*`) for VM deployments; Render Dashboard Environment Variables for Render PaaS; TANTRA Sarathi IdP for production RS256 private keys. |

---

## Phase 1: Repository Investigation

### 1.1 Environment Variable Search Results

A repository-wide search for the 12 target variables and related configuration yielded the following exact findings:

| Requested Variable | Status in Codebase | Actual Variable(s) Read by MASTERDB & Code Locations |
|---|---|---|
| `MASTERDB_URL` | **Not found** (0 occurrences) | Client-side consumer URL is passed programmatically or via `PRAVAH_MASTERDB_API` (`services/dataset_retrieval_service.py:355`). |
| `MASTERDB_BASE_URL` | **Not found** (0 occurrences) | Not referenced anywhere in the repository. |
| `MASTERDB_BEARER_TOKEN` | **Not found** (0 occurrences) | Not referenced anywhere in the repository or `.env`. |
| `MASTERDB_ACTOR` | **Not found** (0 occurrences) | Actor allowlists use `AUTH_ALLOWED_ACTORS`, `AUTH_OPERATOR_ACTORS`, `AUTH_ADMIN_ACTORS` (`auth/service.py:278,306,331`; `auth/dependencies.py:79`). |
| `MASTERDB_PASSWORD` | **Not found** (0 occurrences) | Server reads `AUTH_PASSWORD`, `MASTERDB_AUTH_PASSWORD`, and `ADMIN_PASSWORD` (`auth/service.py:313-314`; `services/startup_config.py:156-158`; `services/masterdb_test_consumer.py:54-56`). |
| `JWT_SECRET` | **Supported fallback** | `AUTH_JWT_SECRET` (primary) or `JWT_SECRET` (fallback) in `auth/service.py:105,298`, `services/startup_config.py:129`, `scripts/issue_vana_token.py:82`. |
| `JWT_PRIVATE_KEY` | **Not found** (exact name) | CLI script `scripts/issue_vana_token.py:66,71` reads `AUTH_JWT_PRIVATE_KEY` or `AUTH_JWT_PRIVATE_KEY_PATH`. |
| `JWT_PUBLIC_KEY` | **Not found** (exact name) | Code reads `AUTH_JWT_PUBLIC_KEY` or `AUTH_JWT_PUBLIC_KEY_PATH` (`auth/service.py:93,97,448`; `security/middleware.py:62,64,84,86`). |
| `JWT_ALGORITHM` | **Found** | `auth/service.py:26,122` (`os.getenv("JWT_ALGORITHM", "RS256").upper()`); production startup fails if explicitly set to `HS256`. |
| `JWT_ISSUER` | **Not found** (exact name) | Code reads `AUTH_ISSUER` (`auth/service.py:504`) to extend allowed issuers (`tantra-sarathi`, `masterdb`, `masterdb-production`). |
| `JWT_AUDIENCE` | **Not found** (exact name) | Code reads `AUTH_JWT_AUDIENCE` (`auth/service.py:518`) to extend allowed audiences (`masterdb`, `tantra-bridge`, `masterdb-production`). |
| `JWKS_URL` | **Not implemented** | No live JWKS fetch exists in `auth/service.py`. (`SARATHI_JWKS_URL` appears only in historical doc `VAJRA_MASTERDB_IMPLEMENTATION_EVIDENCE.md:175,187`.) |

### 1.2 Authentication, JWT Verification, and Role/Entitlement Architecture

1. **Token Issuance (`POST /auth/token` in `main.py:2139-2157`, `auth/service.py:287-370`):**
   - Immediately rejects requests in production (`ENVIRONMENT=production` or `prod`) with HTTP `403` (`"Local token issuance is prohibited in production mode."`).
   - Fails closed with HTTP `401` if `AUTH_JWT_SECRET`/`JWT_SECRET` is unset, `AUTH_ALLOWED_ACTORS` is unset, `actor` is not in `AUTH_ALLOWED_ACTORS`, or `AUTH_PASSWORD`/`MASTERDB_AUTH_PASSWORD`/`ADMIN_PASSWORD` is unset or mismatched.
   - Ignores caller-supplied `roles` in the request body; server assigns roles via `AuthService.resolve_roles()` (`auth/service.py:257-285`):
     - `is_admin=True` (requires `ADMIN_PASSWORD` and actor in `AUTH_ADMIN_ACTORS`, default `admin,bhiv-admin,ops,kavy`): `["bhiv-admin", "operator", "admin", "ingest:operator", "bcaes-editor"]`.
     - Per-actor env override `AUTH_ROLES_<ACTOR>` (with `bhiv-admin`/`admin` stripped unless `is_admin=True`).
     - `AUTH_OPERATOR_ACTORS`: `["operator", "bcaes-editor", "ingest:operator"]`.
     - Default fallback: `["viewer", "dashboard-viewer"]`.
2. **JWT Decoding & RS256 Enforcement (`auth/service.py:437-599`, `security/public_key.py:14-38`):**
   - **Production startup gates (`auth/service.py:114-138`):** Requires `AUTH_JWT_SECRET` (or `JWT_SECRET`), forbids `JWT_ALGORITHM=HS256`, and requires a valid >=2048-bit RSA public key in `AUTH_JWT_PUBLIC_KEY` or `AUTH_JWT_PUBLIC_KEY_PATH`.
   - **Runtime `RS256` validation (`auth/service.py:447-553`):** Verifies signature against `AUTH_JWT_PUBLIC_KEY` (`load_rsa_public_key()`), checks revocation ledger (`is_token_revoked()`), rejects `iat` > 300s in the future, requires non-empty `sub`, validates `iss` against `{"tantra-sarathi", "masterdb", "masterdb-production"}` (+ `AUTH_ISSUER`; bans `masterdb-test-fixture` in production), validates `aud` against `{"masterdb", "tantra-bridge", "masterdb-production"}` (+ `AUTH_JWT_AUDIENCE`), and requires non-empty `roles` (or `scopes` in working-tree changes).
   - **Runtime `HS256` validation (`auth/service.py:555-598`):** Strictly rejected in production (`"HS256 symmetric tokens are rejected in production mode."`). Permitted only in non-production environments when signed with `AUTH_JWT_SECRET`.
   - **`/production/*` middleware (`security/middleware.py:57-167`, `api/production.py`):** Enforces RS256 + `jti` replay mitigation (`ReplayMitigationTable`) on all `/production/*` routes.
3. **Actor, Scope, and D4 Application Entitlements (`auth/models.py`, `auth/dependencies.py`, `services/capability_registry_service.py`):**
   - `ROLE_PERMISSIONS` (`auth/models.py:17-29`) maps `bhiv-admin`/`admin`/`ADMIN` to `["*"]`, and `operator`, `bcaes-editor`, `ingest:operator`, `ecosystem-reader`, `FOREST_OFFICER` to include `"masterdb:capabilities:read"`; `viewer` and `dashboard-viewer` have `[]`.
   - `cap-cmo-marketing-intelligence` (`services/capability_registry_service.py:594-631`) requires `purpose="marketing_intelligence"` and `required_roles=["ecosystem-reader", "viewer", "operator", "admin", "APPROVED_CONSUMER", "cmo-agent"]`.
   - **D4 Entitlement Gate (`services/capability_registry_service.py:101-139`):** Deny-by-default check on `POST /access/request` and retrieval; validates `AUTH_ENTITLED_APPS_<ACTOR_CLEAN>` (e.g., `AUTH_ENTITLED_APPS_CMO_AGENT=CMO_AGENT,cmo-agent`) or injected `actor_application_entitlements`.
   - **Production TANTRA Gate (`main.py:2640,2667`):** In `ENVIRONMENT=production`/`prod`, `POST /access/request` and `POST /capabilities/{id}/retrieve` require `identity.is_tantra_verified` (RS256 with issuer in `tantra-sarathi`, `masterdb-test-fixture` [non-prod only], `masterdb`, `masterdb-production`).
4. **Local Working Tree Observation (`git diff`):**
   - Uncommitted local modifications in `auth/service.py` (lines 372–373, 535–540) and `main.py` (lines 2576–2577, 2589–2590, 2605–2606, 2620–2621) contain duplicate method/condition/parameter lines (e.g., duplicate `identity` parameter in `list_capabilities`, `get_capability`, `get_capability_contract`, `get_capability_versions`) that cause Python `SyntaxError` on import until cleaned or reverted. Per Phase 4 rules, no files were modified.

---

## Phase 2: Deployment Configuration & Environment Separation

### 2.1 Deployment Platforms & Infrastructure Found

1. **Docker + GitHub Actions VM Deployment (`.github/workflows/cicd.yml`, `docker-compose.yml`, `Dockerfile`):**
   - Triggered on push to `main` or manual `workflow_dispatch` (`deploy`/`rollback`).
   - Builds `masterdb-ingestion-certification-service` (Python 3.11, `uvicorn main:app --host 0.0.0.0 --port 8000`), pushes to DockerHub, generates `.env` from GitHub Actions secrets `${{ secrets.MASTERDB_ENV_FILE }}` and `${{ secrets.POSTGRES_PASSWORD }}`, and deploys via SSH/SCP to `${{ secrets.VM_USERNAME }}@${{ secrets.VM_IP }}:${{ secrets.VM_PORT }}` under `MASTERDB/` on `START_PORT: "30308"` (`30308:8000` in `docker-compose.yml`) alongside `postgres:16-alpine`.
   - `masterdb_vana_deployment_guide.md:6,18,27` identifies this VM as `http://163.128.209.18:30308` ("Staging & Production") and notes it serves live or staging ecosystem traffic over plaintext HTTP.
2. **Render PaaS (`PRODUCTION_HARDENING.md`, `evidence_packet/deployment_proof/masterdb_deployment_status.md`, `ECOSYSTEM_ENDPOINTS.md`):**
   - Production service URL documented and probed: `https://bhiv-masterdb-ingestion-certification.onrender.com`.
   - `ECOSYSTEM_ENDPOINTS.md:37,42-48` also notes `PRAVAH_MASTERDB_API` pointing to `masterdb-ingestion-certification-service.onrender.com` (an unverified/mismatched hostname relative to `bhiv-masterdb-ingestion-certification.onrender.com`).
3. **Production Endpoint Specified in Prompt (`https://kosha.blackholeinfiverse.com`):**
   - **Not present anywhere in this repository.** The only `*.blackholeinfiverse.com` hostnames in the repo are `https://parakosha.blackholeinfiverse.com` (`MDU_BASE_URL` — the upstream MDU service) and `parikshak.blackholeinfiverse.com/api` (`PRAVAH_PARIKSHAK_API`).

### 2.2 Dev vs. Production Separation & Current Local State

- **Deployment Environment Separation:** **Not separated in CI/CD or config.** `.github/workflows/cicd.yml` has only a single `main` branch deployment job, and no `dev` or `staging` URL/workflow is defined. Code-level mode separation relies strictly on `ENVIRONMENT` (`production`/`prod` vs `development`/unset).
- **Verified Dev Base URL:** **Not found** (no deployed Dev URL exists in the repository; local runtime only uses `http://127.0.0.1:8000` or `http://localhost:30308`).
- **Production Base URLs:**
  - Prompt-specified: `https://kosha.blackholeinfiverse.com` (not in repo; unverified here).
  - Repository-documented: `https://bhiv-masterdb-ingestion-certification.onrender.com` (Render HTTPS) and `http://163.128.209.18:30308` (VM HTTP).
- **Secret Manager / Credential Management Locations:**
  - **GitHub Actions Secrets** (`.github/workflows/cicd.yml`): `MASTERDB_ENV_FILE`, `POSTGRES_PASSWORD`, `DOCKER_USERNAME`, `DOCKER_PASSWORD`, `VM_IP`, `VM_USERNAME`, `VM_PASSWORD`, `VM_PORT`.
  - **Render Dashboard Environment Variables:** Production web service `bhiv-masterdb-ingestion-certification` (`evidence_packet/handover.md:157-159`, `PRODUCTION_HARDENING.md:113`).
  - **TANTRA Sarathi IdP (`https://sarathi-9n5g.onrender.com`):** External identity provider holding the RS256 signing private key (`evidence_packet/handover.md:154-156`, `evidence_packet/review_packet.md:175`).
  - **Yotta/Pravah Secrets Manager (external):** Referenced only as unresolved `##YOTTA_URL:<name>##` template strings in `ECOSYSTEM_ENDPOINTS.md:71-76`.
- **Current Environment Credential Check (Names Only — No Values Printed):**
  - **Process environment:** Contains only `AGY_REQUIRE_AUTHENTICATED_UI_BOOTSTRAP` and `ANTIGRAVITY_AUTH_SUCCESS_APP`. Zero `MASTERDB_*`, `AUTH_*`, or `JWT_*` variables are exported in the shell.
  - **Local `.env` file:** Present with non-placeholder entries for `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DOCKER_USERNAME`, `IMAGE_TAG`, `MASTERDB_PORT`, `MDU_BASE_URL`, `MDU_API_KEY`, `AUTH_JWT_SECRET`, `MASTERDB_STORAGE_DIR`, `RATE_LIMIT_MAX_REQUESTS`, `RATE_LIMIT_WINDOW_SECONDS`, `VANA_BASE_URL`, `VANA_API_KEY`, `BHARATMALA_ACCESS_TOKEN`, `MARINE_INTELLIGENCE_TOKEN`.
  - **Missing from local `.env`:** `ENVIRONMENT`, `AUTH_PASSWORD`, `MASTERDB_AUTH_PASSWORD`, `ADMIN_PASSWORD`, `AUTH_ALLOWED_ACTORS`, `AUTH_JWT_PUBLIC_KEY`, `AUTH_JWT_PUBLIC_KEY_PATH`, `AUTH_ENTITLED_APPS_CMO_AGENT`, `MASTERDB_BEARER_TOKEN`, `MASTERDB_URL`, `MASTERDB_BASE_URL`.

---

## Phase 3: Bearer Token & Read Endpoint Investigation

### 3.1 Token Endpoint & Provisioning Assessment

- **Is `/auth/token` active?**
  - **Production:** **Blocked/Disabled** by design (`auth/service.py:295-296` returns `403` when `ENVIRONMENT=production`; live Render probe in `evidence_packet/deployment_proof/masterdb_deployment_status.md:75-88` returned `401` due to missing `AUTH_ALLOWED_ACTORS`).
  - **Non-production:** **Code-implemented (`main.py:2139`)**, active only when `AUTH_JWT_SECRET`, `AUTH_ALLOWED_ACTORS`, and `AUTH_PASSWORD`/`MASTERDB_AUTH_PASSWORD`/`ADMIN_PASSWORD` are all set. Currently **inactive** in the local `.env` because `AUTH_ALLOWED_ACTORS` and password variables are unset.
- **Actor-based authentication:** **Yes** (non-prod only), gated by `AUTH_ALLOWED_ACTORS` + password verification (`hmac.compare_digest`), with server-assigned roles (`resolve_roles()`).
- **RS256 enforcement:** **Enforced in production** (`JWT_ALGORITHM` defaults to `RS256`; `HS256` rejected at startup and runtime; `AUTH_JWT_PUBLIC_KEY` >= 2048-bit required). In non-production, both `RS256` and `HS256` are accepted.
- **Existing non-production token provisioning process:**
  1. `POST /auth/token` (HS256, requires `ENVIRONMENT != production`, `AUTH_JWT_SECRET`, `AUTH_ALLOWED_ACTORS`, and `AUTH_PASSWORD`/`ADMIN_PASSWORD`).
  2. `scripts/issue_vana_token.py` (administrative CLI supporting `--algorithm HS256` with `AUTH_JWT_SECRET` for dev/staging or `--algorithm RS256` with `--private-key-path` / `AUTH_JWT_PRIVATE_KEY` for RS256 environments).
  3. `tests/identity_fixtures.py` (test-only RSA keypair with issuer `masterdb-test-fixture` — strictly prohibited outside automated tests and rejected in production).

### 3.2 Exact Endpoint Paths & HTTP Methods for the Five Required Read Operations

Inspected directly from `main.py` and `openapi.json` (`OpenAPI 1.3.0`, 186 paths):

| Required Operation | Exact Endpoint Path(s) | HTTP Method | Auth / Scope Requirement in `main.py` | CMO Readiness / Applicability Note |
|---|---|---|---|---|
| **1. Discovery** | `/capabilities`, `/tantra/capabilities`<br>`/capabilities/{capability_id}`, `/tantra/capabilities/{capability_id}`<br>`/capabilities/{capability_id}/versions`<br>`/discovery/packages`<br>`/datasets`, `/datasets/{dataset_id}`<br>`/bcaes/registries`, `/bcaes/search` | `GET` | `/capabilities*`: `get_identity` on `HEAD` (`require_capabilities_read` i.e. `masterdb:capabilities:read` in working tree).<br>`/discovery/packages`, `/datasets*`: `get_identity` (Bearer JWT).<br>`/bcaes/*`: No auth decorator in `main.py` (note: `openapi.json` includes global security). | `cap-cmo-marketing-intelligence` is seeded in `CapabilityRegistryService` (`services/capability_registry_service.py:594`). `ds-cmo-marketing-001` is **not** seeded in `PackageRegistryService` or `BCAESRegistryService` on startup. |
| **2. Schema** | `/capabilities/{capability_id}/contract`, `/tantra/capabilities/{capability_id}/contract`<br>`/datasets/{dataset_id}/schema`<br>`/mdu/schema/{dataset_id}`<br>`/mdu/schema-compatibility/{dataset_id}` | `GET` | `/capabilities/*/contract`: `get_identity` on `HEAD` (`require_capabilities_read` in working tree).<br>`/datasets/{id}/schema`, `/mdu/schema*`: No auth decorator in `main.py`. | `GET /capabilities/cap-cmo-marketing-intelligence/contract` returns the CMO contract (`mdu_contract_ref`, inputs/outputs). `GET /datasets/ds-cmo-marketing-001/schema` falls back to MDU/registry version (`schema_version` is `None` if package unregistered). |
| **3. Provenance** | `/datasets/{dataset_id}/provenance`<br>`/provenance/{package_id}`<br>`/packages/{package_id}/lineage`<br>`/mdu/provenance/{dataset_id}` | `GET` | No auth decorator in `main.py` (uses `PackageRegistryService` / `KnowledgeObjectService` / `MDUContractAdapter`). | `GET /datasets/ds-cmo-marketing-001/provenance` raises `404` (`PackageNotFoundError`) unless `ds-cmo-marketing-001` is registered as a `KnowledgePackage` first (`services/dataset_retrieval_service.py:100-104`). |
| **4. Relationships** | `/bcaes/relationships/{object_id}`<br>`/bcaes/dependencies/{object_id}`<br>`/shared/{service_name}/{record_id}/resolve`<br>`/packages/{package_id}/lineage` | `GET` | No auth decorator in `main.py`. | `GET /bcaes/relationships/{object_id}` requires an object registered in `BCAESRegistryService` (otherwise `404`); CMO objects are not auto-seeded into `bcaes_registry` at startup. |
| **5. Validation** | `/status/{dataset_id}`<br>`/report/{dataset_id}`<br>`/tantra/certification/{dataset_id}`<br>`/packages/{package_id}/retrieval`, `/tantra/packages/{package_id}/retrieval-readiness`<br>`/packages/{package_id}/audit`<br>`/bcaes/validate/*` (`classification`, `duplicates`, `ownership`, `authority-boundaries`, `version-compatibility`, `dependency-integrity`, `architecture`)<br>*(Active validation: `/validate`)* | `GET`<br>*(Active: `POST`)* | All listed `GET` routes have no auth decorator in `main.py`.<br>`POST /validate` requires `require_admin_operator`. | `GET /status/ds-cmo-marketing-001` and `GET /report/ds-cmo-marketing-001` return `404` unless a validation run has populated `ReportService`. Actual CMO data retrieval (`POST /access/request`, `POST /capabilities/cap-cmo-marketing-intelligence/retrieve`) also uses `POST`, not `GET`. |

---

## Final Questions & Direct Answers

### 1. Where can Kavy obtain the original non-production MASTERDB Bearer Token?
No pre-existing or "original" non-production MASTERDB Bearer Token (`MASTERDB_BEARER_TOKEN`) exists in this repository, `.env`, `.env.example`, or CI/CD definitions.
- **If testing against a deployed Dev/Staging server:** It must be obtained from the **TANTRA Sarathi** non-production/staging identity provider (`https://sarathi-9n5g.onrender.com`, if RS256 is enforced) or issued against that Dev server's configured auth credentials stored in **GitHub Actions Secrets** (`MASTERDB_ENV_FILE`) or the **Render Dashboard** environment configuration.
- **If testing against a local Dev instance (`http://127.0.0.1:8000`):** Kavy can generate a non-production HS256 Bearer token locally via `POST /auth/token` or `python scripts/issue_vana_token.py --algorithm HS256` after configuring the missing auth env vars in `.env` (and cleaning the uncommitted duplicate-line syntax errors in `auth/service.py` and `main.py`).

### 2. Who needs to provision it?
- **For RS256 tokens (Production or RS256-configured Staging/Dev):** **TANTRA Sarathi / Identity Team** (to issue client credentials and mint an RS256 JWT for `sub: cmo-agent` with `iss: tantra-sarathi` and `aud: masterdb`), **or** the **MASTERDB Platform Lead / Infrastructure Owner (Kavy / Shivam Pal)** if using MASTERDB's own RSA private key via `scripts/issue_vana_token.py`.
- **For Dev/Staging server configuration & HS256 local issuance:** **Kavy (MASTERDB Platform & Infrastructure Lead)** / **DevOps** must provision the required server-side environment variables in the target Dev deployment (Render Dashboard or GitHub Actions Secrets).

### 3. What exact environment variables must be configured?
**On the MASTERDB Dev/Staging Server:**
- `ENVIRONMENT=development` (or `staging`; non-`production` if allowing HS256/`/auth/token`, or `production` if enforcing RS256)
- `AUTH_JWT_SECRET` (32+ char random secret; fallback alias `JWT_SECRET`)
- `AUTH_ALLOWED_ACTORS` (e.g., `cmo-agent,kavy,admin` — required for `POST /auth/token`)
- `AUTH_PASSWORD` (or `MASTERDB_AUTH_PASSWORD`) and/or `ADMIN_PASSWORD` (required for `POST /auth/token`)
- `AUTH_ENTITLED_APPS_CMO_AGENT=CMO_AGENT,cmo-agent` (required for D4 entitlement check on `/access/request` and retrieval)
- *(If RS256 is enabled/enforced)*: `AUTH_JWT_PUBLIC_KEY` (or `AUTH_JWT_PUBLIC_KEY_PATH`), `JWT_ALGORITHM=RS256`, and optionally `AUTH_ISSUER`, `AUTH_JWT_AUDIENCE`, `AUTH_REVOCATION_STORE_PATH`
- *(Optional role overrides)*: `AUTH_ROLES_CMO_AGENT` (e.g., `ecosystem-reader,cmo-agent`), `AUTH_OPERATOR_ACTORS`, `AUTH_ADMIN_ACTORS`
- *(Persistence)*: `MASTERDB_DATABASE_URL` or `MASTERDB_STORAGE_DIR`

**On the CMO Client / Test Runner (not read by MASTERDB server, used by consumer tooling):**
- Target Base URL (`MASTERDB_BASE_URL` / `PRAVAH_MASTERDB_API`)
- Bearer Token (`MASTERDB_BEARER_TOKEN`) or consumer credentials (`AUTH_PASSWORD` / `MASTERDB_AUTH_PASSWORD`) if minting in non-production.

### 4. What is the verified Dev URL?
**None verified (`Not found`).** No deployed Dev or Staging base URL exists in the repository. Only local runtime URLs (`http://127.0.0.1:8000` / `http://localhost:30308`), a shared VM (`http://163.128.209.18:30308`, labeled "Staging & Production" in `masterdb_vana_deployment_guide.md`), and Render production (`https://bhiv-masterdb-ingestion-certification.onrender.com`) are documented.

### 5. Can the five GET-only CMO validation requests be executed?
**No — not currently executable against a deployed Dev environment.**
1. There is no verified deployed Dev URL (`Not found`).
2. There is no provisioned non-production Bearer token (`MASTERDB_BEARER_TOKEN`) or RS256 TANTRA Sarathi credential in this environment.
3. Even with a valid Bearer token, `GET /capabilities/cap-cmo-marketing-intelligence` and `GET /capabilities/cap-cmo-marketing-intelligence/contract` will succeed against seeded data, whereas `GET /datasets/ds-cmo-marketing-001/provenance`, `GET /status/ds-cmo-marketing-001`, `GET /report/ds-cmo-marketing-001`, and `GET /bcaes/relationships/{object_id}` depend on package/report/BCAES records that are not auto-seeded at startup (and CMO retrieval + active validation use `POST` routes).

### 6. What remains blocked?
1. **Dedicated Dev Deployment URL:** Clarify/provision a dedicated Dev/Staging URL (separate from production `https://kosha.blackholeinfiverse.com` and `https://bhiv-masterdb-ingestion-certification.onrender.com`).
2. **Bearer Token / IdP Provisioning:** Obtain an authorized RS256 token from TANTRA Sarathi (`cmo-agent`) or provision Dev auth variables (`AUTH_ALLOWED_ACTORS`, `AUTH_PASSWORD`, `AUTH_JWT_PUBLIC_KEY`, `AUTH_ENTITLED_APPS_CMO_AGENT`) in the Dev host's secret store.
3. **Working-Tree Syntax Hygiene:** Uncommitted edits in `auth/service.py` (lines 372–373, 535–540) and `main.py` (lines 2576–2577, 2589–2590, 2605–2606, 2620–2621) introduce duplicate definitions/parameters that block local server startup until resolved or reverted.
4. **Repository Remote Alignment:** Local `origin` points to `Kavychangela/masterdb-ingestion-certification-service.git` rather than `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`.
