# MasterDB Final Deployment Readiness Report (Phase 13)

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Branch / PR:** `feat/vajra-sarathi-eddsa-auth` (`PR #23`, base `f9241b7`)  
**Date:** 2026-12-16  
**Overall Readiness:** **READY FOR PR #23 REVIEW, MERGE & STAGE 1 DUAL-STACK DEPLOYMENT** (pending Kavy's approval and Alay's Staging/Dev env secret provisioning)

---

## 1. Verified Configuration Contract (Matched Against Code)

| Setting | Code Location | Required Value / Format |
| --- | --- | --- |
| `ENVIRONMENT` | `auth/service.py` | `production` |
| `JWT_ALGORITHM` | `auth/service.py` | `RS256,EdDSA` (Stage 1 Dual-Stack) |
| `MASTERDB_DATABASE_URL` | `auth/sarathi_replay.py` | Shared PostgreSQL DSN (SQLite rejected in prod when Sarathi enabled) |
| `AUTH_SARATHI_ENABLED` | `auth/service.py:187` | `true` |
| `AUTH_SARATHI_ISSUER` | `auth/service.py:163` | `https://sarathi.bhiv.internal/authority` |
| `AUTH_SARATHI_AUDIENCE` | `auth/service.py:166` | `masterdb` |
| `AUTH_SARATHI_PINNED_KEYS` / `AUTH_SARATHI_PINNED_KEYS_PATH` | `auth/service.py:171,173` | Inline JSON `{"34c9360e7c217c451550d82a78a2321fbe219e4e8ca7abedbabd64428ec4b164":"-n20blueFa_FLURCtxozlATby0PqafpgQy7b4cR-V8I"}` (recommended inline because `/run/secrets/...` is not mounted in `docker-compose.yml`) |
| `AUTH_SARATHI_CALLERS_JSON` / `AUTH_SARATHI_CALLERS_PATH` | `auth/sarathi_registry.py:60,62` | Inline JSON caller table (`bhiv.masterdb.e2e_client.test.v1` with `masterdb.read@v1` only for E2E) |

---

## 2. Verification Summary

- **Live Sarathi v1.5 E2E (`https://sarathi.blackholeinfiverse.com`):** **13/13 checks PASSED** (12 live Sarathi EdDSA checks `T1a`–`T9` + 1 RS256 compatibility check `T10`), including `GET /production/health` (`200` → `401` replay), `GET /tantra/capabilities` (`200` → `401` same-instance & cross-instance replay), 8-thread concurrent PostgreSQL race (`[200, 401×7]`), `POST /vajra/permissions` policy mismatch (`403 DENY:POLICY_MISMATCH`, zero DB mutation), wrong audience (`403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED`), `DENY` decision (no token), duplicate decision (`409 ERR_TANTRA_REPLAY`), expired token (`401`), and post-restart replay persistence (`401`).
- **Complete Local Regression Suite (`pytest --tb=short -q`):** **1,191 passed, 1 skipped, 0 failed** (`511.87s`, 1 skip in `tests/test_production_verify_auth.py` when `.env.dev` is absent).
- **Phase 14 Security Hardening:** Implemented RS256 production hardening (Item A), `/production/*` route policy enforcement & non-consuming `/production/verify` (Item B), single-boundary write replay (Item C), VAJRA policy isolation across all 8 unconfirmed policies, proposed `masterdb.read@v1` narrowing (`GET /production/health` + `GET /tantra/capabilities` only, pending review), scheduled `purge_expired_jtis()`, and `ArtifactStore` / `request_id` path traversal hotfix (independent PR #24 `d6e431f`, `41 passed, 0 failed`).
- **Recommended Production Target:** Run production with `JWT_ALGORITHM=EdDSA` (Sarathi EdDSA only) and NTP enabled (`w32tm` / `chrony` within 5s of Sarathi UTC), retiring legacy RS256 once staging migration completes.
- **GitHub CI & Branch Protection Status:** No GitHub Actions check runs exist on PR #23 (`statusCheckRollup: []`, `check-runs: 0`) because `.github/workflows/cicd.yml` triggers only on `push` to `main` and `workflow_dispatch` (no `pull_request` trigger). `GET /repos/.../branches/main/protection` returned `404 Not Found`.
- **Policy Fail-Closed Verification (`auth/sarathi_registry.py`):** Confirmed `masterdb.read@v1` remains `confirmed: True` (`is_write: False`), and all 8 remaining policies (`masterdb.vajra.read@v1`, `masterdb.vajra.write@v1`, `masterdb.vajra.audit.read@v1`, `masterdb.vajra.audit.write@v1`, `masterdb.vajra.permissions.read@v1`, `masterdb.vajra.permissions.write@v1`, `masterdb.tantra.read@v1`, `masterdb.capabilities.read@v1`) remain `confirmed: False` and fail-closed.

---

## 3. Separated Governance & Approval Gates

1. **Implementation Approval (PR #23 Merge — Kavy):** Approves merging `feat/vajra-sarathi-eddsa-auth` into `main` (code, tests, and Phase 13 E2E/audit documentation; `masterdb.read@v1` only).
2. **Policy Activation Approval (Kavy + Hemanth):** Separate explicit approval required before flipping any of the 8 `confirmed: False` policies in `POLICY_OPERATION_MAP` (`auth/sarathi_registry.py`) to `confirmed: True` and registering matching caller policies.
3. **Production Deployment Approval (Kavy + Alay / DevOps):** Separate explicit approval required before deploying Stage 1 Dual-Stack (`JWT_ALGORITHM=RS256,EdDSA`, `AUTH_SARATHI_ENABLED=true`, inline `AUTH_SARATHI_PINNED_KEYS`, inline `AUTH_SARATHI_CALLERS_JSON`, shared PostgreSQL `MASTERDB_DATABASE_URL`) or scheduling Stage 2 RS256 retirement.

---

## 4. Remaining External Dependencies

1. **Alay / Prakash (DevOps):** Provision Staging/Dev env secrets per `MASTERDB_SARATHI_DEPLOYMENT_CHECKLIST.md` and schedule `SarathiReplayStore().purge_expired_jtis()`.
2. **TANTRA Team:** Implement `tantra.decision.v1` + `X-Sarathi-*` request signing, register TANTRA Core/Execution callers with Hemanth, and pass single-use `EdDSA` tokens to MasterDB.
3. **RS256 Token Blocker (for Kavya):** No authorized RSA signing-key custodian or RS256 token issuance procedure exists in Sarathi v1.5; RS256 remains Stage 1 legacy-compatible only.
