# MASTERDB Security Test Results

**Date:** 2026-12-30  
**Python Version & Environment:** `Python 3.11.9` (`C:\Users\kavy1\.masterdb-py311-venv`, installed from `requirements.txt` without modifying `requirements.txt` or installing compiler toolchains; matches `Dockerfile` `python:3.11-slim` and `.github/workflows/cicd.yml` `python-version: "3.11"`)  
**Test File:** [tests/test_engineer_portal_security.py](file:///c:/Users/kavy1/OneDrive/Desktop/bhiv-masterdb-ingestion-certification-service-feature-masterdb-candidate-staging/bhiv-masterdb-ingestion-certification-service-feature-masterdb-candidate-staging/tests/test_engineer_portal_security.py)

---

## 1. Executed Checks (Python 3.11.9)

| Suite / Check | Command | Executed | Passed | Failed | Skipped | Classification |
|---|---|---|---|---|---|---|
| Python syntax & bytecode compilation | `python -m py_compile ...` | Yes | 9 files | 0 | 0 | **VERIFIED** |
| Git whitespace & conflict markers | `git diff --check` | Yes | Yes | 0 | 0 | **VERIFIED** |
| Engineer Portal security tests | `python -m pytest tests/test_engineer_portal_security.py -q -o log_cli=false --show-capture=no` | Yes | **9** | **0** | **0** | **VERIFIED** |
| Auth, Browser SSO, Sarathi EdDSA, Endpoint Matrix & T2 Authz | `python -m pytest tests/test_authentication_security.py tests/test_browser_sso_and_availability.py tests/test_sarathi_eddsa_v15_security.py tests/test_endpoint_access_matrix.py tests/test_t2_authorization.py -q` | Yes | **150** | **0** | **0** | **VERIFIED** |
| Persistence, Upload, Database Targets & Portal | `python -m pytest tests/test_persistence.py tests/test_persistence_security.py tests/test_fresh_session_persistence.py tests/test_database_targets_api.py tests/test_upload_service.py tests/test_engineer_portal_security.py -q -o log_cli=false --show-capture=no` | Yes | **69** | **0** | **0** | **VERIFIED** |
| Full regression suite | `python -m pytest -q -o log_cli=false --show-capture=no` | Partial (~18%) | — | 0 | 2 | **PARTIALLY VERIFIED** *(cancelled on session pause/resume before 100% completion)* |
| Frontend browser DOM E2E | `node` / browser E2E | No | 0 | 0 | 0 | **NOT VERIFIED** *(no `node`/`npm` or live browser run; `GET /portal` HTTP 200 verified in `pytest`)* |

**Totals across completed `pytest` runs:** `219` test executions (`210` unique tests excluding the 9-test portal suite counted in both run 1 and run 3), **219 passed, 0 failed, 0 skipped** (in the completed suites).

---

## 2. Security & Persistence Verification Coverage

### Engineer Portal Security Suite (`tests/test_engineer_portal_security.py` — 9/9 Passed)
1. `test_unauthenticated_and_invalid_session_rejected` — HTTP 401 on all `/portal/*` endpoints without auth or with invalid session cookie.
2. `test_tenant_isolation_and_fail_closed_resolution` — Fail-closed `DENY:TENANT_UNRESOLVED` (403), Tenant A vs. Tenant B catalog isolation, cross-tenant dataset denial (403), spoofed `X-Tenant-Id` rejection (`DENY:CROSS_TENANT_ACCESS`).
3. `test_dataset_rbac_and_field_level_filtering` — Independent dataset-level permissions (`allowed_actors`/`allowed_roles`), `restricted_fields` stripping in details and preview, HTTP 403 on restricted-field queries.
4. `test_engineer_vs_steward_vs_admin_privileges` — Role separation across Engineer, assigned vs. unassigned Dataset Steward, and Administrator.
5. `test_idor_prevention_and_export_url_reuse` — `query_id` ownership binding (403), `export_id` ownership binding (403), invalid download token rejection (403), authorized CSV download (200), one-time export URL reuse blocking (410).
6. `test_sso_session_revocation_and_audit_secret_hygiene` — Pravesh SSO callback, server-side role/tenant mapping, CSRF-protected logout + session revocation (401 after logout), zero secrets/tokens in audit logs.
7. `test_eddsa_sarathi_tenant_compatibility` — Sarathi EdDSA JWT decoding with RFC 7638 `kid` thumbprint and `sarathi:tenant_id` claim.
8. `test_portal_frontend_serves_six_screens_without_manual_token_entry` — `GET /portal` serves all 6 screens, disables manual token entry, and has zero external `unpkg.com` CDN references.
9. `test_portal_persistence_survives_service_restart` — Query metadata and one-time CSV export state persist across `PortalGovernanceService` restarts backed by `SqlArtifactStore`.

### Persistence Verification (`PARTIALLY VERIFIED` locally; `SqlArtifactStore` SQLite verified)
- **Verified:** `PortalGovernanceService`, `DatasetAuthorizationService`, and `TenantMembershipStore` persist state in `SqlArtifactStore` (verified across simulated restarts in `test_portal_persistence_survives_service_restart` and 60 persistence/upload/target tests). `main.py` also enforces `MASTERDB_DATABASE_URL` in production mode (`_IS_PRODUCTION`) and uses `_persist_path(...)` in non-SQL local mode.
- **Not verified locally:** Live PostgreSQL `MASTERDB_DATABASE_URL` integration (no live PostgreSQL server in local test environment).

### Frontend Verification (`PARTIALLY VERIFIED`)
- **Verified:** `GET /portal` returns HTTP 200 with all 6 screens (`CompanyLoginScreen`, `DatasetCatalogScreen`, `DatasetWorkspace` for Details/Preview/Download-Query, `AccessRestrictedScreen`), real `/auth/*` and `/portal/*` API calls, MASTERDB `error.message` envelope parsing, and zero external CDN dependencies (CSP-compatible).
- **Important nuance:** `frontend/engineer-portal.html` uses a custom lightweight React-API-compatible DOM/hook micro-runtime (not genuine React 18) because `node`/`npm` are not installed. Live interactive browser DOM testing was not executed.

---

## 3. Remaining Blockers

1. **Full Regression Suite Completion:** Run `python -m pytest -q` to 100% completion in CI (local run reached ~18% before session pause/resume).
2. **Live External Dependencies:** Live Pravesh SSO IdP, live Sarathi EdDSA signing keys, and live PostgreSQL `MASTERDB_DATABASE_URL` remain external to this local test environment.
3. **Live Browser E2E:** Interactive browser verification of `frontend/engineer-portal.html` has not been executed.
