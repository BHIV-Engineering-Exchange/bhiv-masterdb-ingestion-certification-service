# Sarathi v1.5 Live E2E Verification Report (Phase 13)

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Branch / PR:** `feat/vajra-sarathi-eddsa-auth` (`PR #23`, base commit `f9241b7`)  
**Date:** 2026-12-16  
**Sarathi Authority:** `https://sarathi.blackholeinfiverse.com` (`iss=https://sarathi.bhiv.internal/authority`, pinned `kid=34c9360e7c217c451550d82a78a2321fbe219e4e8ca7abedbabd64428ec4b164`)  
**Registered Test Caller:** `bhiv.masterdb.e2e_client.test.v1` (`key_id=bhiv.masterdb.e2e_client.test.v1#k1`, `X-Sarathi-Issuer-Id=masterdb_e2e_client_test`, policy=`masterdb.read@v1`, window until `2026-12-18 18:00 UTC`)  

> **Security Note:** All private keys, raw API keys, and raw JWTs are excluded from this report. Local MasterDB instances ran against isolated local PostgreSQL 17 (`127.0.0.1:5439`); the production MasterDB environment was **not** modified.

---

## 1. Registration & Local Dual-Instance Setup

- **Key & Credential Verification:** Confirmed that the locally stored Ed25519 decision key, Ed25519 request key, and raw API key SHA-256 hash match Hemanth's confirmed registration (`7028548f...`, `a9a3e492...`, `e42ff035...`).
- **Local MasterDB Topology:**
  - **PostgreSQL 17.6:** `127.0.0.1:5439` (`sarathi_consumed_tokens`, `sarathi_write_decisions`, `vajra.*`).
  - **Instance A:** `http://127.0.0.1:8000` (`ENVIRONMENT=production`, `JWT_ALGORITHM=RS256,EdDSA`, `AUTH_SARATHI_ENABLED=true`, official pinned key `34c9360e...`, caller `bhiv.masterdb.e2e_client.test.v1` with `masterdb.read@v1` only).
  - **Instance B:** `http://127.0.0.1:8001` (identical configuration and shared PostgreSQL database).
  - **Startup Probes:** `/health`, `/ready` (`vajra_db: "ok"`), `/openapi.json`, and `/docs` returned `200` on both instances.
  - **Clock Skew Note:** Local Windows clock lagged Sarathi UTC by `28.6s` (`w32tm /query /status` confirmed Windows Time service was stopped, `0x80070426`); the test runner waited until `iat` entered MasterDB's `5s` leeway before submitting tokens so MasterDB's `leeway=5` check remained unweakened. Production instances must run NTP.

---

## 2. Live Sarathi E2E Test Matrix

| ID | Test Case | Expected Result | Actual Result | Status |
| --- | --- | --- | --- | --- |
| T1a | Fresh Sarathi token on `GET /production/health` (Instance A `:8000`) | `200` | `200` (`actor=bhiv.masterdb.e2e_client.test.v1`) | **PASS** |
| T1b | Same-instance replay on `GET /production/health` (Instance A `:8000`) | `401` | `401 DENY:REPLAY: Token jti replay detected.` | **PASS** |
| T2a | Fresh Sarathi token on `GET /tantra/capabilities` (Instance A `:8000`) | `200` | `200` (`13` capabilities returned) | **PASS** |
| T2b | Same-instance replay on `GET /tantra/capabilities` (Instance A `:8000`) | `401` | `401 DENY:INVALID_CREDENTIALS: DENY:REPLAY` | **PASS** |
| T2c | Cross-instance replay on `GET /tantra/capabilities` (Instance B `:8001`) | `401` | `401 DENY:INVALID_CREDENTIALS: DENY:REPLAY` | **PASS** |
| T3 | Concurrent 8-thread race across Instance A (`:8000`) & B (`:8001`) | `1× 200`, `7× 401` | `[200, 401, 401, 401, 401, 401, 401, 401]` | **PASS** |
| T4 | Valid `masterdb.read@v1` token on `POST /vajra/permissions` | `403 DENY:POLICY_MISMATCH` + 0 DB rows | `403 DENY:POLICY_MISMATCH` (`vajra.permissions_optout` = `0` rows) | **PASS** |
| T5 | Wrong audience (`X-Sarathi-Token-Audience: workflow-executor`) at Sarathi | `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED` | `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED` | **PASS** |
| T6 | `DENY` decision at Sarathi | No token issued | `200`, `capability_token_jwt` absent (`has_token=False`) | **PASS** |
| T7 | Duplicate decision sent to Sarathi twice | `409 ERR_TANTRA_REPLAY` | `409 ERR_TANTRA_REPLAY` | **PASS** |
| T8 | Expired Sarathi token (`>60s`) on `GET /tantra/capabilities` | `401` (expired) | `401 DENY:INVALID_CREDENTIALS: Sarathi token is expired or not yet valid.` | **PASS** |
| T9 | Replay persistence across Instance A (`:8000`) restart (`200` → restart → replay) | `200` then `401` | `200` pre-restart, `401 DENY:REPLAY` post-restart | **PASS** |
| T10 | RS256 compatibility check (`tantra-sarathi` / `tantra-sarathi-reader`) on `:8000` | `200` | `200` | **PASS** |

---

## 3. Swagger UI Verification (`http://127.0.0.1:8000/docs`)

- **Verified via headless Chrome CDP (JWTs redacted in screenshots):**
  - `swagger_p13_loaded.png`: Swagger UI loaded (`MASTERDB Core Knowledge Platform 1.3.0 OAS 3.1`).
  - `swagger_p13_health_200.png`: Authorized with live Sarathi EdDSA token → `GET /production/health` returned `200` (`actor=bhiv.masterdb.e2e_client.test.v1`).
  - `swagger_p13_replay_401.png`: Second Execute of `GET /production/health` with same token returned `401 DENY:REPLAY`.
- **Limitation Observed:** Swagger UI DOM rendered only the first 3 OpenAPI tag sections (`production`, `pravah`, `pipeline`, `11` opblocks total) and skipped rendering subsequent tag sections (`vajra`, `default`, etc.) even though `/openapi.json` includes all 24 tags. Therefore, `GET /tantra/capabilities` (`200`) and `POST /vajra/permissions` (`403 DENY:POLICY_MISMATCH`) were verified directly via HTTP (`T2a`, `T4`).
