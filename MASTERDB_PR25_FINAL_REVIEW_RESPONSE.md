# MasterDB PR #25 Final Review Response & Integration Plan

**Prepared For:** Hemanth (Sarathi Authority) & Kavy (MasterDB Governance)  
**Date:** 2026-12-17  
**PR #25 (`feat/vajra-sarathi-eddsa-auth` -> `main`):** Commit `877344cbc82a6da08e817c6ea32b6063a9c65a5f`

---

## 1. Summary of Phase 17 Deliverables

1. **Earlier Run Investigation ([SARATHI_EARLIER_RUN_INVESTIGATION_REPORT.md](SARATHI_EARLIER_RUN_INVESTIGATION_REPORT.md) & [SARATHI_AUDIT_CORRELATION_REPORT.md](SARATHI_AUDIT_CORRELATION_REPORT.md)):**
   - Accounted for all **10 Sarathi calls** (`06:10:53Z`–`06:14:xxZ`, `task-873.log`) including all 7 positive-issuance `trace_id`s (`84bfc1cc...`, `503ee779...`, `f60989e4...`, `32efcfda...`, `3ec1a0ae...`, `078e3c8c...`, `559fc2fb...`).
   - Confirmed the run was repeated solely because the test harness `AUTH_SARATHI_CALLERS_JSON` omitted `"allowed_operations": ["masterdb:read"]` (causing 4 fail-closed `403 DENY:SARATHI_POLICY_DENIED` responses), after which the fixed re-run (`task-899`, `06:16:09Z`–`06:20:43Z`) passed **18/18**.
2. **RS256 Consumer Inventory ([MASTERDB_RS256_CONSUMER_INVENTORY.md](MASTERDB_RS256_CONSUMER_INVENTORY.md)):**
   - Identified `bhiv-cmo-agent-v111` (`MasterDBPersistenceAdapter`) as caching `_cached_service_token` / static `masterdb_bearer_token`, which will break under single-use RS256 JTI replay enforcement unless migrated to per-request Sarathi EdDSA tokens.
   - Documented that TANTRA Core, TANTRA Execution, and external Python MasterDB helper repos are outside the local workspace and require owner-led M2 audits.
3. **Operator Route Compatibility ([MASTERDB_OPERATOR_ROUTE_COMPATIBILITY_REPORT.md](MASTERDB_OPERATOR_ROUTE_COMPATIBILITY_REPORT.md)):**
   - Enumerated all **35** `require_admin_operator` routes (`30` in `main.py`, `3` in `api/pravah.py`, `2` in `api/vajra.py`) and mapped least-privilege future Sarathi policies.

---

## 2. PR #24 / PR #25 Conflict Resolution Plan (`services/artifact_store.py`)

Verified via `git diff origin/fix/artifactstore-path-traversal..HEAD -- services/artifact_store.py`:
- **Exact Conflict:** Line 7 of `services/artifact_store.py`:
  - **PR #24 (`d6e431f`):** `_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$")`
  - **PR #25 (`877344c`):** `_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")`
- **Resolution Rule:** When rebasing PR #25 onto `main` after PR #24 merges, **preserve PR #24's `_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$")** and re-run the full regression suite on PR #25.
- **Approved Merge Order:** **PR #26 (`fix/cicd-deployment-governance`) -> PR #24 (`fix/artifactstore-path-traversal`) -> rebase & revalidate PR #25 -> PR #25 (`feat/vajra-sarathi-eddsa-auth`)**.

---

## 3. Governance & External Blockers

- **RS256 Compatibility:** Preserved; no unconfirmed policies activated (`confirmed: False` on all 8); suspended test caller not reactivated.
- **External Blockers:** Repo admin `production` Environment setup (Kavy), VM NTP + live container rollback check (Alay), external TANTRA Core / Execution / Python helper M2 consumer audits (Kavy / Consumer Owners), and Hemanth's audit correlation sign-off.
