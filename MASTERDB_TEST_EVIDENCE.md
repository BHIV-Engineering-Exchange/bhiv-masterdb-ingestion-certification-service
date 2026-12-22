# MasterDB Internal PostgreSQL Test Evidence

**Date:** 2026-12-22  
**Test Environment:** Isolated disposable **PostgreSQL 17.6 on x86_64-windows** (`127.0.0.1:5439`, DB `masterdb`, disposable local credentials; cleaned up after run). No production database or credentials touched.

---

## 1. Connectivity, Persistence, CRUD & Multi-Instance (`run_pg17_internal_verify.py`)

```json
{
  "phase2_connectivity": {
    "status": "PASS",
    "database": "masterdb",
    "server_addr": "127.0.0.1",
    "server_port": 5439,
    "version": "PostgreSQL 17.6 on x86_64-windows",
    "note": "Docker hostname 'postgres' DNS not tested (Docker Desktop Linux Engine stopped on host); tested via 127.0.0.1:5439"
  },
  "phase4_crud_tx": {
    "status": "PASS",
    "create": "PASS",
    "read": "PASS",
    "update": "PASS",
    "delete": "PASS",
    "transaction_rollback": "PASS",
    "pk_unique_constraint": "PASS"
  },
  "phase3_persistence": {
    "status": "PASS",
    "after_app_restart": "PASS",
    "after_pg_restart_preserving_data_dir": "PASS",
    "cleanup_verified": "PASS"
  },
  "phase5_multi_instance": {
    "status": "PASS",
    "write_a_read_b": "PASS",
    "concurrent_8_workers_winners": 1,
    "concurrent_8_workers_rejected": 7
  }
}
```

---

## 2. Phase 6 — Regression Suite (`pytest`, `masterdb-sprint-wt` @ `fb96316`)

**Suites Executed:**
- `tests/test_phase23_tantra_policy_split_and_grant_integrity.py`
- `tests/test_phase14_security_hardening.py`
- `tests/test_persistence_security.py`

**Exact Counts:** **`33 passed, 1 failed, 0 skipped, 1 warning`** (`65.09s` / `0:01:05`, `PYTEST_RC=1`)

**Failing Test:**
- `tests/test_phase23_tantra_policy_split_and_grant_integrity.py::test_atomic_eight_worker_postgresql_concurrency`
  - **Exception:** `sqlalchemy.exc.IntegrityError: (psycopg2.errors.UniqueViolation) duplicate key value violates unique constraint "artifact_records_pkey"`
  - **Detail:** `Key (store_name, key)=(audit_records, audit_entry_00000141) already exists.`
  - **Location:** `services/crypto_audit_emitter.py:304` (`self._store.save(entry_key, record)`) -> `services/sql_artifact_store.py:115` (`session.commit()`).
