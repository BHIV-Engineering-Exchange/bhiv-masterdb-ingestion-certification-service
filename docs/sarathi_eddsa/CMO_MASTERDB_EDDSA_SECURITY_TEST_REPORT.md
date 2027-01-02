# CMO–MasterDB Sarathi EdDSA Security Test Report

---

## 1. CMO Security & Contract v1.5 Suite (`12 passed in 10.92s`)

Command:
```text
python -m pytest tests/security/test_sarathi_outbound_eddsa_security.py -v --tb=short
```
Exit Code: `0`

```text
tests/security/test_sarathi_outbound_eddsa_security.py::test_sarathi_token_provider_validates_contract_and_fails_closed PASSED [  8%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_fresh_jti_per_retry_and_no_cross_audience_forwarding PASSED [ 16%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_non_prod_cross_audience_forwarding_blocked PASSED [ 25%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_nf2_validate_records_and_replay_reject_read_policy_and_nf4_finalized_immutable PASSED [ 33%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_contract_v15_11_field_decision_and_signed_request_headers PASSED [ 41%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_multi_request_token_acquisition_for_capability_and_intelligence PASSED [ 50%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_trace_id_validation_and_prod_pinned_key_isolation PASSED [ 58%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_a2_official_signing_vectors_through_cmo_helpers PASSED [ 66%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_a3_real_outbound_http_path_with_mock_transport PASSED [ 75%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_a4_validate_records_single_auth_with_eddsa_and_replay_protection PASSED [ 83%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_section_c_missing_credentials_and_prod_https_config PASSED [ 91%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_section_c_patch_input_hash_and_error_refusal_logging PASSED [100%]

============================= 12 passed in 10.92s =============================
```

- **A3 Real Outbound Adapter + HTTP Path (`test_a3_real_outbound_http_path_with_mock_transport`):** Exercises `MasterDBPersistenceAdapter` (`get_capability_contract` and `create_remote_workflow`) over `httpx.MockTransport` for `409 ERR_TANTRA_REPLAY` and `403` refusals (asserting 0 MasterDB calls and `SARATHI_AUTH_FAILED` / `synced is False`), verifies the full `X-Sarathi-*` header set and `X-API-Key`, and independently verifies `X-Sarathi-Body-Signature` over `request.content + b"\x1e" + nonce + b"\x1e" + timestamp + b"\x1e" + issuer_id`.
- **Section C Outbound Hardening (`test_section_c_missing_credentials_and_prod_https_config`, `test_section_c_patch_input_hash_and_error_refusal_logging`):** Verifies `PATCH /cmo/workflows/{request_id}` `input_hash` binding, `error`-first Sarathi refusal code logging, production HTTPS enforcement inside `acquire_token`, and explicit `SARATHI_EVALUATOR_ID`/`SARATHI_ISSUER_ID` env requirements.

---

## 2. MasterDB Security, Official Sample & Policy Readiness Suite (`20 passed, 4 warnings in 26.89s`)

Command:
```text
python -m pytest tests/test_cmo_sarathi_eddsa_security.py tests/test_sarathi_eddsa_v15_security.py -v --tb=short --show-capture=no
```
Exit Code: `0`

- **Official Sarathi-Minted Non-Prod Samples:** Verified by `test_hemanth_official_sarathi_minted_samples_against_masterdb_auth_service` (`tests/test_cmo_sarathi_eddsa_security.py`) using MasterDB's actual `AuthService.decode_token` at `verify_at_unix=1797243981` (accepts entitled caller, rejects replay, unknown caller, `workflow-executor` audience, and real-time `expired` on both `valid` and `unknown_caller` samples).
- **Self-Minted Non-Prod Test:** `test_self_minted_nonprod_sample_jwt_and_jwks` (`tests/test_sarathi_eddsa_v15_security.py`) is distinct from Hemanth's official Sarathi-minted fixtures.
- **Production Policy Gate (`A5`):** `test_a5_production_from_env_ignores_allow_unconfirmed_and_accepts_masterdb_read` verifies `ENVIRONMENT=production` ignores `AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES=true` for all four proposed policies while accepting `masterdb.read@v1`.
- **Caller Entitlement Env (`A6`) & Section B/C Coverage:** `test_auth_entitled_apps_env_enforced_when_registry_entitlements_empty`, `test_section_b_http_repeated_sub_case_insensitive_and_request_id_and_pravah_scope`, and `test_section_c_masterdb_hardening_checks` verify `AUTH_ENTITLED_APPS_<ID>` enforcement even when the caller record omits `CMO_AGENT` (403 on `/cmo/workflows`), case-insensitive `sub` replay (`DENY:REPLAY`) without state mutation on `POST`/`PATCH /cmo/workflows` and `POST /pravah/events` plus independent `jti` replay, unstripped `request_id` validation (`422` on body and `PATCH` path), Pravah topic/entity-type fail-closed checks (`403 DENY:PRAVAH_TOPIC_FORBIDDEN` and `403 DENY:PRAVAH_SCOPE_NOT_CONFIGURED`), required `sarathi:trace_id` and `sarathi:execution_id` claims, and production rejection of `https://sarathi.nonprod.invalid/authority` and throwaway kids.

```text
======================= 20 passed, 4 warnings in 26.89s =======================
```
