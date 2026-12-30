# CMO–MasterDB Sarathi EdDSA Full Regression Report

**Date (UTC):** 2026-12-30

---

## 1. CMO Regression (`bhiv-cmo-eddsa` @ `bc816667c87fd4048f63dcbee8db55e0b3688e8d`)

- **Compilation (`python -m compileall -q src tests`):** Exit `0`
- **Full Pytest (`python -m pytest -q --tb=short`):** **287 passed, 0 failed in 56.79s**
  - Baseline before changes: `283 passed`
  - Added tests: `4` new security tests in `tests/security/test_sarathi_outbound_eddsa_security.py`
  - All `287/287` passed with zero regressions and zero weakened assertions.

---

## 2. MasterDB Regression (`bhiv-masterdb-eddsa` @ `de2b4190d93c142682cfcd2045a45ff6f39a1f33`)

- **Compilation (`python -m compileall -q auth api security services tests`):** Exit `0`
- **Full Pytest (`python -m pytest -q --tb=short`):** **1362 passed, 22 skipped, 2 failed in 556.26s (0:09:16)**
  - **New & Sarathi Security Suites:** `14/14 passed` (`tests/test_cmo_sarathi_eddsa_security.py` + `tests/test_sarathi_eddsa_v15_security.py`).
  - **Analysis of the 2 Windows Failures (Proved Pre-Existing & Windows-Only):**
    1. `tests/test_cicd_deployment_governance.py::TestUnifiedGovernance::test_push_deploy_works_without_reviewer_approval`
    2. `tests/test_cicd_deployment_governance.py::TestUnifiedGovernance::test_ssh_configuration_without_known_hosts_secret`
    - **Independent Reproduction on Clean `origin/main` (`1407b39`) on Windows:** Identical `2 failed, 5 passed, 18 skipped`.
    - **Feature Branch (`de2b419`) on Windows:** Identical `2 failed, 5 passed, 18 skipped`.
    - **Linux Container Verification (`python:3.11-slim`, `Python 3.11.18`, `--noconftest`):** **24 passed, 1 skipped, 0 failed** (`test_push_deploy_works_without_reviewer_approval` PASSED, all 18 `TestVMDeployment` tests PASSED, `test_ssh_configuration_without_known_hosts_secret` SKIPPED).
    - Neither `.github/workflows/cicd.yml` nor `tests/test_cicd_deployment_governance.py` was modified by this branch.

---

## 3. Git Diff & Clean Working Tree Validation

- `git diff --check` in `bhiv-masterdb-eddsa`: Exit `0`
- `git diff --check` in `bhiv-cmo-eddsa`: Exit `0`
- `git status --short` in both `bhiv-masterdb-eddsa` and `bhiv-cmo-eddsa`: **empty (clean working trees)**.
