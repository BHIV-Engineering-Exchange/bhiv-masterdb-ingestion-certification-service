# CMO–MasterDB Sarathi EdDSA Security Test & Isolated PG16 E2E Report

**Date (UTC):** 2026-12-30  
**Scope:** Focused security tests and isolated PostgreSQL 16 Docker E2E with a local contract-compatible Sarathi `/sarathi/enforce` test authority.

---

## 1. Focused Security Test Results

### CMO (`bhiv-cmo-eddsa`)
- **Command:** `pytest tests/security/test_sarathi_outbound_eddsa_security.py -v --tb=short`
- **Result:** **4 passed in 1.06s**
  - `test_sarathi_token_provider_validates_contract_and_fails_closed`: Verified `iss=https://sarathi.bhiv.internal/authority`, `aud=masterdb`, `nbf == iat`, `exp - iat <= 60`, `verdict=ALLOW`, rejection of wrong `aud`/`iss`/TTL/`nbf`/`DENY`, and fail-closed on unreachable Sarathi.
  - `test_fresh_jti_per_retry_and_no_cross_audience_forwarding`: Verified retry acquires a fresh `jti` (`seen_jtis[0] != seen_jtis[1]`) while preserving `Idempotency-Key`, and incoming `aud=cmo` tokens are never forwarded.
  - `test_non_prod_cross_audience_forwarding_blocked`: Verified `aud=cmo` tokens are blocked even in non-production.
  - `test_nf2_validate_records_and_replay_reject_read_policy_and_nf4_finalized_immutable`: Verified `POST /masterdb/validate-records` (`emit_pravah_event=true`) and `POST /proposals/{id}/replay` reject `cmo.intelligence.read@v1` (`HTTP 403`), and `POST /proposals/evaluate` / `RecordStore.save_record` reject overwriting `APPROVED`/`REJECTED` records (`HTTP 409` / `ValueError`).

### MasterDB (`bhiv-masterdb-eddsa`)
- **Command:** `pytest tests/test_cmo_sarathi_eddsa_security.py tests/test_sarathi_eddsa_v15_security.py -v --tb=short`
- **Result:** **17 passed in 5.81s** (including official Contract v1.5 signing vectors, official Sarathi-minted nonprod samples in `tests/fixtures/sarathi_nonprod/`, key rotation, RFC 7638 thumbprints, algorithm confusion, RS256 coexistence, atomic replay store, and new CMO/Pravah tests):
  - Verified `bhiv.cmo.agent.prod.v1` EdDSA workflow creation (`201`), `sarathi:evaluator_id` identity derivation, `CMO_AGENT` entitlement check (`403` when missing), `AUTH_ALLOWED_TENANTS_BHIV_CMO_AGENT_PROD_V1` cross-tenant rejection (`403`), malformed `X-Tenant-Id` (`422`), narrowly scoped `POST /pravah/events` (`201` with `masterdb.pravah.events.write@v1`, `403` with read policy), unconfirmed policies disabled by default (`401`), privileged role escalation rejected at registry validation, and concurrent 4-thread `jti` replay (`1`x`200`, `3`x`401`).

---

## 2. Isolated PostgreSQL 16 + Local Sarathi EdDSA E2E Results

Executed via `run_sarathi_eddsa_pg16_e2e.py` against `postgres:16-alpine` (`127.0.0.1:55440`), local Sarathi `/sarathi/enforce` (`127.0.0.1:18090`, RFC 7638 `kid`), local MasterDB (`127.0.0.1:18088`), and local CMO (`127.0.0.1:18089`):

| # | Verification Step | Result |
|---|---|---|
| 1 | `POST /api/v1/proposals/evaluate` (CMO → Sarathi `/sarathi/enforce` → MasterDB EdDSA → PG16) | **PASS** (`HTTP 200`, `REQ-EDDSA-FFB1C180`) |
| 2 | `POST /api/v1/proposals/{id}/approve` (Human RS256 reviewer + CMO → Sarathi EdDSA → MasterDB) | **PASS** (`HTTP 200`, `status=APPROVED`) |
| 3 | Direct PG16 SQL verification (`cmo.cmo_workflows`, `cmo.cmo_workflow_audit`, `sarathi_consumed_tokens`) | **PASS** (`('tenant-cmo-eddsa-01', 'APPROVED', 2)`, `audit=2`, `consumed_jtis=8`) |
| 4 | NF4: `POST /api/v1/proposals/evaluate` on finalized `APPROVED` `proposal_id` | **PASS** (`HTTP 409`) |
| 5 | Replay consumed Sarathi EdDSA `jti` directly against MasterDB | **PASS** (`HTTP 401`) |
| 6 | Stop local Sarathi `/sarathi/enforce` → CMO outbound MasterDB capability call | **PASS** (`SARATHI_AUTH_FAILED`, fail-closed) |

**Cleanup Evidence:** `CLEANUP_CTR=0 CLEANUP_VOL=0 CLEANUP_NET=0` (temporary container, volume, and network removed; ephemeral keys discarded).  
**Official Contract v1.5 Vector Verification:** `pytest tests/test_sarathi_eddsa_v15_security.py -k "official_nonprod" -v` → **2 passed in 0.80s** (`test_official_nonprod_sample_jwt_and_jwks`, `test_official_nonprod_decision_and_signed_request_vectors`).  
**NF1 / Human RS256 Production Note:** In `AUTH_TANTRA_EDDSA_ONLY=true` production mode, CMO `security.py:527` rejects RS256 tokens (`alg != "EdDSA"`). The E2E harness set `AUTH_TANTRA_EDDSA_ONLY=false` + `AUTH_STRICT_RS256=true` to test a human `reviewer` RS256 `/approve` alongside machine Sarathi EdDSA, which does **not** weaken production `AUTH_TANTRA_EDDSA_ONLY=true` NF1 enforcement.  
**Scope Note:** Local Sarathi `/sarathi/enforce` test authority used temporary test keys; hosted Sarathi integration remains pending production key/caller provisioning.
