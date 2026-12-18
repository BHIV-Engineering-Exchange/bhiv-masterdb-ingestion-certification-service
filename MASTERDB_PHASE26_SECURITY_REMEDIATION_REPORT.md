# MasterDB Phase 26 — PR #28 Security Review Remediation Report

**Date:** 2026-12-18  
**Branch:** `fix/tantra-policy-split-grant-integrity` (remediating [PR #28](https://github.com/BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service/pull/28) from `baae4dc`; kept separate from PR #27)  
**Push Status:** Held locally in one consolidated commit pending Kavy's renewed push authorization.

---

## 1. Hemanth Security Review Findings Remediated

1. **Removed Non-TANTRA Retrieval Alias (`auth/dependencies.py`):**
   - Removed `or p.startswith("/capabilities/")` from `_match_sarathi_route_policies()` and `is_retrieve_read`.
   - `POST /capabilities/{id}/retrieve` now returns `403 DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE` for Sarathi callers holding `masterdb.tantra.retrieve@v1`.
   - Preserved `POST /tantra/capabilities/{id}/retrieve` -> `masterdb.tantra.retrieve@v1` and all three access-request aliases (`POST /tantra/access/request`, `POST /access/request`, `POST /capabilities/access/request`) -> `masterdb.tantra.access.request@v1`.
2. **Production PostgreSQL Grant Persistence Wiring, Startup Gate & Readiness (`main.py`):**
   - Wired `capability_registry_service.grant_store = _sql_store("access_grants")` when `MASTERDB_DATABASE_URL` is configured.
   - Added production startup enforcement: `_access_grants_sql_store.ping()` is verified at startup when `MASTERDB_DATABASE_URL` is set, and production refuses startup if durable grant storage is missing, unavailable, or fails initialization (never silently falling back to container-local filesystem storage).
   - Added `grant_store` health probing to `GET /ready` (returns `503 degraded` if missing in production or `.ping()` fails).
   - Migration compatibility verified: `SqlArtifactStore` idempotently ensures `artifact_records` (`store_name`, `key`, `value_json`, `updated_at`) via `_Base.metadata.create_all()`.
3. **Atomic Storage Enforcement & Token Save Rollback (`services/capability_registry_service.py`, `main.py`):**
   - Rejected non-atomic `grant_store` implementations (missing `create_if_absent`) fail-closed with `GrantPersistenceError` (`HTTP 503`).
   - On `grant_store.save(access_token, ...)` failure, rolled back `grant_store.delete(request_id)`, left in-memory `_access_contracts` untouched, and returned `HTTP 503` without leaving inconsistent grants.
   - Removed the 5 unreachable `DuplicateAccessRequestError` exception handlers in `main.py` (retaining it solely in `request_capability_access`).

---

## 2. Retry Behavior & Server-Generated `request_id` Guidance

- **Caller-Supplied `request_id` (Non-Idempotent Creation):** Any reuse of a previously stored `request_id` (active, expired, revoked, or cross-caller) is rejected atomically with **`HTTP 409`** (`DuplicateAccessRequestError`), leaving the original grant unchanged.
- **Transient `HTTP 503` Retries:** If `GrantPersistenceError` (`HTTP 503`) occurs before grant commitment, `request_id` is rolled back cleanly so callers may safely retry with a fresh Sarathi token (single-use `jti`) or a fresh `request_id`.
- **Omitted `request_id` (Server-Generated):** When `request_id` is omitted, MasterDB generates a unique `req-<12 hex chars>` identifier (`uuid.uuid4().hex[:12]`) and persists it atomically.

---

## 3. Verification Evidence

- **Focused Security, Production Startup (All 4 Cases), Persistence & Real PostgreSQL 17 Concurrency Suite (`tests/test_phase23_tantra_policy_split_and_grant_integrity.py` + `tests/test_phase14_security_hardening.py` + `tests/test_persistence_security.py`):** **`34 passed, 0 failed, 0 skipped`** (`48.83s`), explicitly verifying:
  - **Case 1 (Production, `MASTERDB_DATABASE_URL` & `MASTERDB_STORAGE_DIR` missing):** Startup refused (`returncode != 0`), no local filesystem fallback.
  - **Case 2 (Production, PostgreSQL unreachable even with `MASTERDB_STORAGE_DIR` set):** Startup refused (`returncode != 0`), no filesystem fallback.
  - **Case 3 (Production, valid PostgreSQL 17.6):** Startup succeeded; `main.capability_registry_service.grant_store` wired to `SqlArtifactStore(store_name="access_grants")`; grant `request_id` and `access_token` persisted across full process restart via actual `main.py` wiring.
  - **Case 4 (Non-production, permitted `MASTERDB_STORAGE_DIR`):** Startup succeeded with `ArtifactStore` inside `MASTERDB_STORAGE_DIR/access_grants`.
  - Non-TANTRA `POST /capabilities/{id}/retrieve` -> `403 DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE`; `/ready` `grant_store` `200`/`503`.
  - Two-instance 8-worker concurrency on Filesystem `ArtifactStore` (`1` accepted, `7` rejected), SQLite `SqlArtifactStore` (`1` accepted, `7` rejected), and **real PostgreSQL 17.6 `SqlArtifactStore`** (`1` accepted, `7` rejected via `artifact_records_pkey`).
  - Active, expired, revoked, and cross-caller duplicate `request_id` -> `HTTP 409` with original grant preserved; non-atomic store rejection & `access_token` save failure rollback -> `HTTP 503`.
  - RS256 backward compatibility, `confirmed=False` on both new policies, replay protection, and route isolation.
- **Live PostgreSQL 17.6 End-to-End API & Invalid-Credentials Startup Verification (`10/10` Passed):** Verified via actual `main.py` initialization & `TestClient` HTTP API against isolated PostgreSQL 17.6 (`127.0.0.1:5433/masterdb_tantra_local`): startup refusal on invalid DB credentials (`role "invalid_user" does not exist`) with `MASTERDB_STORAGE_DIR` set, grant creation + synthetic retrieval + RS256 `jti` replay `401`, active/revoked/expired `409` with original grant preserved, `1x 200` / `7x 409` across 8 concurrent HTTP API requests, fresh process restart availability, and `HTTP 503` rollback on token-save failure.
- **Lint, Compilation & Diff Hygiene:** `flake8`, `python -m compileall -q`, and `git diff --check` exited `0`.
- **Complete `pytest` Regression Suite (no exclusions, prior run on same core implementation):** **`1,223 passed, 9 skipped, 0 failed`** (`787.20s` / `0:13:07`; 8 baseline sandbox/env skips + 1 gated PostgreSQL concurrency skip when `MASTERDB_TEST_POSTGRES_URL` is unset, verified above against live PostgreSQL 17.6).

---

## 4. Changed Files Since `baae4dc` & Remaining Blockers

- **Changed Files (`6`):** `auth/dependencies.py`, `main.py`, `services/capability_registry_service.py`, `tests/test_phase23_tantra_policy_split_and_grant_integrity.py`, `MASTERDB_PHASE23_TANTRA_POLICY_SPLIT_REPORT.md`, `MASTERDB_PHASE26_SECURITY_REVIEW_REMEDIATION_REPORT.md`.
- **Remaining Blockers:** Kavy's renewed push authorization for this consolidated Phase 26 commit on `fix/tantra-policy-split-grant-integrity`, Hemanth's final security review of PR #28, and Kavy's separate merge authorizations for PR #27 and PR #28.
