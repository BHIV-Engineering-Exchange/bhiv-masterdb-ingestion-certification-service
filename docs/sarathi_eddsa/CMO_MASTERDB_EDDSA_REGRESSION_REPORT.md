# CMO–MasterDB Sarathi EdDSA Regression Report

---

## 1. CMO (`bhiv-cmo-agent`) Full Regression & Security Suites

- **Full Regression Suite (`Set-Location bhiv-cmo-eddsa; python -m pytest tests -q --tb=short`):**
  - Result: **`295 passed in 80.13s (0:01:20)`** (Exit Code `0`).
- **Focused Sarathi Outbound, Vectors, HTTP & A1–A4 + Section C Suite (`python -m pytest tests/security/test_sarathi_outbound_eddsa_security.py -v --tb=short`):**
  - Result: **`12 passed in 10.72s`** (Exit Code `0`).
- **Isolated Negative-Mutation Proof (`PATCH` -> `POST` in temp workspace):**
  - Result: **`1 failed, 11 deselected in 4.86s`** (`AssertionError: assert 'POST' == 'PATCH'`, Exit Code `1`).

---

## 2. MasterDB (`bhiv-masterdb-ingestion-certification-service`) Full Regression, Linux Governance & PG16 E2E

- **Focused Sarathi EdDSA, Official Samples, A5, A6 & Section B/C Suite (`python -m pytest tests/test_cmo_sarathi_eddsa_security.py tests/test_sarathi_eddsa_v15_security.py -v --tb=short --show-capture=no`):**
  - Result: **`20 passed, 18 warnings in 18.27s`** (Exit Code `0`).
- **Full Regression Suite (Windows, from repo root `Set-Location bhiv-masterdb-eddsa; python -m pytest tests -q --tb=short`):**
  - Result: **`2 failed, 1368 passed, 22 skipped, 29 warnings in 1494.63s (0:24:54)`**.
  - The only 2 failures are the **2 pre-existing Windows-only Git-Bash governance failures** (`TestUnifiedGovernance::test_push_deploy_works_without_reviewer_approval` and `TestUnifiedGovernance::test_ssh_configuration_without_known_hosts_secret` in `tests/test_cicd_deployment_governance.py`).
- **Linux Deployment-Governance Verification (`docker run --rm -v ".../bhiv-masterdb-eddsa:/app" -w /app python:3.11-slim ... pytest tests/test_cicd_deployment_governance.py --noconftest -v --tb=short`):**
  - Result: **`25 passed, 5 subtests passed in 32.51s`** (Exit Code `0`).
- **Isolated Local Docker PostgreSQL 16 E2E (`run_pg16_e2e_latest.py` against `postgres:16-alpine` on `127.0.0.1:55438`):**
  - Result: **`PG16_SARATHI_EDDSA_E2E_8_OF_8_PASSED`** (Exit Code `0`; temporary container `pg16-e2e-rereview-2` removed).
  - *Execution scope note:* Executed in an isolated local Docker PostgreSQL 16 container using a local Sarathi stand-in (not GitHub Actions PostgreSQL CI and not hosted live Sarathi).

---

## 3. Compile, Documentation Parity & Secret-History Checks

- `python -m compileall -q`: Exit Code `0` in both repositories.
- Documentation parity across all 7 `docs/sarathi_eddsa/*.md` files in both repositories: **7/7 SHA-256 match**.
- Branch-history secret scan (`git log origin/main..HEAD -p` + pending diff): **`0` hits** in both repositories.
- All four proposed policies (`masterdb.cmo.workflows.read@v1`, `masterdb.cmo.workflows.write@v1`, `masterdb.pravah.events.write@v1`, `masterdb.pravah.ledger.read@v1`) verified **`confirmed: False`**.
