# Sarathi Caller Registration & Live E2E Guide

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Date:** 2026-12-16  

---

## 1. Calling Systems & Registration Requirements

- **Who Registers with Sarathi:** Every calling system that calls `POST https://sarathi.blackholeinfiverse.com/sarathi/enforce` to obtain capability tokens for MasterDB (e.g., `bhiv.masterdb.e2e_client.test.v1` for MasterDB E2E testing, and **TANTRA Core** / **TANTRA Execution** separately if both independently sign and submit `/sarathi/enforce` requests with distinct keys/API keys).
- **Separate Registrations for TANTRA Core vs. TANTRA Execution:**
  - If **TANTRA Core** signs decisions and calls `/sarathi/enforce` and passes the resulting token to Execution/MasterDB, Core registers with `audiences: ["workflow-executor", "masterdb"]`.
  - If **TANTRA Execution** independently signs decisions or calls `/sarathi/enforce` for MasterDB, it must register its own `evaluator_id`, decision-signing key, request-signing key, and API key hash.
- **Required Registration Artifacts (sent to Hemanth; private keys & raw API keys NEVER leave the caller):**
  1. Decision-signing Ed25519 public key (64 hex chars) + `key_id` label (e.g., `k1`).
  2. Request-signing Ed25519 public key (64 hex chars).
  3. Hex SHA-256 of a random API key (>= 32 bytes).
  4. Target environment (`staging` or `dev`) and requested audiences (`["masterdb"]`).
- **Returned by Hemanth:** `evaluator_id` (e.g. `bhiv.masterdb.e2e_client.test.v1`), `key_id` (`bhiv.masterdb.e2e_client.test.v1#k1`), and `X-Sarathi-Issuer-Id`.

---

## 2. TANTRA-Side Changes Required

1. Implement `tantra.decision.v1` canonical compact JSON (`json.dumps(fields, separators=(",", ":"), ensure_ascii=False).encode("utf-8")` in fixed 10-field order) + `base64url_no_pad` Ed25519 signature.
2. Compute `decision_hash` and `decision_id` (lowercase hex) per Section 3 of `SARATHI_TOKEN_CONSUMER_CONTRACT.md`.
3. Implement `X-Sarathi-*` inbound request signing (`canonical_body` with `sort_keys=True`, `0x1E` delimiters, standard base64 `X-Sarathi-Body-Signature`, `X-Sarathi-Request-Nonce` UUID v4, `X-Sarathi-Timestamp` RFC 3339 within ±300s, `X-Sarathi-Sig-Algorithm: ed25519`, `X-Sarathi-Issuer-Id`).
4. Send `X-API-Key`, `X-Sarathi-Token-Audience: masterdb`, and fresh UUIDs for `X-Sarathi-Execution-ID` and `trace_id` (matching `[A-Za-z0-9._:/-]{1,128}`).
5. Forward `capability_token_jwt` to MasterDB in `Authorization: Bearer <token>` (single-use per request; never reuse).

---

## 3. Role Responsibilities

- **MasterDB:** Verify EdDSA signature against pinned keys, enforce `iss`/`aud`/claims/60s lifetime/`ALLOW`, enforce `SarathiCallerRegistry` + route policy/operation/write-decision `sub` replay in shared PostgreSQL, and separate service identity from Pravesh human identity.
- **Sarathi (Hemanth):** Register callers, enforce inbound signed requests & TANTRA decision signatures, mint 60s `EdDSA` tokens with `aud=masterdb`, and announce key rotations.
- **TANTRA Team:** Implement Section 3 decision & request signing, register caller(s), and pass single-use tokens to MasterDB.
- **DevOps (Alay / Prakash):** Configure inline `AUTH_SARATHI_PINNED_KEYS`, `AUTH_SARATHI_CALLERS_JSON`, and shared `MASTERDB_DATABASE_URL` (PostgreSQL) in Staging/Dev.

---

## 4. Phase 12 Preparation & Local Re-Verification (`6d21f7e`)

- **Test Caller Registration Prepared:** See `SARATHI_TEST_CALLER_REGISTRATION.md` (`bhiv.masterdb.e2e_client.test.v1`, `k1`, 64-hex Ed25519 decision/request public keys, 64-hex SHA-256 API key hash; private keys & raw API key stored exclusively outside the repository).
- **Live Integration Client Verified Offline:** `sarathi_e2e_client.py` passed offline verification (`OFFLINE_CLIENT_VERIFICATION_OK`) against both official non-production vectors and the generated `bhiv.masterdb.e2e_client.test.v1` keypairs.
- **PostgreSQL 17 & Swagger UI Re-Verified on `6d21f7e`:**
  - Dual instances (`127.0.0.1:8000` & `8001`) configured with official Sarathi pinned key `34c9360e...`, `bhiv.masterdb.e2e_client.test.v1` (`masterdb.read@v1` only), and `JWT_ALGORITHM=RS256,EdDSA`.
  - Non-`/production/*` `GET /tantra/capabilities` verified `200` on first call, `401` on same-instance and cross-instance replay, and `[200, 401, 401, 401, 401, 401, 401, 401]` across an 8-thread concurrent race on shared PostgreSQL; unmapped `POST /bcaes/convergence/prd-1` returned `403`; unconfirmed `masterdb.vajra.write@v1` returned `401`.
  - Swagger UI (`http://127.0.0.1:8000/docs`) re-verified `200` (`/health`, `/ready`, EdDSA `/production/health`) and `401` (unauth & replay).
- **Live Token Issuance Status:** **Not attempted** — gated on Hemanth confirming registration of `bhiv.masterdb.e2e_client.test.v1`.

## 5. Live E2E Verification Checklist (Once Test Caller Is Registered)

1. `GET /tantra/capabilities` with fresh `masterdb.read@v1` token → `200`; 2nd call with same token on Instance A or B → `401 DENY:REPLAY`.
2. `X-Sarathi-Token-Audience: workflow-executor` → Sarathi returns `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED`.
3. `DENY` decision → Sarathi issues no token.
4. Duplicate decision sent to Sarathi twice → `409 ERR_TANTRA_REPLAY`.
5. Unpermitted/unconfirmed `policy_reference` → MasterDB returns `403`.
6. Token held >70s → MasterDB returns `401` (expired).
7. Record `trace_id` and `X-Sarathi-Execution-ID` for Hemanth's Sarathi audit log correlation.
