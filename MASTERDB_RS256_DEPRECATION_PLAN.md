# MasterDB RS256 Deprecation & Migration Plan

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Date:** 2026-12-17  
**Target State:** Production authentication via Sarathi v1.5 `EdDSA` (`Ed25519`) only (`JWT_ALGORITHM=EdDSA`), with legacy RS256 retired.

> **Policy Note:** No arbitrary calendar retirement date is set here. RS256 retirement occurs **only** after all dependent consumers complete migration sign-off and Kavy explicitly approves Stage 2 cutover.

---

## Milestone-Based Migration Plan

| Milestone | Description | Exit Criteria | Owner(s) |
| --- | --- | --- | --- |
| **M1: Complete RS256 Security Hardening** | Close remaining RS256 & VAJRA gaps on PR #25 (including **HIGH** privileged-role case-normalization bypass e.g. `FOREST_OFFICER` in `auth/service.py` & `security/middleware.py`, and **HIGH** `MASTERDB_ENV` detection in `api/vajra.py:88`), after coordinating with Hemanth and synchronizing latest commits. | All unit/integration/regression tests pass; `AUTH_SARATHI_*` & RS256 hardening verified. | Hariom / MasterDB Engineering |
| **M2: Identify Dependent Services & Authorized RS256 Consumers** | Inventory every service/consumer currently presenting `tantra-sarathi` / `masterdb` RS256 tokens (e.g., TANTRA Core, TANTRA Execution, BCAES/MDU consumers, internal ops scripts). | Complete consumer inventory with owner sign-off; zero unknown RS256 callers. | Kavy / TANTRA & Ecosystem Leads |
| **M3: Register Authorized Callers with Sarathi** | Each dependent service generates its Ed25519 decision/request keypairs and API key SHA-256 hash, registers with Hemanth (`aud=masterdb`), and receives its `evaluator_id`, `key_id`, and `X-Sarathi-Issuer-Id`. | All dependent callers active in Sarathi and configured in MasterDB `AUTH_SARATHI_CALLERS_JSON`. | Hemanth (Sarathi) + Consumer Owners + Alay |
| **M4: EdDSA Staging Integration & E2E Verification** | Every dependent service completes staging integration using `tantra.decision.v1` + `X-Sarathi-*` signing against MasterDB Staging (`JWT_ALGORITHM=RS256,EdDSA` dual-stack, NTP active). | 100% of dependent services pass live Sarathi → MasterDB staging E2E. | Consumer Teams + MasterDB + Hemanth |
| **M5: Consumer Migration Sign-Off** | Written confirmation from every dependent service owner that RS256 token issuance/usage is decommissioned in their service. | Signed off by all consumer owners and Kavy. | Consumer Leads + Kavy |
| **M6: Authorized Production Migration & Monitoring** | Deploy consumers on EdDSA in production while monitoring MasterDB auth logs (`SECURITY_DECISION`) to confirm zero legitimate RS256 traffic remains. | Sustained zero legitimate RS256 requests in production logs. | Alay (DevOps) + Kavy |
| **M7: Retire RS256** | **Only after M1–M6 complete and Kavy explicitly approves:** set `JWT_ALGORITHM=EdDSA` in production, remove `AUTH_JWT_PUBLIC_KEY*` and `AUTH_ISSUER=tantra-sarathi`, and verify `/ready` & EdDSA health. | Production rejects RS256 (`RS256 algorithm is disabled by JWT_ALGORITHM configuration.`). | Kavy (Approval) + Alay (Execution) |

---

## Remaining RS256 / VAJRA Gaps Tracked for PR #25 (Pre-M1 Completion)

1. **HIGH — Privileged Role Case-Normalization Bypass (`FOREST_OFFICER` / `ADMIN`):**
   - **Location:** `auth/models.py:11-12` (`ADMIN_ROLES` contains `"ADMIN"`, `OPERATOR_ROLES` contains `"FOREST_OFFICER"`), `auth/service.py:828-830`, `security/middleware.py:222-227`.
   - **Impact:** `auth/service.py` and `security/middleware.py` lowercase token roles (`{r.strip().lower() ...}`) before intersecting with `ADMIN_ROLES | OPERATOR_ROLES`, so uppercase `"FOREST_OFFICER"` / `"ADMIN"` entries in those sets never match; meanwhile `auth/dependencies.py:244` and `api/vajra.py:95` perform case-sensitive intersection (`set(identity.roles) & (ADMIN_ROLES | OPERATOR_ROLES)`), allowing a legacy RS256 token with `"FOREST_OFFICER"` or `"ADMIN"` to bypass the production block and gain operator/admin access.
   - **Remediation:** Normalize both sides to lowercase (`{r.strip().lower() for r in (ADMIN_ROLES | OPERATOR_ROLES | ...)}`) in `auth/service.py` and `security/middleware.py`, and normalize role checks in `auth/dependencies.py` and `api/vajra.py`.
2. **HIGH — VAJRA Production Environment Detection Ignoring `MASTERDB_ENV`:**
   - **Location:** `api/vajra.py:88` (`env_mode = (os.environ.get("ENVIRONMENT") or os.environ.get("APP_ENV") or "").strip().lower()`).
   - **Impact:** When `MASTERDB_ENV=production` is set without `ENVIRONMENT` or `APP_ENV`, `_is_admin_or_operator()` treats the environment as non-production and continues to honour `AUTH_ADMIN_ACTORS` (`admin,bhiv-admin,ops,kavy`).
   - **Remediation:** Use `is_production_env()` from `services/vajra/schema.py` (which checks `ENVIRONMENT`, `APP_ENV`, and `MASTERDB_ENV` consistently) in `api/vajra.py:88`.
