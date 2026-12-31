# CMO–MasterDB Sarathi EdDSA Security Test Report

---

## 1. CMO Security & Contract v1.5 Suite (`11 passed in 8.46s`)

Command:
```text
python -m pytest tests/security/test_sarathi_outbound_eddsa_security.py -v --tb=short
```
Exit Code: `0`

```text
tests/security/test_sarathi_outbound_eddsa_security.py::test_sarathi_token_provider_validates_contract_and_fails_closed PASSED [  9%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_fresh_jti_per_retry_and_no_cross_audience_forwarding PASSED [ 18%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_non_prod_cross_audience_forwarding_blocked PASSED [ 27%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_nf2_validate_records_and_replay_reject_read_policy_and_nf4_finalized_immutable PASSED [ 36%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_contract_v15_11_field_decision_and_signed_request_headers PASSED [ 45%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_multi_request_token_acquisition_for_capability_and_intelligence PASSED [ 54%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_trace_id_validation_and_prod_pinned_key_isolation PASSED [ 63%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_a2_official_signing_vectors_through_cmo_helpers PASSED [ 72%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_a3_real_outbound_http_path_with_mock_transport PASSED [ 81%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_a4_validate_records_single_auth_with_eddsa_and_replay_protection PASSED [ 90%]
tests/security/test_sarathi_outbound_eddsa_security.py::test_section_c_missing_credentials_and_prod_https_config PASSED [100%]
============================= 11 passed in 8.46s ==============================
```

---

## 2. MasterDB Security, Official Sample & Policy Readiness Suite (`20 passed in 12.72s`)

Command:
```text
python -m pytest tests/test_cmo_sarathi_eddsa_security.py tests/test_sarathi_eddsa_v15_security.py -v --tb=short --show-capture=no
```
Exit Code: `0`

- **Official Sarathi-Minted Non-Prod Samples:** Verified by `test_hemanth_official_sarathi_minted_samples_against_masterdb_auth_service` (`tests/test_cmo_sarathi_eddsa_security.py`) using MasterDB's actual `AuthService.decode_token` at `verify_at_unix=1797243981` (accepts entitled caller, rejects replay, unknown caller, `workflow-executor` audience, and real-time `expired` samples).
- **Self-Minted Non-Prod Test:** `test_self_minted_nonprod_sample_jwt_and_jwks` (`tests/test_sarathi_eddsa_v15_security.py`) is distinct from Hemanth's official Sarathi-minted fixtures.
- **Production Policy Gate (`A5`):** `test_a5_production_from_env_ignores_allow_unconfirmed_and_accepts_masterdb_read` verifies `ENVIRONMENT=production` ignores `AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES=true` for all four proposed policies while accepting `masterdb.read@v1`.
- **Section B & C Coverage:** `test_section_b_http_repeated_sub_case_insensitive_and_request_id_and_pravah_scope` and `test_section_c_masterdb_hardening_checks` verify case-insensitive `sub` replay on `POST`/`PATCH /cmo/workflows` and `POST /pravah/events`, `request_id` validation, Pravah topic/entity-type fail-closed checks, explicit `AUTH_ALLOWED_TENANTS_<ID>`, `sarathi:execution_id` limits, missing `exp`/`nbf`/`iat`, premature `nbf`, and production rejection of non-prod issuers/throwaway kids.

```text
======================= 20 passed, 3 warnings in 12.72s =======================
```
