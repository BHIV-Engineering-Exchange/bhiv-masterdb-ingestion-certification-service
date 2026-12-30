# CMO–MasterDB Sarathi EdDSA Implementation Report

**Date (UTC):** 2026-12-30  
**Status:** **LOCAL IMPLEMENTATION COMPLETE | COMMITTED ON FEATURE BRANCHES | NO PUSH/MERGE/DEPLOY**

---

## 1. Branches & Local Commits

| Repository | Worktree | Feature Branch | Base (`origin/main`) | Local Commit SHA |
|---|---|---|---|---|
| `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service` | `C:\Users\Microsoft\.gemini\antigravity\scratch\bhiv-masterdb-eddsa` | `feat/cmo-sarathi-eddsa-integration` | `1407b39` | `de2b4190d93c142682cfcd2045a45ff6f39a1f33` |
| `BHIV-Engineering-Exchange/bhiv-cmo-agent` | `C:\Users\Microsoft\.gemini\antigravity\scratch\bhiv-cmo-eddsa` | `feat/cmo-masterdb-sarathi-eddsa` | `f3fb20a` | `bc816667c87fd4048f63dcbee8db55e0b3688e8d` |

---

## 2. CMO Changes (`bc816667c87fd4048f63dcbee8db55e0b3688e8d`)

- **`src/evidence_rag/api/sarathi_token_provider.py` (New):**
  - Added `SarathiTokenProvider` acquiring fresh, single-use EdDSA (Ed25519) tokens from `POST /sarathi/enforce` (`iss=https://sarathi.bhiv.internal/authority`, `aud=masterdb`, `nbf == iat`, `0 < exp - iat <= 60`, `sarathi:verdict=ALLOW`, `jti`, `sub`).
  - Loads credentials exclusively from environment variables or configured secret file paths (`SARATHI_API_KEY` / `SARATHI_API_KEY_PATH`, `SARATHI_SIGNING_PRIVATE_KEY` / `SARATHI_SIGNING_PRIVATE_KEY_PATH`).
  - Fails closed (`SarathiTokenError`) when Sarathi is unreachable, denies authorization, or returns invalid claims.
- **`src/evidence_rag/api/config.py`:** Added `sarathi_url`, `sarathi_enforce_url`, `sarathi_audience_masterdb`, `sarathi_evaluator_id`, `sarathi_api_key`, `sarathi_api_key_path`, `sarathi_signing_private_key`, `sarathi_signing_private_key_path`.
- **`src/evidence_rag/api/masterdb_client.py`:**
  - Integrated `SarathiTokenProvider` with `header_factory` per request and per retry attempt (acquiring a fresh `jti` on every retry while preserving `Idempotency-Key`).
  - Blocked cross-audience token forwarding (`_is_cross_audience_token`, ignoring incoming `aud=cmo` tokens) and removed production static token caching.
  - Updated capability routes to `/tantra/access/request`, `/tantra/capabilities/{cap_id}`, `/tantra/capabilities/{cap_id}/contract`, and `/tantra/capabilities/{cap_id}/retrieve`.
- **`src/evidence_rag/api/routes/integrations.py`:** Replaced unscoped `verify_tantra_token` on `/integrations/status` and `/integrations/prana/replay/{trace_id}` with `require_tantra_token("cmo.intelligence.read@v1")` (NF1).
- **`src/evidence_rag/api/routes/masterdb.py`:** Removed `bearer_token` forwarding; enforced `cmo.proposal.evaluate@v1` + `cmo:propose` when `POST /masterdb/validate-records` has `emit_pravah_event=true` (NF2) with `Depends(resolve_tantra_identity)` running auth before body validation.
- **`src/evidence_rag/api/routes/proposals.py` & `src/evidence_rag/record_store.py` & `src/evidence_rag/workflow.py`:**
  - Upgraded `POST /proposals/{proposal_id}/replay` to require `cmo.proposal.evaluate@v1` + `cmo:propose` (NF2).
  - Enforced finalized workflow immutability (`APPROVED` / `REJECTED` → `HTTP 409` on `POST /proposals/evaluate`, `ValueError` in `RecordStore.save_record`, and `persist=not is_finalized` on `evaluate_proposal` for safe replay auditing) (NF4).
- **Tests:** Updated `tests/functional/test_masterdb_runtime_e2e.py` for `/tantra/...` paths and added `tests/security/test_sarathi_outbound_eddsa_security.py`.

---

## 3. MasterDB Changes (`de2b4190d93c142682cfcd2045a45ff6f39a1f33`)

- **`auth/sarathi_registry.py`:**
  - Added proposed CMO & Pravah policies to `POLICY_OPERATION_MAP` with `confirmed: False` (disabled by default in production until MasterDB & Sarathi owner approval): `masterdb.cmo.workflows.read@v1`, `masterdb.cmo.workflows.write@v1`, `masterdb.pravah.events.write@v1`, `masterdb.pravah.ledger.read@v1`.
  - Added non-production-only `AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES` toggle (strictly ignored when `is_production_env()` is True).
- **`auth/dependencies.py` & `api/pravah.py`:**
  - Added `/cmo/workflows*`, `/pravah/events`, `/pravah/ledger`, `/pravah/events/`, `/pravah/state/`, and `/tantra/capabilities/` to `_SARATHI_ROUTE_BINDINGS`.
  - Added narrowly scoped `require_pravah_event_writer` dependency for `POST /pravah/events` allowing privileged human `require_admin_operator` OR verified Sarathi service callers holding `masterdb.pravah.events.write@v1` (without granting admin/operator roles).
- **`api/cmo.py`:**
  - Added server-side `SarathiCallerRegistry` `CMO_AGENT` entitlement resolution for verified `is_service_identity` principals (`bhiv.cmo.agent.prod.v1`).
  - Added malformed `X-Tenant-Id` validation (`^[A-Za-z0-9._:/-]{1,128}$` → `HTTP 422`) alongside `AUTH_ALLOWED_TENANTS_<ACTOR_CLEAN>` enforcement (`HTTP 403`).
- **Tests:** Added `tests/test_cmo_sarathi_eddsa_security.py`.
