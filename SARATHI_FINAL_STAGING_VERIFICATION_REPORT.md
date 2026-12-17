# Sarathi Final Staging Verification Report

**Date:** 2026-12-17  
**Environment:** Isolated Local Staging MasterDB (2 uvicorn instances: `:8000` Instance A, `:8001` Instance B) backed by isolated PostgreSQL 17 (`127.0.0.1:5433/masterdb_staging`), `MASTERDB_ENV=production`, `ENVIRONMENT=production`, `JWT_ALGORITHM=RS256,EdDSA`, `AUTH_SARATHI_ENABLED=true`  
**Sarathi Authority:** `https://sarathi.blackholeinfiverse.com` (live deployment with `X-Sarathi-Execution-ID` audit correlation active since `2026-12-17T05:38:00Z`)  
**Registered Test Caller:** `bhiv.masterdb.e2e_client.test.v1` (`X-Sarathi-Issuer-Id: masterdb_e2e_client_test`, `key_id: bhiv.masterdb.e2e_client.test.v1#k1`, `aud: masterdb`, `policy: masterdb.read@v1` only; staging-only)  
**Overall Result:** **18/18 PASSED**

---

## 1. Clock Synchronization Check

- **Sarathi `/health` Response:** `200 OK`, `Date: Thu, 17 Dec 2026 06:16:31 GMT`
- **Measured Clock Skew (`sarathi - local`):** `+29.162s` (local Windows `w32tm` service stopped; test runner waited ~27–28s per freshly issued JWT so `iat` entered the configured 5-second leeway without weakening server-side leeway).
- **Production Note:** Staging/production Linux hosts must run `systemd-timesyncd` / `chrony` NTP synchronization (`<1s` skew) before cutover.

---

## 2. Verification Matrix (18/18 PASSED)

| Test ID | Test Case | Expected | Actual | Result |
|---|---|---|---|---|
| `T0a` | Swagger UI & OpenAPI (Instance A `:8000`) | `200 / 200` | `docs=200, openapi=200` (`SwaggerUIBundle` present) | **PASS** |
| `T0b` | Swagger UI & OpenAPI (Instance B `:8001`) | `200 / 200` | `docs=200, openapi=200` (`SwaggerUIBundle` present) | **PASS** |
| `T1a` | Fresh EdDSA token `GET /production/health` (Instance A) | `200` | `200 actor=bhiv.masterdb.e2e_client.test.v1` | **PASS** |
| `T1b` | Same-instance replay `GET /production/health` (Instance A) | `401` | `401 DENY:REPLAY: Token jti replay detected.` | **PASS** |
| `T2a` | Fresh EdDSA token `GET /tantra/capabilities` (Instance A) | `200` | `200` | **PASS** |
| `T2b` | Same-instance replay `GET /tantra/capabilities` (Instance A) | `401` | `401 DENY:INVALID_CREDENTIALS: DENY:REPLAY: Token jti replay detected.` | **PASS** |
| `T2c` | Cross-instance replay `GET /tantra/capabilities` (Instance B) | `401` | `401 DENY:INVALID_CREDENTIALS: DENY:REPLAY: Token jti replay detected.` | **PASS** |
| `T3` | Concurrent 8-thread race across Instance A & B | `[200, 401x7]` | `[200, 401, 401, 401, 401, 401, 401, 401]` | **PASS** |
| `T4` | Valid `masterdb.read@v1` token on `POST /vajra/permissions` | `403 DENY:POLICY_MISMATCH` | `403 DENY:POLICY_MISMATCH` (no DB mutation) | **PASS** |
| `T5` | Valid `masterdb.read@v1` token on `GET /production/audit` | `403 DENY:POLICY_MISMATCH` | `403 DENY:POLICY_MISMATCH` | **PASS** |
| `T6` | Wrong audience (`workflow-executor`) at Sarathi | `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED` | `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED` | **PASS** |
| `T7` | `DENY` decision at Sarathi | No token issued | `200, has_token=False` | **PASS** |
| `T8` | Duplicate decision sent to Sarathi twice | `409 ERR_TANTRA_REPLAY` | `409 ERR_TANTRA_REPLAY` | **PASS** |
| `T9` | Restart persistence replay `GET /production/health` (Instance A restarted) | `pre=200, post=401` | `pre=200, post=401` | **PASS** |
| `T10` | Expired token (`>60s`) at MasterDB | `401` | `401 DENY:INVALID_CREDENTIALS: Sarathi token is expired or not yet valid.` | **PASS** |
| `T11a` | RS256 backward compatibility (`ecosystem-reader`) | `200` | `200` | **PASS** |
| `T11b-1` | RS256 privileged role rejected (`FOREST_OFFICER`) | `401` | `401 Legacy RS256 tokens cannot carry privileged roles in production` | **PASS** |
| `T11b-2` | RS256 privileged role rejected (`Admin`) | `401` | `401 Legacy RS256 tokens cannot carry privileged roles in production` | **PASS** |

---

## 3. Governance & Security Notes

- **Secret Hygiene:** Zero raw JWTs, private keys, or API keys are included in this report or repository artifacts.
- **Unconfirmed Policies:** All 8 unconfirmed policies in `POLICY_OPERATION_MAP` remain `confirmed: False` and fail-closed.
- **RS256 Compatibility:** Preserved for non-privileged `ecosystem-reader` tokens while rejecting privileged roles (`ADMIN_ROLES | OPERATOR_ROLES`, including `FOREST_OFFICER` and mixed-case variants) in production/staging prod-mode.
- **Test Caller Scope:** `bhiv.masterdb.e2e_client.test.v1` remains restricted to staging verification only.
