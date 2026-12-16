# MasterDB–Sarathi Local PostgreSQL & Swagger UI Functional Test Report

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Branch / PR:** `feat/vajra-sarathi-eddsa-auth` (`PR #23`, targeting `main`)  
**Date:** 2026-12-15  

> **Scope Note:** All tests below used **isolated local PostgreSQL 17** (`127.0.0.1:5439`) and **locally generated non-production RS256/Ed25519 keys**. Live Sarathi v1.5 token issuance is **not** claimed; this verifies MasterDB's Swagger UI, dual-algorithm auth, VAJRA/Governance RBAC, and shared PostgreSQL multi-instance replay protection.

---

## 1. Isolated Local PostgreSQL 17 & Multi-Instance Setup

- **PostgreSQL:** Isolated local `PostgreSQL 17.6` bound to `127.0.0.1:5439`, database `masterdb_sarathi_test`, user `masterdb_test` (Docker Desktop daemon was not running, so native PostgreSQL 17 was initialized in an isolated scratch directory).
- **Migrations Applied:**
  - `SarathiReplayStore` (`sarathi_consumed_tokens`, `sarathi_write_decisions`)
  - `VajraRepositoryService` (`vajra.users`, `vajra.wallets`, `vajra.transactions`, `vajra.permissions_optout`, `vajra.audit_and_provenance`)
- **MasterDB Instances:**
  - **Instance A:** `http://127.0.0.1:8000` (`ENVIRONMENT=production`, `JWT_ALGORITHM=RS256,EdDSA`)
  - **Instance B:** `http://127.0.0.1:8001` (same isolated `.env.local.verify` and PostgreSQL database)
  - Restricted test caller `bhiv.swagger.test.v1` (`roles=["ecosystem-reader"]`, `allowed_policies=["masterdb.read@v1"]`).

---

## 2. Swagger UI & Browser Verification Results (`http://127.0.0.1:8000/docs`)

Executed via headless Chrome CDP against `http://127.0.0.1:8000`:

| Check | Endpoint / Action | HTTP Status | Observed Result / Sanitized Evidence |
| --- | --- | --- | --- |
| Swagger UI Load | `GET /docs` | `200` | Rendered `MASTERDB Core Knowledge Platform 1.3.0 OAS 3.1` (`swagger_ui_loaded.png`) |
| Health Probe | `GET /health` | `200` | `{"status":"ok"}` (`swagger_health_200.png`) |
| Readiness Probe | `GET /ready` | `200` | `{"status":"ok","checks":{"bcaes_registry":"ok","canonical_repository":"ok","persistence":"ok","vajra_db":"ok"}}` (`swagger_ready_200.png`) |
| Unauthenticated Reject | `GET /production/health` (Swagger Execute) | `401` | `{"error":{"type":"auth_error","message":"Missing bearer token.","path":"/production/health"}}` (`swagger_unauthorized_401.png`) |
| Valid EdDSA Auth | `GET /production/health` (Swagger Authorize + Execute) | `200` | `{"status":"ok","identity":{"actor":"bhiv.swagger.test.v1","roles":["ecosystem-reader"],"jti":"cdp-..."}}` (`swagger_authenticated_200.png`, Bearer token redacted) |
| Single-Use Replay Reject | `GET /production/health` (2nd Execute with same EdDSA token) | `401` | `{"error":{"type":"auth_error","message":"DENY:REPLAY: Token jti replay detected.","path":"/production/health"}}` (`swagger_replay_401.png`, Bearer token redacted) |

---

## 3. HTTP Functional & PostgreSQL Multi-Instance Replay Results

| # | Test Case | Expected | Actual |
| --- | --- | --- | --- |
| 1 | `/health`, `/ready`, `/docs`, `/openapi.json` on Instance A (`:8000`) & Instance B (`:8001`) | `200`, `vajra_db == "ok"` | **PASS (`200`)** |
| 2 | RS256 admin `POST /vajra/permissions` (`GRANT`) & `POST /vajra/audit` | `201` | **PASS (`201`)** |
| 3 | RS256 reader `GET /vajra/intelligence/events` & `/vajra/intelligence/permissions/status` | `200` | **PASS (`200`)** |
| 4 | Governance `POST /api/v1/governance/evaluate` (missing creds) | `401` | **PASS (`401`)** |
| 5 | Governance `POST /api/v1/governance/evaluate` (spoofed `X-Role: masterdb_admin`, `X-User-Role: governor`) | `401` | **PASS (`401`)** |
| 6 | Governance `POST /api/v1/governance/access-check` (valid RS256 governor/admin token) | Authorized (not `401`/`403`) | **PASS (`200`/`422`)** |
| 7 | EdDSA valid caller (`bhiv.swagger.test.v1`, `masterdb.read@v1`) on `GET /tantra/capabilities` | `200` | **PASS (`200`)** |
| 8 | EdDSA invalid token, wrong `aud`, unknown caller, unauthorized/unconfirmed policy (`masterdb.vajra.write@v1`) | `401` | **PASS (`401`)** |
| 9 | VAJRA service-to-user impersonation (`GET /vajra/users/{user_id}` with EdDSA `sub` matching username, no `X-Pravesh-Token`) | `403 DENY:USER_IDENTITY_REQUIRED` | **PASS (`403`)** |
| 10 | Same-instance EdDSA replay (`A -> A`) | `200` then `401` | **PASS (`200`, `401`)** |
| 11 | Cross-instance EdDSA replay (`A -> B`) on shared PostgreSQL | `200` then `401` | **PASS (`200`, `401`)** |
| 12 | Concurrent 8-thread race across Instance A & B with same `jti` on shared PostgreSQL | Exactly 1× `200`, 7× `401` | **PASS (`[200, 401, 401, 401, 401, 401, 401, 401]`)** |
| 13 | Lowercase write `decision_sub` replay with fresh `jti` on PostgreSQL (`sarathi_write_decisions`) | `SarathiReplayError` | **PASS** |
| 14 | Expired `jti` purge (`purge_expired_jtis`) retains write decisions | Purged `4` expired `jti`s; write `decision_sub` still rejected | **PASS** |
| 15 | Unreachable PostgreSQL (`127.0.0.1:5999`) | Fail closed (`SarathiReplayStorageError`) | **PASS** |
| 16 | PostgreSQL table persistence verified via `psql` (`sarathi_consumed_tokens=8`, `sarathi_write_decisions=1`, `vajra.users=1`, `vajra.permissions_optout=1`, `vajra.audit_and_provenance=1`) | Persisted across Instance A restart | **PASS** |

---

## 4. Regression, Lint & Hygiene Status

- **Code Changes Required:** None during Phase 10 Swagger/PostgreSQL run; Phase 11 contract alignment hardening subsequently verified with **1,148 passed, 1 skipped, 0 failed** (`536.96s`).
- **`compileall`, `flake8` (new/modified security modules), `git diff --check`, secret scan:** All **0 errors / 0 matches**.

---

## 5. Remaining Blockers & PR Readiness

- **PR #23 Status:** `OPEN`, `MERGEABLE` / `CLEAN` — awaiting **Kavy's** review (and decision on expedited cherry-pick of `c83d60f` for governance remediation).
- **Remaining External Blockers:**
  1. **Hemanth (Sarathi):** Confirm Sarathi v1.5 deployment, supply official pinned Ed25519 keys & caller details, and confirm the 8 unconfirmed `POLICY_OPERATION_MAP` entries.
  2. **Alay / Prakash (DevOps):** Provision Staging/Dev secret mounts and run live Sarathi v1.5 E2E once Hemanth confirms deployment.
