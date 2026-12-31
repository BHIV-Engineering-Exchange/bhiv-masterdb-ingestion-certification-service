# CMO–MasterDB Sarathi EdDSA Consolidated Evidence Index

**Date (UTC):** 2026-12-31  
**Sarathi Production Reference:** `https://sarathi.blackholeinfiverse.com`, commit `f0d28e3` (Contract v1.5 confirmed at contract level by Hemanth; code-level compatibility review pending).

---

## 1. Hemanth's Four Integration Points (File Paths, Line Numbers & Evidence)

| # | Integration Point | Exact File & Line Numbers | Evidence / Status |
|---|---|---|---|
| 1 | Correct `/tantra/capabilities` paths | `bhiv-cmo-eddsa/src/evidence_rag/api/masterdb_client.py` lines `359`, `371`, `439`, `480` | **VERIFIED** (`GET /tantra/capabilities/{id}`, `GET /tantra/capabilities/{id}/contract`, `POST /tantra/access/request`, `POST /tantra/capabilities/{id}/retrieve`; tested in `test_multi_request_token_acquisition_for_capability_and_intelligence`). |
| 2 | Fresh Sarathi token for every MasterDB request & retry | `bhiv-cmo-eddsa/src/evidence_rag/api/sarathi_token_provider.py` (`build_signed_enforce_request`, `SarathiTokenProvider.acquire_token`); `masterdb_client.py` (`_request` `header_factory`, lines `115`–`140`, `356`–`810`) | **VERIFIED** (`test_fresh_jti_per_retry_and_no_cross_audience_forwarding`, `test_multi_request_token_acquisition_for_capability_and_intelligence` — 4 distinct `jti`s across 4 HTTP calls). |
| 3 | `AUTH_ENTITLED_APPS_<EVALUATOR_ID>` enforcement | `bhiv-masterdb-eddsa/api/cmo.py` lines `35`–`55`; `services/capability_registry_service.py` lines `111`–`152` | **VERIFIED** (`test_auth_entitled_apps_env_enforced_when_registry_entitlements_empty` — returns `403` without `AUTH_ENTITLED_APPS_BHIV_CMO_AGENT_PROD_V1=CMO_AGENT`, `200` when set). |
| 4 | `trace_id` & `execution_id` validation (`[A-Za-z0-9._:/-]`, max 128 chars) | `bhiv-cmo-eddsa/src/evidence_rag/api/sarathi_token_provider.py` line `25`, `76` (`_SAFE_TRACE_RE`); `bhiv-masterdb-eddsa/auth/service.py` line `62`, `613`–`614` (`_SAFE_TRACE_ID_RE`) | **VERIFIED** (`test_trace_id_validation_and_prod_pinned_key_isolation` + `test_eddsa_positive_and_negative_validations`). Note: `execution_id` in CMO `build_signed_enforce_request` defaults to `uuid.uuid4()` (`36` chars, `[a-f0-9-]`); MasterDB validates both `sarathi:trace_id` and `sarathi:execution_id` via `_SAFE_TRACE_ID_RE`. |

---

## 2. Four Proposed Policies & Production-Disable Mechanism

Defined in `bhiv-masterdb-eddsa/auth/sarathi_registry.py` (`POLICY_OPERATION_MAP`) and bound in `bhiv-masterdb-eddsa/auth/dependencies.py` (`_SARATHI_ROUTE_BINDINGS`):

| Policy Reference | Operation | Bound Routes | Auth Checks | Production Disable Mechanism |
|---|---|---|---|---|
| `masterdb.cmo.workflows.read@v1` | `cmo:workflows:read` | `GET /cmo/workflows`, `GET /cmo/workflows/{id}` | EdDSA + `SarathiCallerRegistry` + `CMO_AGENT` entitlement + `AUTH_ALLOWED_TENANTS_<EVALUATOR_ID>` | `confirmed: False` in `POLICY_OPERATION_MAP`; `is_production_env()` forces `allow_unconfirmed_policies=False` in `SarathiCallerRegistry.from_env()` → `401 DENY:INVALID_CREDENTIALS`. |
| `masterdb.cmo.workflows.write@v1` | `cmo:workflows:write` | `POST /cmo/workflows`, `PATCH /cmo/workflows/{id}` | Same as above + `Idempotency-Key` + `If-Match` OCC + single-use write `decision_sub` | `confirmed: False` (same fail-closed mechanism). |
| `masterdb.pravah.events.write@v1` | `pravah:events:write` | `POST /pravah/events` | `require_pravah_event_writer` (`dependencies.py`) — no admin/operator role; `event.producer` bound to `identity.actor` (`api/pravah.py:76`) | `confirmed: False` (same fail-closed mechanism). |
| `masterdb.pravah.ledger.read@v1` | `pravah:ledger:read` | `GET /pravah/ledger`, `GET /pravah/events/{id}`, `GET /pravah/state/{id}` | Bound in `_SARATHI_ROUTE_BINDINGS`; existing non-service reader route compatibility preserved pending Kavy's decision | `confirmed: False` (same fail-closed mechanism). |

