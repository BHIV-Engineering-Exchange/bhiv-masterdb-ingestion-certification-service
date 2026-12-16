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
- **Regression Suite Baseline:** `1,148 passed, 1 skipped, 0 failed` (no code changes were required during Phase 13 live E2E).

---

## 3. Remaining Approvals & External Dependencies

1. **Kavy (Head of MasterDB):** Review and merge `PR #23`; approve when to enable the 8 remaining `POLICY_OPERATION_MAP` entries (`confirmed: False` in `auth/sarathi_registry.py`) and set the Stage 2 RS256 retirement date.
2. **Alay / Prakash (DevOps):** Configure inline `AUTH_SARATHI_PINNED_KEYS`, `AUTH_SARATHI_CALLERS_JSON`, `AUTH_SARATHI_ENABLED=true`, `JWT_ALGORITHM=RS256,EdDSA`, and shared `MASTERDB_DATABASE_URL` in Staging/Dev; schedule `SarathiReplayStore().purge_expired_jtis()`.
3. **TANTRA Team:** Implement `tantra.decision.v1` + `X-Sarathi-*` request signing, register TANTRA Core/Execution callers with Hemanth, and pass single-use `EdDSA` tokens to MasterDB.
4. **RS256 Token Blocker (for Kavya):** No authorized RSA signing-key custodian or RS256 token issuance procedure exists in Sarathi v1.5; RS256 remains Stage 1 backward-compatible only.
