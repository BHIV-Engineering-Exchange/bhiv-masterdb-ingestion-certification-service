# CMO–MasterDB Sarathi EdDSA Consolidated Evidence Index

**Sarathi Production Reference:** `https://sarathi.blackholeinfiverse.com`, commit `f0d28e3` (Contract v1.5).

---

## 1. Four Integration Points (Verified File Paths, Line Numbers & Evidence)

| # | Integration Point | Exact File & Line Numbers | Evidence / Status |
|---|---|---|---|
| 1 | Correct `/tantra/capabilities` paths & `masterdb.read@v1` | `src/evidence_rag/api/masterdb_client.py` lines `398`, `417`, `496`, `539` | **VERIFIED** (`test_multi_request_token_acquisition_for_capability_and_intelligence`). |
| 2 | Fresh Sarathi token for every MasterDB request & retry | `src/evidence_rag/api/sarathi_token_provider.py` (`build_signed_enforce_request`, `acquire_token`); `masterdb_client.py` (`_request` `header_factory`) | **VERIFIED** (`test_a3_real_outbound_http_path_with_mock_transport`, `test_fresh_jti_per_retry_and_no_cross_audience_forwarding`). |
| 3 | Single authoritative `AUTH_ENTITLED_APPS_<EVALUATOR_ID>` enforcement | `api/cmo.py` lines `46`–`55`; `services/capability_registry_service.py` lines `160`–`198` | **VERIFIED** (`test_auth_entitled_apps_env_enforced_when_registry_entitlements_empty` + `test_section_b_http_repeated_sub_case_insensitive_and_request_id_and_pravah_scope`). |
| 4 | `trace_id` & `execution_id` validation (`[A-Za-z0-9._:/-]`, max 128 chars) | `src/evidence_rag/api/sarathi_token_provider.py` line `26`, `183`; `auth/service.py` line `62`, `626`–`627` | **VERIFIED** (`test_trace_id_validation_and_prod_pinned_key_isolation`, `test_section_c_masterdb_hardening_checks`). |

---

## 2. Four Proposed Policies & Production-Disable Mechanism

Defined in `auth/sarathi_registry.py` (`POLICY_OPERATION_MAP`):

| Policy Reference | Operation | Bound Routes | Production Disable Mechanism |
|---|---|---|---|
| `masterdb.cmo.workflows.read@v1` | `cmo:workflows:read` | `GET /cmo/workflows`, `GET /cmo/workflows/{request_id}` | `confirmed: False`; `ENVIRONMENT=production` ignores `AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES` (`test_a5_production_from_env_ignores_allow_unconfirmed_and_accepts_masterdb_read`). |
| `masterdb.cmo.workflows.write@v1` | `cmo:workflows:write` | `POST /cmo/workflows`, `PATCH /cmo/workflows/{request_id}` | `confirmed: False` (same fail-closed mechanism). |
| `masterdb.pravah.events.write@v1` | `pravah:events:write` | `POST /pravah/events` (`api/pravah.py:79-94`) | `confirmed: False` (same fail-closed mechanism; enforces per-caller `allowed_topics` and `allowed_entity_types`). |
| `masterdb.pravah.ledger.read@v1` | `pravah:ledger:read` | `GET /pravah/ledger`, `GET /pravah/events/{id}`, `GET /pravah/state/{id}` | `confirmed: False`; routes currently require no token pending Kavy's decision. |

---

## 3. Production Key Isolation & Secret-Scanning Evidence

- **Approved Production Sarathi Key:** `alg=EdDSA`, `iss=https://sarathi.bhiv.internal/authority`, `kid=34c9360e7c217c451550d82a78a2321fbe219e4e8ca7abedbabd64428ec4b164`, `x=-n20blueFa_FLURCtxozlATby0PqafpgQy7b4cR-V8I`.
- **MasterDB Runtime (`auth/service.py`):** Fails closed in `ENVIRONMENT=production` if `AUTH_SARATHI_PINNED_KEYS` is empty or if exact non-prod issuer `https://sarathi.nonprod.invalid/authority` or throwaway kid `619dc8d1...` is configured.
- **CMO Outbound Pinning:** Outbound `SarathiTokenProvider` runs with `verify_pinned_signature=False` by default in production and relies on MasterDB's verification.
- **Review Reports:** `CMO_MASTERDB_EDDSA_IMPLEMENTATION_REPORT.md`, `CMO_MASTERDB_EDDSA_SECURITY_TEST_REPORT.md`, `CMO_MASTERDB_EDDSA_REGRESSION_REPORT.md`, `CMO_MASTERDB_SARATHI_POLICY_PROPOSAL.md`, `CMO_MASTERDB_DEPLOYMENT_SAFEGUARDS_AUDIT.md`, `CMO_MASTERDB_EDDSA_FINAL_CLOSURE_READINESS.md`.
