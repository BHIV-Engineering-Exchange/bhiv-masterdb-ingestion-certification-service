# VAJRA–TANTRA & Sarathi v1.5 EdDSA Progress and Next Steps Report

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Worktree / Branch:** `masterdb-main-wt` (`feat/vajra-sarathi-eddsa-auth`, branched from `origin/main` @ `2065d70`)  
**Date:** 2026-12-15  

---

## 1. Phase 9 Summary & Completion Percentage

- **Estimated Completion:** **~95% Code & Isolated Security Verification Complete**
  - **Governance Authorization Remediation:** 100% complete (`governance/security/middleware.py`, `api/governance.py`, `tests/governance/*`).
  - **Sarathi v1.5 EdDSA Auth, Persistent Replay Protection & Caller Registry:** 100% complete (`auth/service.py`, `auth/sarathi_replay.py`, `auth/sarathi_registry.py`, `security/public_key.py`, `security/middleware.py`, `auth/dependencies.py`). Unconfirmed policy references in `POLICY_OPERATION_MAP` fail closed by default (`allow_unconfirmed_policies=False`).
  - **VAJRA User vs. Service Identity Separation:** 100% complete (`api/vajra.py`).
  - **Configuration, Migration & Review Package:** 100% complete (`.env.example`, `.env.dev.example`, `services/startup_config.py`, `VAJRA_SARATHI_EDDSA_REVIEW_PACKAGE.md`).
  - **Live Sarathi v1.5 & Shared PostgreSQL Replay Verification:** **Pending** Hemanth's v1.5 deployment confirmation, official pinned public keys, registered caller details, and a live Staging/Dev PostgreSQL instance.

---

## 2. Actual Test & Verification Results (Observed)

1. **Full Pytest Suite (no exclusions):**
   ```powershell
   python -m pytest --tb=short -q
   ```
   - **Result:** **1,145 passed, 1 skipped, 0 failed** in `506.39s` (`0:08:26`), **6 warnings** (FastAPI `HTTP_422_UNPROCESSABLE_ENTITY` deprecation and `Duplicate Operation ID create_backup_admin_backup_get`).
   - **Skipped Test (1):** `tests/test_production_verify_auth.py:331` (`pytest.skip(".env.dev not present")`).
   - **Earlier Transient Windows `registry_store` Failures:** `test_d2_authoritative_actor_metadata_populated_across_workers` and `test_production_startup_fails_closed_with_ephemeral_sqlite` both passed cleanly on unchanged `origin/main` (`2065d70`) and in the clean full-suite run above (`1,145 passed`).
2. **Sarathi v1.5 EdDSA Security Suite (`tests/test_sarathi_eddsa_v15_security.py`):**
   - **9 passed, 0 failed** (`4.68s`).
3. **Code Quality & Hygiene:**
   - `flake8 --max-line-length=120` on `auth/sarathi_registry.py`, `auth/sarathi_replay.py`, `tests/test_sarathi_eddsa_v15_security.py`, `auth/models.py`, `security/middleware.py`: **exited `0`**.
   - `python -m compileall -q auth api governance security services tests main.py`: **exited `0`**.
   - `git diff --check`: **exited `0`**.
   - Secret scan on modified/added files: **0 matches**.
   - `pip check`: reports pre-existing environment package mismatches unrelated to MasterDB auth changes (`agentops`, `google-ai-generativelanguage`, `gtts`, `kubernetes`, `langchain-classic`, `langgraph-prebuilt`, `litellm`, `mistralai`, `opentelemetry-exporter-jaeger-proto-grpc`, `pandas-ta`, `pinecone-plugin-assistant`, `pytest-httpx`).

---

## 3. Remaining External Blockers

1. **Hemanth (Sarathi):** Confirm Sarathi v1.5 deployment, supply official pinned Ed25519 `kid -> x` public keys and registered `sarathi:evaluator_id` caller entries, and confirm the 8 unconfirmed `POLICY_OPERATION_MAP` entries in `auth/sarathi_registry.py`.
2. **Alay / Prakash (DevOps):** Provision pinned keys, caller registry, and shared PostgreSQL (`MASTERDB_DATABASE_URL`) in Staging/Dev to verify shared PostgreSQL replay and run live Sarathi v1.5 E2E.
3. **Kavy (Head of MasterDB):** Final PR review and merge approval for `feat/vajra-sarathi-eddsa-auth` (governance remediation is isolated in its own commit for expedited hotfix if needed).
