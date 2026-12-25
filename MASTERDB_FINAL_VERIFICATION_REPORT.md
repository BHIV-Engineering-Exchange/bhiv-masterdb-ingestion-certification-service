# MasterDB Final Consolidated Verification Report

**Date:** 2026-12-22  
**Production URL:** `https://kosha.blackholeinfiverse.com`  
**Approved Database Decision (Kavy):** Retain internal PostgreSQL at `postgres:5432/masterdb` (API-only exposure).  
**Overall Verdict:** **`PARTIAL`** *(no production changes, restarts, deployments, policy activations, secret exposures, or pushes performed).*

---

## 1. Consolidated Status Matrix (`PASS` / `FAIL` / `BLOCKED` / `NOT TESTED`)

| Check | Status | Exact Evidence |
|---|---|---|
| **Production Smoke Test (8 read-only `GET` checks)** | **PASS** | `2026-12-22T03:56:43Z–44Z`: `/health` `200`, `/ready` `200` (`bcaes_registry`, `canonical_repository`, `persistence`, `vajra_db` = `"ok"`), `/docs` `200`, `/openapi.json` `200` (v`1.3.0`, `228` paths); unauthenticated `/production/health`, `/tantra/capabilities`, `/vajra/users`, `/capabilities` all `401` (`MASTERDB_POST_DEPLOYMENT_SMOKE_TEST_REPORT.md`). |
| **`env_(7)` Duplicate Cleanup & Consistency** | **PASS** | `22` unique keys, **`0` duplicates**, `0` syntax anomalies; `MASTERDB_DATABASE_URL` points to `postgres:5432/masterdb`; `user_match=True`, `db_match=True`, `password_match=True` (`len=25`); RS256, `AUTH_ISSUER=tantra-sarathi`, `AUTH_JWT_AUDIENCE=masterdb`, `MDU_BASE_URL=https://parakosha.blackholeinfiverse.com`, `AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA`, and fail-closed policies (`confirmed: False`) preserved. |
| **Local PostgreSQL 17.6 Connectivity** | **PASS** | Isolated disposable PG `17.6` (`127.0.0.1:5439`, DB `masterdb`); `SqlArtifactStore.ping()` succeeded (cleaned up after run). |
| **Persistence (App & DB Restart)** | **PASS** | Record survived both store recreation and `pg_ctl restart -m fast` with data directory preserved. |
| **CRUD, Transaction Rollback & PK Constraint** | **PASS** | `CREATE`, `READ`, `UPDATE`, `DELETE`, SQL `ROLLBACK`, and `artifact_records_pkey` `UniqueViolation` all passed. |
| **Multi-Instance Access & 8-Worker `create_if_absent`** | **PASS** | Write via Instance A read via Instance B passed; 8-worker `create_if_absent` race produced **`1` winner, `7` rejected**. |
| **MasterDB Regression Suite (`pytest`, `fb96316`)** | **FAIL (`33 passed, 1 failed, 0 skipped`)** | `tests/test_phase23_tantra_policy_split_and_grant_integrity.py`, `tests/test_phase14_security_hardening.py`, `tests/test_persistence_security.py` (`65.09s`, `1` warning). **1 real failure reproduced:** `test_atomic_eight_worker_postgresql_concurrency`. |
| **`deploy-production.yml:136-140` Duplicate Risk** | **FAIL (Config Risk Flagged)** | Workflow appends `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and URL-encoded `MASTERDB_DATABASE_URL` to `.env` on every deploy — re-introducing duplicates if `MASTERDB_ENV_FILE` also defines them. Also `url_matches_deploy_template=False` in `env_(7)` and `POSTGRES_PASSWORD` length changed `27` (`env_(6)`) -> `25` (`env_(7)`). |
| **Docker `postgres` Bridge DNS Resolution** | **NOT TESTED** | Docker Desktop Linux Engine (`//./pipe/dockerDesktopLinuxEngine`) is stopped on this Windows host; PG 17.6 was tested over `127.0.0.1:5439`. |
| **Deployed Commit SHA, Image Digest & Live VM DB Identity** | **BLOCKED** | Not exposed by public endpoints (`/openapi.json` shows API version `1.3.0` only); awaiting Rayyan/Alay confirmation. |

---

## 2. Root-Cause Analysis: Concurrent `audit_records` PK Collision (No Fix Applied)

- **Failing Test:** `tests/test_phase23_tantra_policy_split_and_grant_integrity.py::test_atomic_eight_worker_postgresql_concurrency`
- **Exception:** `sqlalchemy.exc.IntegrityError: (psycopg2.errors.UniqueViolation) duplicate key value violates unique constraint "artifact_records_pkey"` (`Key (store_name, key)=(audit_records, audit_entry_00000141) already exists`).
- **Root Cause (`services/crypto_audit_emitter.py:293-305` -> `services/sql_artifact_store.py:105-115`):**
  - `self._lock` synchronizes threads inside **one** `CryptoAuditEmitter` instance only.
  - `idx = len(self._chain)` derives `entry_key = f"audit_entry_{idx:08d}"` from **in-memory** state.
  - Under concurrent writes from separate instances sharing PostgreSQL `artifact_records`, both instances compute the same `idx` (e.g., `141`), both execute `session.get(...)` returning `None`, and both `INSERT` the same primary key.
- **Recommended Fix (For Separate Reviewed PR):** Serialize audit-chain index assignment with a PostgreSQL transaction-scoped advisory lock (`pg_advisory_xact_lock`) or migrate `audit_records` to a dedicated SQL table with a database-managed sequence (`BIGSERIAL`/`IDENTITY`) + conflict retry.

---

## 3. Sanitized Request for Rayyan / Alay

> Hi Rayyan / Alay — Read-only production smoke checks passed **8/8** on `https://kosha.blackholeinfiverse.com` (`2026-12-22T03:56:43Z–44Z`). To close the final evidence gaps (without printing any secrets or connection strings), please confirm:
> 1. **Deployed Commit SHA & Image Digest** currently running in `masterdb-api` (public `/openapi.json` only shows API version `1.3.0`).
> 2. **Live Database Identity** from inside `masterdb-api` (`host`, `port`, `current_database()`, `inet_server_addr()`, `inet_server_port()`, PostgreSQL `version`).
> 3. **`env_(7)` / `deploy-production.yml:136-140` Cleanup:** Confirm whether `POSTGRES_PASSWORD` length change (`env_(6)` `len=27` -> `env_(7)` `len=25`) was intentional, and confirm whether `POSTGRES_*` + `MASTERDB_DATABASE_URL` should be omitted from `MASTERDB_ENV_FILE` so `deploy-production.yml:140` does not append duplicate entries.

---

## 4. Short Completion Summary for Kavy & Rayyan

- **Working & Verified:** Production smoke test **8/8 PASS**; `env_(7)` has **`0` duplicates** (`22` unique keys, approved `MDU_BASE_URL`, `AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA`, internal `postgres:5432/masterdb`, RS256 preserved, TANTRA policies still `confirmed: False`); local PostgreSQL 17.6 connectivity, restart persistence, CRUD/TX, and `create_if_absent` 8-worker concurrency (`1` winner / `7` rejected) all **PASS**.
- **Remaining Before Full Sign-Off:** Fix the reproduced cross-instance `audit_records` PK collision (`crypto_audit_emitter.py:293-305`) in a separate reviewed PR, resolve the `deploy-production.yml:136-140` duplicate-append / `POSTGRES_PASSWORD` length note, and confirm deployed commit SHA, image digest, and live VM DB identity.