---

## 3. Production Key Isolation & Secret-Scanning Evidence

- **Approved Production Sarathi Key Only:** `alg=EdDSA`, `iss=https://sarathi.bhiv.internal/authority`, `kid=34c9360e7c217c451550d82a78a2321fbe219e4e8ca7abedbabd64428ec4b164`, `x=-n20blueFa_FLURCtxozlATby0PqafpgQy7b4cR-V8I`.
- **MasterDB Runtime (`auth/service.py:223-224`):** Raises `RuntimeError` in `ENVIRONMENT=production` if `AUTH_SARATHI_PINNED_KEYS` / `AUTH_SARATHI_PINNED_KEYS_PATH` is empty; no runtime JWKS fetching, no fallback test keys.
- **CMO Runtime (`config.py:125`):** Defaults `sarathi_pinned_keys_json` solely to the approved production `34c9360e...` key.
- **Negative Tests:** `test_production_key_isolation_rejects_unknown_throwaway_and_missing_keys` (MasterDB) and `test_trace_id_validation_and_prod_pinned_key_isolation` (CMO) passed.
- **Commit History Secret Scan (`git log origin/main..HEAD -p`):** `MasterDB_HISTORY_SECRET_HITS=0`, `CMO_HISTORY_SECRET_HITS=0`.

---

## 4. Test Evidence Summary

- **MasterDB Signing-Vector, Official Sarathi-Minted Sample & CMO EdDSA Security Suite (`pytest tests/test_cmo_sarathi_eddsa_security.py tests/test_sarathi_eddsa_v15_security.py -v`):** **17 passed in 5.81s**
  - Includes Hemanth's official `sarathi_masterdb_nonprod_samples.json`, `sarathi_masterdb_nonprod_sample.jwt`, and `sarathi_masterdb_nonprod_jwks.json` tested against MasterDB's actual `AuthService.decode_token` at `verify_at_unix=1797243981` (`valid`: ACCEPT, repeated `valid`: REJECT `REPLAY`, `unknown_caller`: REJECT, `wrong_audience`: REJECT, expired at current time: REJECT).
  - Includes byte-for-byte request signature from seed, `decision_hash` & `decision_id` recomputation, and `decision["signature"]["value"]` verification against official throwaway public key `33490a5ee7ce06001b3aea05d80b14dd9082b7731f576bcbb732f515edf4c849`.
- **CMO Outbound Sarathi EdDSA Security Suite (`pytest tests/security/test_sarathi_outbound_eddsa_security.py -v`):** **7 passed in 0.93s**.
- **CMO Full Regression (`pytest -q --tb=short`):** **290 passed, 0 failed in 67.43s**.
- **Isolated Docker PG16 + Contract v1.5 Sarathi E2E (`SARATHI_EDDSA_PG16_E2E_PASSED`):** **6/6 PASS**, `CLEANUP_CTR=0 CLEANUP_VOL=0 CLEANUP_NET=0`.
- **CMO Outbound Sarathi EdDSA Security Suite (`pytest tests/security/test_sarathi_outbound_eddsa_security.py -v`):** **7 passed in 0.93s**.
- **Review Reports:**
  1. `CMO_MASTERDB_EDDSA_IMPLEMENTATION_REPORT.md`
  2. `CMO_MASTERDB_EDDSA_SECURITY_TEST_REPORT.md`
  3. `CMO_MASTERDB_EDDSA_REGRESSION_REPORT.md`
  4. `CMO_MASTERDB_SARATHI_POLICY_PROPOSAL.md`
  5. `CMO_MASTERDB_DEPLOYMENT_SAFEGUARDS_AUDIT.md`
  6. `CMO_MASTERDB_EDDSA_FINAL_CLOSURE_READINESS.md`

---

## 5. Official Non-Prod Sample Fixtures & Future Registration Rule

- **Official Non-Prod Sample Fixtures Integrated:** `tests/fixtures/sarathi_nonprod/` (`sarathi_masterdb_nonprod_samples.json`, `sarathi_masterdb_nonprod_sample.jwt`, `sarathi_masterdb_nonprod_jwks.json`, `verify_sarathi_token_for_masterdb.py`) — test-only fixtures, never trusted in production.
- **Future Registration Requirement (Hemanth):** Before registering any live caller, the key owner and Hemanth must **directly compare all 64 hexadecimal characters** of both public keys and the API-key SHA-256 over an authenticated communication channel; proof of possession alone is insufficient.
