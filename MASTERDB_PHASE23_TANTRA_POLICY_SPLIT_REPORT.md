# MasterDB Phase 23 — TANTRA Policy Split & Access Grant Security Hardening Report

**Date:** 2026-12-17  
**Branch:** `fix/tantra-policy-split-grant-integrity` (branched from `origin/main` @ `cc5251632405370d48222705a15e3dd26a6d7b82`; kept separate from PR #27)  
**PR Status:** [PR #28](https://github.com/BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service/pull/28) (`OPEN`, `MERGEABLE`; Phase 26 remediation prepared locally pending Kavy's renewed push authorization).

---

## 1. Summary of Security Changes

1. **TANTRA Policy Split (`auth/sarathi_registry.py`, `auth/dependencies.py`):**
   - Removed `masterdb.tantra.read@v1` from `POLICY_OPERATION_MAP` and all route bindings.
   - Added `masterdb.tantra.access.request@v1` (`operation="tantra:access:request"`, `is_write=True`, `confirmed=False`).
   - Added `masterdb.tantra.retrieve@v1` (`operation="tantra:retrieve"`, `is_write=False`, `confirmed=False`).
   - Mapped `POST /tantra/access/request`, `POST /access/request`, and `POST /capabilities/access/request` exclusively to `masterdb.tantra.access.request@v1`.
   - Mapped `POST /tantra/capabilities/{id}/retrieve` exclusively to `masterdb.tantra.retrieve@v1` (non-TANTRA `POST /capabilities/{id}/retrieve` alias removed per Hemanth's Phase 26 review and returns `403 DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE`).
   - Preserved `masterdb.read@v1` on `GET /production/health` and `GET /tantra/capabilities`.
   - Kept `GET /access/{request_id}` and `DELETE /access/{request_id}` unmapped (`403 DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE`) for Sarathi callers.
   - Preserved RS256 backward compatibility and write-decision replay protection on grant creation.
2. **Contract Endpoint Fix (`services/capability_registry_service.py`):**
   - Updated `CapabilityContract.access_endpoint` to `/tantra/capabilities/{capability.capability_id}/retrieve`.
3. **Atomic Duplicate `request_id` Protection (`services/artifact_store.py`, `services/sql_artifact_store.py`, `services/capability_registry_service.py`, `main.py`):**
   - Added `ArtifactStore.create_if_absent()` using atomic `os.open(..., os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)`.
   - Added `SqlArtifactStore.create_if_absent()` catching primary-key `IntegrityError` atomically at commit time.
   - Added `DuplicateAccessRequestError` (mapped to HTTP `409` in `main.py`) and `threading.Lock` synchronization in `CapabilityRegistryService.request_access()`.
   - Rejects any previously stored `request_id` (active, expired, or revoked) and cross-caller overwrite attempts with HTTP `409`, leaving the original grant unchanged.
4. **Local Integration Identity Alignment:**
   - Updated all proposed TANTRA Execution caller identities to `bhiv.tantra.execution.test.v1` and documented `AUTH_ENTITLED_APPS_BHIV_TANTRA_EXECUTION_TEST_V1=TANTRA` (pending Kavy's confirmation).

---

## 2. Verification Results & Pre-PR Audit Evidence

- **Focused Security & Concurrency Suite (`tests/test_phase23_tantra_policy_split_and_grant_integrity.py` + `tests/test_phase14_security_hardening.py`):** **10 passed, 0 failed** (`7.06s`).
- **Complete `pytest` Regression Suite (no exclusions):** **1,221 passed, 8 skipped, 0 failed** (`732.59s` / `0:12:12`).
- **Collection & Baseline Comparison vs. `origin/main` (`cc52516`) under Identical Sandbox Conditions:**
  - `fix/tantra-policy-split-grant-integrity`: **1,229 collected** (`1,221 passed, 8 skipped`).
  - `origin/main`: **1,225 collected** (`+4` new Phase 23 tests; `0` security or concurrency tests skipped).
  - **Exact 8 Skipped Tests (identical on `origin/main` and this branch):**
    - **7** in `tests/test_cicd_deployment_governance.py` (`4` at line `201`, `1` at `212`, `1` at `225`, `1` at `237`): `MSYS2 bash cannot initialize \BaseNamedObjects inside restricted sandbox`.
    - **1** in `tests/test_production_verify_auth.py` (line `331`): `.env.dev not present`.
- **Concurrent Independent-Instance Grant Integrity (Filesystem + PostgreSQL 17.6):**
  - **Filesystem `ArtifactStore` (`O_CREAT | O_EXCL`, 2 independent `CapabilityRegistryService` instances, 8 concurrent workers):** **1** winner, **7** atomic `DuplicateAccessRequestError` rejections, cross-caller overwrite rejected, original grant preserved.
  - **PostgreSQL 17.6 `SqlArtifactStore` (`artifact_records_pkey` unique constraint, 2 independent `CapabilityRegistryService` instances on `127.0.0.1:5433/masterdb_tantra_local`, 8 concurrent workers):** **1** winner, **7** atomic `DuplicateAccessRequestError` rejections, cross-caller overwrite rejected, original grant preserved.
- **Policy Split & Fail-Closed Confirmation:** `masterdb.tantra.read@v1` is absent from `POLICY_OPERATION_MAP` and denied on all routes; `masterdb.tantra.access.request@v1` (`confirmed: False`) and `masterdb.tantra.retrieve@v1` (`confirmed: False`) remain fail-closed.
- **Compile & Diff Hygiene:** `python -m compileall -q` and `git diff --check` passed (`exit 0`); `flake8` reported zero issues on `auth/sarathi_registry.py`, `services/sql_artifact_store.py`, `tests/test_phase23_tantra_policy_split_and_grant_integrity.py`, `tests/test_phase14_security_hardening.py`, and all newly added lines.

---

## 3. Prepared Independent PR Draft (Hold Until Kavy Authorizes)

- **Target Branch:** `main`
- **Source Branch:** `fix/tantra-policy-split-grant-integrity`
- **Title:** `fix(auth,tantra): split TANTRA policies and enforce atomic grant request_id uniqueness`
- **Governance:** Both new policies remain `confirmed: False`, no callers were registered, RS256 compatibility is preserved, PR #27 (`fix/package-registry-created-at`) remains separate, and no live EdDSA integration success is claimed.
