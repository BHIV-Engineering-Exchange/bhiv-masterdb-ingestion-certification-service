# Sarathi v1.5 Latest Contract Compliance Report

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Branch / PR:** `feat/vajra-sarathi-eddsa-auth` (`PR #23`)  
**Contract Reviewed:** `SARATHI_TOKEN_CONSUMER_CONTRACT.md` (v1.5, 2026-12-14) & `REPLY_TO_MASTERDB_V15_LIVE.md` (2026-12-16)  
**Date:** 2026-12-16  

---

## 1. Authoritative Sarathi v1.5 Status (Confirmed by Hemanth)

- **Sarathi v1.5 Live Status:** Live in production since `2026-12-14T11:31Z` (current build since `12:13Z`; healthy on `2026-12-16T04:41Z`).
- **Official Production Signing Key:**
  - `iss`: `https://sarathi.bhiv.internal/authority`
  - `aud`: `masterdb`
  - `kid`: `34c9360e7c217c451550d82a78a2321fbe219e4e8ca7abedbabd64428ec4b164` (`RFC 7638` thumbprint of `x`)
  - `x`: `-n20blueFa_FLURCtxozlATby0PqafpgQy7b4cR-V8I` (`kty=OKP`, `crv=Ed25519`, `alg=EdDSA`)
- **Live `masterdb` Callers:** None registered yet (test caller `bhiv.masterdb.e2e_client.test.v1` pending key-pair + API key hash exchange).

---

## 2. Requirement-by-Requirement Compliance Matrix

| # | Contract Requirement | Status | Supporting Code & Test Evidence |
| --- | --- | --- | --- |
| 1 | EdDSA / Ed25519 signature verification (`alg=EdDSA`, reject `none`/`HS256`/`RS256` on Sarathi issuer) | **PASS** | `auth/service.py` (`_decode_sarathi_eddsa_token`), `tests/test_sarathi_eddsa_v15_security.py` |
| 2 | Pinned `kid -> x` Ed25519 keys, no runtime JWKS fetch, startup RFC 7638 thumbprint validation | **PASS** | `security/public_key.py` (`parse_pinned_ed25519_keys`, `compute_rfc7638_ed25519_thumbprint`) |
| 3 | Official `iss` (`https://sarathi.bhiv.internal/authority`) & `aud` (`masterdb`) | **PASS** | `auth/service.py` (`_SARATHI_DEFAULT_ISSUER`, `_SARATHI_DEFAULT_AUDIENCE`) |
| 4 | Mandatory Sarathi v1.5 claims (`exp`, `nbf`, `iat`, `jti`, `sub`, `sarathi:verdict`, `evaluator_id`, `policy_reference`, `trace_id`, `execution_id`) | **PASS** | `auth/service.py` (`_decode_sarathi_eddsa_token`) |
| 5 | `nbf == iat`, max 60s lifetime (`0 < exp - iat <= 60`), 5s clock leeway | **PASS** | `auth/service.py` (`_SARATHI_MAX_LIFETIME_SECONDS=60`, `_SARATHI_LEEWAY_SECONDS=5`) |
| 6 | Case-sensitive `sarathi:verdict == "ALLOW"` (rejects CET lowercase `allow`) | **PASS** | `auth/service.py` (`payload.get("sarathi:verdict") != "ALLOW"`) |
| 7 | `RateLimitMiddleware` non-destructive token inspection (`consume_replay=False`) | **PASS** | `middleware/rate_limit_middleware.py` (`_extract_key`), verified on `/tantra/capabilities` |
| 8 | Strict `JWT_ALGORITHM` gating (`RS256`, `EdDSA`, `RS256,EdDSA`) + `AUTH_ADMIN_ACTORS` ignored in prod | **PASS** | `auth/service.py`, `security/middleware.py`, `auth/dependencies.py`, `api/vajra.py` |
| 9 | Caller registry keyed by `sarathi:evaluator_id` (no privileged admin roles; fail-closed on missing file) | **PASS** | `auth/sarathi_registry.py` (`SarathiCallerRegistry`, `_FORBIDDEN_SERVICE_ROLES`) |
| 10 | Route policy, operation & write-decision `sub` enforcement (unmapped routes denied for service identities) | **PASS** | `auth/dependencies.py` (`_enforce_sarathi_service_policy`), `auth/sarathi_replay.py` (`record_write_decision`) |
| 11 | Persistent atomic `jti` + lowercase write `decision_sub` replay store (refuses SQLite in prod with Sarathi enabled) | **PASS** | `auth/sarathi_replay.py`, `auth/service.py` |
| 12 | VAJRA human-user vs. service identity separation + Pravesh SSO verification | **PASS** | `api/vajra.py` (`_require_owner_or_admin`, `_resolve_verified_pravesh_username`) |
| 13 | Governance authorization remediation + `POST /bcaes/convergence/{object_id}` auth gate | **PASS** | `governance/security/middleware.py`, `api/governance.py`, `main.py` |
| 14 | Official non-prod decision & signed-request test vectors verified offline | **PASS** | `tests/test_sarathi_eddsa_v15_security.py::test_official_nonprod_decision_and_signed_request_vectors` |
| 15 | Live Sarathi v1.5 token issuance & MasterDB E2E | **BLOCKED** | Pending MasterDB test-caller key generation & Hemanth registration |
| 16 | RS256 test token for Kavya (legacy RS256 path) | **BLOCKED** | No authorized RSA signing-key custodian or RS256 issuance procedure in Sarathi v1.5 |

---

## 3. Policy Reference Matrix (`auth/sarathi_registry.py`)

Hemanth confirmed Sarathi does not validate policy names and copies `policy_reference` unchanged into `sarathi:policy_reference`. `POLICY_OPERATION_MAP` remains MasterDB's own switch:
- **Confirmed (`confirmed=True`):** `masterdb.read@v1` → `masterdb:read` (read-only).
- **Fail-Closed (`confirmed=False` until Kavy approves enabling):** `masterdb.vajra.read@v1`, `masterdb.vajra.write@v1`, `masterdb.vajra.audit.read@v1`, `masterdb.vajra.audit.write@v1`, `masterdb.vajra.permissions.read@v1`, `masterdb.vajra.permissions.write@v1`, `masterdb.tantra.read@v1`, `masterdb.capabilities.read@v1`.
