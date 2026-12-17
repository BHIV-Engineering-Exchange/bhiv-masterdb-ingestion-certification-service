# TANTRA HTTPS Staging Environment Implementation Plan

**Date:** 2026-12-17  
**Target Baseline:** PR #25 (`feat/vajra-sarathi-eddsa-auth`, commit `24d3ee5` + docs)  
**Scope:** Milestone M4 staging validation for TANTRA Core, TANTRA Execution, and Python MasterDB Helper without impacting production.

---

## 1. Staging Infrastructure & Isolation

1. **HTTPS Ingress:** Terminate TLS (`https://staging-masterdb...`) in front of staging MasterDB (`uvicorn main:app` on private port `8000`) with valid staging TLS certificates.
2. **Isolated PostgreSQL & Storage:**
   - Dedicated staging PostgreSQL 16/17 database (`MASTERDB_DATABASE_URL=postgresql://...`) — never shared with production.
   - Dedicated `MASTERDB_STORAGE_DIR` containing isolated synthetic/test capability & dataset fixtures only.
3. **Host NTP Synchronization:**
   - Enforce `chrony` / `systemd-timesyncd` active (`<1s` skew against `https://sarathi.blackholeinfiverse.com` UTC) so EdDSA tokens (`iat` / `exp`, 5s leeway) never require client skew waits.

---

## 2. Authentication, Caller Registration & Policy Configuration

1. **Dual-Stack Auth During Migration:** `ENVIRONMENT=production` (or `MASTERDB_ENV=production`), `JWT_ALGORITHM=RS256,EdDSA`, `AUTH_SARATHI_ENABLED=true`, `AUTH_SARATHI_ISSUER=https://sarathi.bhiv.internal/authority`, `AUTH_SARATHI_AUDIENCE=masterdb`.
2. **Official Sarathi Pinned Keys:** Configure `AUTH_SARATHI_PINNED_KEYS` with Sarathi's official Ed25519 public key (`kid -> base64url(x)`).
3. **Separate Staging Caller Credentials:**
   - TANTRA staging callers register **separate staging Ed25519 decision/request keypairs and API key hashes** with Hemanth (`aud=masterdb`).
   - Do **not** reuse the suspended `bhiv.masterdb.e2e_client.test.v1` test caller or any production signing keys.
4. **Explicit Caller Allowlist (`AUTH_SARATHI_CALLERS_JSON`):**
   - Every staging caller entry **must** configure both `allowed_policies` and `allowed_operations` (e.g., `"allowed_policies": ["masterdb.read@v1"]`, `"allowed_operations": ["masterdb:read"]`), non-privileged `roles` (e.g., `["ecosystem-reader"]`), and `entitlements: ["TANTRA"]`.
   - Keep all 8 unconfirmed policies `confirmed: False` unless explicitly authorized for staging/production cutover.

---

## 3. Exit Criteria (Milestone M4)

- TANTRA Core, TANTRA Execution, and Python MasterDB Helper complete live HTTPS `Sarathi -> Staging MasterDB` E2E verification with fresh per-request `trace_id`, `X-Sarathi-Execution-ID`, and single-use `jti` (zero token reuse).
- Ranjit confirms production versions of TANTRA Core, TANTRA Execution, and Python MasterDB Helper match the verified M4 migration contract before M5 sign-off.
