# MasterDB Internal PostgreSQL Verification Report

**Date:** 2026-12-22  
**Owner Decision (Kavy):** Retain internal PostgreSQL at `postgres:5432/masterdb`; do not create/migrate to external PostgreSQL; MasterDB exposes data via authenticated APIs only.  
**Final Verdict:** **`PARTIAL`** *(connectivity, persistence, CRUD/TX, and `SqlArtifactStore` multi-instance concurrency passed on real PostgreSQL 17.6; **1 real concurrent audit-write failure** found in `pytest`, Docker `postgres` DNS untested because Docker Desktop engine is stopped, and `env_(7)` password-encoding/duplication notes remain open for Alay).*

---

## 1. Phase Summary

| Phase | Result | Evidence |
|---|---|---|
| **Phase 1 — Environment Verification (`env_(7)`)** | **PASS (with notes)** | `22` unique keys, **`0` duplicate keys**, `0` syntax anomalies; `MASTERDB_DATABASE_URL` points to `postgres:5432/masterdb`; `user_match=True`, `db_match=True`, `password_match=True` (`len=25`); RS256/issuer/audience/entitlements/fail-closed policies preserved. *(See `MASTERDB_ENV_FINAL_REVIEW.md` for `len=27 -> 25` password change and `deploy-production.yml:140` append-duplicate risk.)* |
| **Phase 2 — Database Connectivity** | **PASS (local TCP)** | Real isolated **PostgreSQL 17.6** (`127.0.0.1:5439`, DB `masterdb`, disposable credentials) connected cleanly and passed `SqlArtifactStore.ping()`. *Docker hostname `postgres` DNS was **not** tested because Docker Desktop Linux Engine (`//./pipe/dockerDesktopLinuxEngine`) is stopped on this host.* |
| **Phase 3 — Persistence** | **PASS** | Record persisted across **application store recreation** AND **real PostgreSQL 17.6 restart (`pg_ctl restart -m fast`, data directory preserved)**; test records and disposable cluster cleanly removed afterward. |
| **Phase 4 — CRUD, TX & Constraints** | **PASS** | `CREATE`, `READ`, `UPDATE`, `DELETE`, SQL `BEGIN`/`ROLLBACK`, and `artifact_records_pkey` `UniqueViolation` enforcement all **PASS**. |
| **Phase 5 — Multi-Instance Access** | **PASS** | Two separate `SqlArtifactStore` instances (A & B) shared the same PostgreSQL 17.6 DB: write via A, read via B **PASS**; **8-worker concurrent `create_if_absent`** produced **`1` winner, `7` rejected** (`0` inconsistencies). |
| **Phase 6 — Regression (`pytest`)** | **FAIL (`1 failed, 33 passed, 0 skipped`)** | `test_atomic_eight_worker_postgresql_concurrency` failed with a **real** `IntegrityError` (`UniqueViolation` on `(store_name, key)=(audit_records, audit_entry_00000141)`) in `services/crypto_audit_emitter.py:304` -> `services/sql_artifact_store.py:115`. |

---

## 2. Unverified Items & Blockers Before Production Approval

1. **Real Concurrent Audit-Write Bug (`services/crypto_audit_emitter.py:304` / `services/sql_artifact_store.py:115`):** Under 8-worker concurrent requests sharing PostgreSQL 17.6, `audit_entry_00000141` collided on `artifact_records_pkey`. Fix requires a separate reviewed PR (no code modified in this pass).
2. **Docker Network `postgres` DNS Resolution:** Not tested locally because Docker Desktop Linux Engine is not running on this Windows host; verify on a Docker host or staging VM.
3. **`env_(7)` Password Change & `deploy-production.yml:140`:** Confirm `POSTGRES_PASSWORD` change (`env_(6)` `len=27` -> `env_(7)` `len=25`) with Alay, align URL-encoding (`url_matches_deploy_template=False`), and ensure `deploy-production.yml:140` does not append a duplicate `MASTERDB_DATABASE_URL` when `MASTERDB_ENV_FILE` already defines it.
