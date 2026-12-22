# MasterDB Post-Deployment Production Smoke Test Report

**Date / Execution Window (UTC):** `2026-12-22T03:56:43Z` – `2026-12-22T03:56:44Z`  
**Target Production URL:** `https://kosha.blackholeinfiverse.com`  
**Mode:** Strictly read-only unauthenticated `GET` requests only (zero credentials, zero mutations, zero config/policy changes).  
**Smoke Test Verdict:** **`PASS`** *(for read-only availability, readiness, schema exposure, and unauthenticated fail-closed rejection; exact deployed commit SHA and runtime DB persistence/CRUD/multi-instance behavior are **not** inferred from this test).*

---

## 1. Observed Read-Only Check Results

| UTC Timestamp | Method & Endpoint | HTTP Status | Latency | Sanitized Response | Result |
|---|---|---:|---:|---|---|
| `2026-12-22T03:56:43Z` | `GET /health` | `200` | `226.9 ms` | `{"status": "ok"}` | **PASS** |
| `2026-12-22T03:56:43Z` | `GET /ready` | `200` | `118.9 ms` | `{"status": "ok", "checks": {"bcaes_registry": "ok", "canonical_repository": "ok", "persistence": "ok", "vajra_db": "ok"}}` | **PASS** |
| `2026-12-22T03:56:43Z` | `GET /docs` | `200` | `117.5 ms` | Swagger UI HTML (`956` bytes, `contains_swagger=True`) | **PASS** |
| `2026-12-22T03:56:44Z` | `GET /openapi.json` | `200` | `212.5 ms` | `{"title": "MASTERDB Core Knowledge Platform", "version": "1.3.0", "openapi": "3.1.0", "path_count": 228}` | **PASS** |
| `2026-12-22T03:56:44Z` | `GET /production/health` | `401` | `113.5 ms` | `{"error": {"type": "auth_error", "message": "Missing bearer token.", "path": "/production/health"}}` | **PASS** |
| `2026-12-22T03:56:44Z` | `GET /tantra/capabilities` | `401` | `124.2 ms` | `{"error": {"type": "http_error", "message": "DENY:MISSING_IDENTITY", "path": "/tantra/capabilities"}}` | **PASS** |
| `2026-12-22T03:56:44Z` | `GET /vajra/users` | `401` | `122.9 ms` | `{"error": {"type": "http_error", "message": "DENY:MISSING_IDENTITY", "path": "/vajra/users"}}` | **PASS** |
| `2026-12-22T03:56:44Z` | `GET /capabilities` | `401` | `108.5 ms` | `{"error": {"type": "http_error", "message": "DENY:MISSING_IDENTITY", "path": "/capabilities"}}` | **PASS** |

---

## 2. Dependency & Version Observations

- **Readiness Dependency Checks (`/ready`):** Reports `bcaes_registry: "ok"`, `canonical_repository: "ok"`, `persistence: "ok"`, and `vajra_db: "ok"`. *(Note: `/ready` does not distinguish PostgreSQL hostname or database server identity.)*
- **Deployed Version / Commit:** `/openapi.json` reports API version `1.3.0` (`MASTERDB Core Knowledge Platform`, OpenAPI `3.1.0`, `228` paths). **Exact deployed git commit SHA is not exposed** on any safe public endpoint.

---

## 3. Limitations & Outstanding Checks (Not Inferred from Smoke Test)

1. **No Inference of Persistence, CRUD, or Multi-Instance Correctness:** `/ready` returning `200` confirms startup/readiness checks passed, **not** data durability across container restarts, CRUD integrity, or multi-instance concurrency in production.
2. **Deployed Commit SHA Confirmation (Rayyan / Alay):** Confirm exact deployed image digest / commit SHA directly from the VM or CI/CD deployment run.
3. **Prior Local Findings Still Open:** Concurrent `audit_records` PK collision (`services/crypto_audit_emitter.py:304` -> `services/sql_artifact_store.py:115`) found in local PostgreSQL 17.6 regression (`test_atomic_eight_worker_postgresql_concurrency`) and `env_(7)` `POSTGRES_PASSWORD` length change (`len=27 -> 25`) / `deploy-production.yml:140` duplicate-append risk remain open for follow-up.
## 4. Verified GitHub Actions Pipeline Evidence (Checked `2026-12-22`)

- **`origin/main` Commit SHA:** `fb96316f0cbcc157e7d8780dc75fd8bf49cca82c` (`Merge pull request #28 from BHIV-Engineering-Exchange/fix/tantra-policy-split-grant-integrity`).
- **Latest Successful Build & Image Publish Run (`MasterDB CI Build & Test`):**
  - **Run ID & URL:** [`50242856263`](https://github.com/BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service/actions/runs/50242856263)
  - **Head Commit SHA:** `fb96316f0cbcc157e7d8780dc75fd8bf49cca82c` (**matches `origin/main`**)
  - **Timestamps (UTC):** Created `2026-12-18T06:47:47Z`; completed `2026-12-19T06:04:04Z`
  - **Job 1 — `Test Application` (`155671619171`):** **`success`** (`2026-12-19T06:00:39Z` – `2026-12-19T06:02:28Z`)
  - **Job 2 — `Build and Push Docker Image (No Auto-Deploy)` (`155672208962`):** **`success`** (`2026-12-19T06:02:34Z` – `2026-12-19T06:04:04Z`)
  - **Published Image Tags:** `masterdb-ingestion-certification-service:fb96316` and `:latest`
  - **Published Immutable SHA256 Digest (manifest list):** `sha256:7ba19e752b10cea79859ecb2723d634b8087b90cea3baba95542051c53bc0812`
  - **Exported Manifest / Config Digests:** manifest `sha256:da6a80f0ced1f07ddad01eaf773be4f4c859e4d521775438180d317084110eb8`, config `sha256:e1d9e308815dcaa41437c86a11e585d43bfed874d12d80797e411233599b1b45`
- **Production Deployment Workflow (`deploy-production.yml`):** **`[]` (`0` runs recorded in GitHub Actions).**
- **Distinction (Pipeline Evidence vs. Running VM Identity):** Run `50242856263` verifies CI tests and Docker image build/push for `fb96316` (`No Auto-Deploy`), **not** an automated GitHub Actions production deployment or proof that the live VM container serving `https://kosha.blackholeinfiverse.com` is running digest `sha256:7ba19e752b10cea79859ecb2723d634b8087b90cea3baba95542051c53bc0812`. Independent VM `docker inspect` confirmation from **Rayyan / Alay** is still required.

