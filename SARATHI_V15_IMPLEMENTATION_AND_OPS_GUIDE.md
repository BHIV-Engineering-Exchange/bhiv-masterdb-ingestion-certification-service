# MasterDB–Sarathi v1.5 Authentication, Replay & Governance Operations Guide

**Branch:** `feat/vajra-sarathi-eddsa-auth` (from `origin/main` @ `2065d70`)  
**Status:** **Implemented | Isolated Tests Verified | Pending PR Review, Hemanth Key Delivery & Deployment Approval**

---

## 1. Authentication Configuration (Pinned Ed25519 + RS256 Migration)

> **Correction to Historical Docs:** The standalone Sarathi service (`https://sarathi.blackholeinfiverse.com`, `iss=https://sarathi.bhiv.internal/authority`) is an **EdDSA (Ed25519)** authority using pinned `kid -> x` public keys (no runtime JWKS fetch). Historical references describing Sarathi as an RS256 provider apply only to the legacy `tantra-sarathi` RS256 migration path.

| Variable | Value / Format | Notes |
|---|---|---|
| `JWT_ALGORITHM` | `RS256,EdDSA` | Preserves existing RS256 integrations alongside Sarathi EdDSA during migration. `HS256` is rejected in `ENVIRONMENT=production`. |
| `AUTH_SARATHI_ENABLED` | `true` | Enables Sarathi v1.5 Ed25519 verifier. |
| `AUTH_SARATHI_ISSUER` | `https://sarathi.bhiv.internal/authority` | Identifier only (never fetched). |
| `AUTH_SARATHI_AUDIENCE` | `masterdb` | Exact required `aud`. |
| `AUTH_SARATHI_PINNED_KEYS` | `{"<64_hex_kid>":"<b64u_32B_x>"}` | Or `AUTH_SARATHI_PINNED_KEYS_PATH`. Keep a dict/list to support planned rotation (add next key before switching). **Never use sample keys in production.** |
| `AUTH_SARATHI_CALLERS_JSON` | `{"<evaluator_id>":{...}}` | Or `AUTH_SARATHI_CALLERS_PATH`. MasterDB-controlled caller table (`enabled`, `roles`, `scopes`, `entitlements`, `allowed_policies`, `allowed_operations`). |

---

## 2. Database Migration & Replay Protection

`auth/sarathi_replay.py` (`ensure_sarathi_replay_schema`) idempotently creates two tables in `MASTERDB_DATABASE_URL` (PostgreSQL or SQLite):
1. **`sarathi_consumed_tokens`**: `jti VARCHAR(255) PRIMARY KEY`, `evaluator_id VARCHAR(255) NOT NULL`, `expires_at FLOAT NOT NULL`, `consumed_at FLOAT NOT NULL`.
   - Atomic insert-if-absent before any protected side effect.
   - Cleanup: call `SarathiReplayStore.purge_expired_jtis()` periodically to prune rows where `expires_at < now`.
2. **`sarathi_write_decisions`**: `decision_sub_lower VARCHAR(255) PRIMARY KEY`, `jti VARCHAR(255) NOT NULL`, `evaluator_id VARCHAR(255) NOT NULL`, `consumed_at FLOAT NOT NULL`.
   - Enforces single-execution on write operations across restarts and instances; retained permanently.

---

## 3. Non-Production Test Caller Registration Workflow

1. Generate (only after authorization, stored locally in a secret manager—**never commit or transmit private keys or raw API keys**):
   - Ed25519 decision-signing keypair (`<evaluator_id>#<label>` + 64-hex raw public key).
   - Ed25519 request-signing keypair (64-hex raw public key).
   - Cryptographically random API key + its 64-hex SHA-256 hash (`api_key_fingerprint`).
2. Send **only** the public keys (64-hex), `key_id`, SHA-256 API key hash, and requested `masterdb` audience to Hemanth.
3. Entitle the test caller in `AUTH_SARATHI_CALLERS_JSON` to non-production test policies/data only.

---

## 4. Urgent Governance Security Remediation Summary

- **Fixed (`governance/security/middleware.py`, `api/governance.py`):**
  - Removed trust in unverified `X-Role` and `X-User-Role` headers.
  - Removed `Authorization` substring matching (`"admin"`/`"governor"`/`"parikshak"`).
  - Removed unauthenticated default `consumer` role fallback.
  - Fixed `UserRole.MASTERDB_ADMIN` bypass on line 185 (`require_role` now requires a cryptographically verified `AuthIdentity` via `get_identity`).
  - Secured all 16 `require_role` routes plus `POST /api/v1/governance/token/verify`, `POST /api/v1/masterdb/reviews/update`, `POST /api/v1/masterdb/candidate/history`, and `POST /api/v1/governance/reset`.

---

## 5. Deployment & Rollback Plan

- **Deploy:** Merge approved PR → configure `AUTH_SARATHI_PINNED_KEYS`, `AUTH_SARATHI_CALLERS_JSON`, `AUTH_SARATHI_ENABLED=true`, and `JWT_ALGORITHM=RS256,EdDSA` in `MASTERDB_ENV_FILE` (preserving `AUTH_JWT_PUBLIC_KEY` during migration). Deduplicate `AUTH_ENTITLED_APPS_TANTRA_EXECUTION`, `MASTERDB_DATABASE_URL`, and `MDU_BASE_URL` in `MASTERDB_ENV_FILE`.
- **Rollback:** Set `AUTH_SARATHI_ENABLED=false` and `JWT_ALGORITHM=RS256` in `MASTERDB_ENV_FILE` (or redeploy previous image tag via CI/CD `workflow_dispatch` rollback) — existing RS256 integrations remain unaffected.
