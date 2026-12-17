# Sarathi v1.5 Test Caller Registration Request

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Target Branch / PR:** `feat/vajra-sarathi-eddsa-auth` (`PR #23`, commit `6d21f7e`)  
**Date:** 2026-12-16  

> **Security Note:** Private keys and the raw API key are stored exclusively in the isolated test runner secret directory outside the repository and are **never** included in this document or Git history.

---

## Registration Details for Hemanth (Sarathi)

| Field | Value |
| --- | --- |
| **Target Caller ID (`evaluator_id`)** | `bhiv.masterdb.e2e_client.test.v1` |
| **Key Label** | `k1` |
| **Decision Signing Key ID (`key_id`)** | `bhiv.masterdb.e2e_client.test.v1#k1` |
| **Decision Signing Public Key (Ed25519, 64 hex chars)** | `7028548fd99d8b44f92b1d765df13efb87e20eadc63214840d39fd77a333ebb6` |
| **Request Signing Public Key (Ed25519, 64 hex chars)** | `a9a3e49210dd8aa81127d4d279bc6c62cd7c7b7eaf313e33cc7e63372108894b` |
| **API Key SHA-256 Hash (`api_key_fingerprint`, 64 hex chars)** | `e42ff035b922432539947c2df0dab0f5e6265c56e6114f3f3862993c50aca868` |
| **Requested Audience(s)** | `["masterdb"]` |
| **Target Environment** | `staging` (also usable for `dev` E2E; suspend after testing unless kept as canary) |
| **MasterDB Caller Policy Scope** | `masterdb.read@v1` only (`roles=["ecosystem-reader"]`, `scopes=["masterdb:capabilities:read"]`) |

---

## Confirmation Requested from Hemanth

Please confirm once deployed:
1. Registered `evaluator_id` (expected: `bhiv.masterdb.e2e_client.test.v1`)
2. Registered `key_id` (expected: `bhiv.masterdb.e2e_client.test.v1#k1`)
3. Assigned `X-Sarathi-Issuer-Id` for the request-signing key
4. Audience authorization (`masterdb`)
5. Approved live E2E test execution window
