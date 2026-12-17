# MasterDB Phase 14 Security Hardening Report

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Hotfix Branch:** `fix/artifactstore-path-traversal` (from `origin/main` @ `9f2f420`, commit `38048a2`)  
**Feature Branch:** `feat/vajra-sarathi-eddsa-auth`  
**Date:** 2026-12-17  

---

## 1. Executive Summary

Phase 14 addresses every actionable finding from Hemanth's `REPLY_TO_MASTERDB_FINAL_REVIEW.md` and `REPLY_TO_MASTERDB_POLICY_AUTHORIZATION.md`, including the critical `ArtifactStore` / `request_id` path traversal hotfix on `main`, production RS256 hardening (Item A), `/production/*` route policy enforcement (Item B), single-boundary write replay (Item C), VAJRA policy security across all 8 unconfirmed policies, proposed `masterdb.read@v1` narrowing, scheduled `jti` cleanup, structured audit logging improvements, and full accounting of the 7 additional Sarathi `trace_id`s.

All 8 outstanding policies in `POLICY_OPERATION_MAP` (`auth/sarathi_registry.py`) remain `confirmed: False` (fail-closed) pending separate operational authorization.

---

## 2. Key Changes Implemented

1. **Critical `ArtifactStore` & `request_id` Hotfix (`services/artifact_store.py`, `models.py`, `services/capability_registry_service.py`):**
   - Enforced strict safe-segment validation (`^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`, blocking `..`, `/`, `\`, `:`, null bytes) and resolved-path containment (`relative_to(base)` + symlink rejection) across `report_path`, `save`, `load`, `delete`, `persist_target_dataset`, `get_target_dataset`, and `list_target_records`.
   - Restricted `CapabilityAccessRequest.request_id` and `CapabilityRetrieveRequest.request_id` to `^[A-Za-z0-9_-]{1,64}$`, covering `/tantra/access/request`, `/access/request`, and `/capabilities/access/request`.
2. **RS256 Security Hardening (`auth/service.py`, `security/middleware.py` — Item A):**
   - In production (`ENVIRONMENT`/`APP_ENV`/`MASTERDB_ENV` = `production`/`prod`), RS256 verification now requires `exp`, `iss`, `aud`, `sub`, and `jti`, rejects privileged admin/operator roles (`ADMIN_ROLES | OPERATOR_ROLES | {"masterdb_admin", "governor", "ansh_gov_lead"}`), and enforces persistent atomic `jti` replay protection via `SarathiReplayStore`.
   - **Recommended Production Target:** Run production with `JWT_ALGORITHM=EdDSA` (Sarathi EdDSA only) and retire RS256 once staging migration completes; no deployed production config was modified and no retirement date was chosen unilaterally.
3. **`/production/*` Route Policy Enforcement (`security/middleware.py`, `api/production.py` — Item B):**
   - `SecurityMiddleware` now delegates `EdDSA` service identities through `_enforce_sarathi_service_policy`, rejecting unmapped routes (`POST /production/verify` → `403 DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE`) and wrong policies (`GET /production/audit` with `masterdb.read@v1` → `403 DENY:POLICY_MISMATCH`).
   - `POST /production/verify` now calls `verifier.verify(..., consume_replay=False)` so token inspection never consumes a `jti`.
4. **Write Replay Single Boundary (`auth/service.py`, `auth/dependencies.py` — Item C):**
   - Removed automatic `is_write` recording from `_decode_sarathi_eddsa_token` so `auth/dependencies.py:_enforce_sarathi_service_policy` records `decision_sub_lower` **once** after route, policy, and caller authorization succeed.
5. **VAJRA Policy Security & Proposed `masterdb.read@v1` Restriction (`auth/dependencies.py`, `api/vajra.py`, `services/vajra/service.py`):**
   - `masterdb.vajra.read@v1`: Filtered `GET /vajra/intelligence/events` by `allowed_actors=[subject, effective_requester]` to prevent cross-user event disclosure.
   - `masterdb.vajra.write@v1`: Added least-privilege route bindings for `POST /vajra/wallets`, `POST /vajra/transactions`, and `PATCH /vajra/transactions/` (policy remains `confirmed: False`).
   - `masterdb.vajra.audit.read@v1` & `masterdb.vajra.permissions.read@v1`: Replaced `require_admin_operator` with `_require_admin_or_sarathi_service`; scoped service reads to `identity.actor` and permitted non-PII fields (`GET /vajra/audit`) or explicit `subject` + `requester == identity.actor` (`GET /vajra/permissions`).
   - `masterdb.vajra.audit.write@v1`: Bound `actor = identity.actor`, `trace_id = identity.trace_id` when present, and restricted `status` to `{"completed", "failed", "recorded"}`.
   - `masterdb.vajra.permissions.write@v1`: Bound `requester = identity.actor` and required verified `X-Pravesh-Token` matching `body.subject`.
   - `masterdb.tantra.read@v1` & `masterdb.capabilities.read@v1`: Removed `masterdb.capabilities.read@v1` from `POST` access/retrieve routes; treated `POST */access/request` as a write for `record_write_decision`.
   - **Proposed `masterdb.read@v1` Restriction:** Narrowed `masterdb.read@v1` in `_SARATHI_ROUTE_BINDINGS` to `GET /production/health` and `GET /tantra/capabilities` only (removing `/production/audit` and `/vajra/*`). Requires reviewer approval before merge/deployment.
6. **Additional Auth, Lifecycle & Logging Hardening:**
   - `auth/sarathi_registry.py`: Rejected operator-class roles and wildcard `*` scopes at load time (`from_env`) and in `authorize_caller`.
   - `auth/service.py`: Fixed rollback (`AUTH_SARATHI_ENABLED=false` + `JWT_ALGORITHM=RS256` disables EdDSA even if pinned keys remain); unified `ENVIRONMENT`/`APP_ENV`/`MASTERDB_ENV` checks; suppressed `ALLOW:VERIFIED_SARATHI_IDENTITY` during `consume_replay=False` rate-limiter inspection; added `trace_id`, `execution_id`, and `jti` to security decision logs.
   - `middleware/rate_limit_middleware.py`: Removed unreachable `TypeError` fallback.
   - `main.py`: Added `_app_lifespan` periodic `purge_expired_jtis()` task.
   - `tests/test_sarathi_eddsa_v15_security.py`: Replaced external file-path check with deterministic in-repo non-production sample tokens.
   - `tests/test_phase14_security_hardening.py`: Added comprehensive regression coverage for all Phase 14 fixes.

---

## 3. Clock Synchronization & Seven-Token Investigation

- **Clock Drift (`28.6s`):** `w32tm /query /status` on the local Windows test host returned `The service has not been started. (0x80070426)`, explaining why the local OS clock lagged Sarathi UTC by `28.6s`. Production MasterDB instances must run NTP to stay within Sarathi's `5s` leeway.
- **7 Additional `trace_id`s Accounted For:** Recorded in [SARATHI_AUDIT_CORRELATION_REPORT.md](file:///C:/Users/Microsoft/.gemini/antigravity/scratch/masterdb-main-wt/SARATHI_AUDIT_CORRELATION_REPORT.md) (2 early `run_live_sarathi_e2e.py` clock-skew failures before reaching MasterDB, 1 Swagger UI `GET /production/health` `200`/`401` run, and 4 Swagger UI CDP timeout retries before reaching MasterDB).
