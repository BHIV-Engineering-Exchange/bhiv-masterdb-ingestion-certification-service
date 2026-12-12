# MASTERDB VANA Read-Only Authentication & RBAC Test Report

**Document Identifier:** `EVID-MASTERDB-VANA-TEST-001`  
**Execution Timestamp:** 2026-11-18  
**Environment:** Test Environment (Python 3.14.6, Pytest 9.0.3, FastAPI TestClient)  
**Target Subsystem:** Capability Catalog Authentication & Scope Enforcement (`GET /capabilities`)  

---

## 1. Lifecycle Status Matrix

| Dimension | Implemented | Tested Locally | Deployed | Verified in Production | Pending Approval |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Acceptance Matrix Tests (10 Scenarios)** | **YES** | **YES (10/10 PASS)** | NO | NO | YES |
| **RBAC Regression (ADMIN, FOREST_OFFICER, FIELD_AGENT)** | **YES** | **YES (3/3 PASS)** | NO | NO | YES |
| **Capability Sub-Resource Protection** | **YES** | **YES (2/2 PASS)** | NO | NO | YES |
| **Auth & Security Regression Suites (115 Tests)** | **YES** | **YES (115/115 PASS)**| NO | NO | YES |
| **Overall Execution Result** | **YES** | **130 PASSED (0 FAIL)**| NO | NO | YES |

---

## 2. Dedicated VANA Read-Only Acceptance Test Matrix

Automated test module: `tests/test_vana_readonly_auth.py` (15 test cases):

| # | Test Scenario | Request Under Test | Expected Result | Actual Result | Status |
|---|---|---|:---:|:---:|:---:|
| 1 | **No Bearer token** | `GET /capabilities` (no Authorization header) | 401 Unauthorized | HTTP 401 (`DENY:MISSING_IDENTITY`) | **PASS** |
| 2 | **Invalid token** | `GET /capabilities` (tampered token string) | 401 Unauthorized | HTTP 401 (`DENY:INVALID_CREDENTIALS`) | **PASS** |
| 3 | **Expired token** | `GET /capabilities` (expired 10m ago) | 401 Unauthorized | HTTP 401 (`Token has expired.`) | **PASS** |
| 4 | **Valid VANA read-only token** | `GET /capabilities` (`masterdb:capabilities:read`) | 200 OK | HTTP 200 (Capability catalog returned; no secrets) | **PASS** |
| 5 | **Valid token without required scope** | `GET /capabilities` (`unrelated:other:scope`) | 403 Forbidden | HTTP 403 (`DENY:INSUFFICIENT_SCOPE`) | **PASS** |
| 6 | **VANA token POST request** | `POST /capabilities` with VANA read-only token | 403 Forbidden | HTTP 403 (`Only bhiv-admin may register capabilities.`) | **PASS** |
| 7 | **VANA token PUT request** | `PUT /capabilities` with VANA read-only token | 403 or 405 | HTTP 405 Method Not Allowed | **PASS** |
| 8 | **VANA token DELETE request** | `DELETE /capabilities` with VANA read-only token | 403 or 405 | HTTP 405 Method Not Allowed | **PASS** |
| 9 | **VANA token accessing admin endpoint** | `GET /admin/configuration` with VANA token | 403 Forbidden | HTTP 403 (`DENY:INSUFFICIENT_ROLE`) | **PASS** |
| 10a| **Revoked token (by JTI)** | `GET /capabilities` after `auth_service.revoke_token(jti)` | 401 Unauthorized | HTTP 401 (`Token has been revoked.`) | **PASS** |
| 10b| **Revoked token (by token hash)** | `GET /capabilities` after `auth_service.revoke_token(token)` | 401 Unauthorized | HTTP 401 (`Token has been revoked.`) | **PASS** |
| 11 | **ADMIN role regression** | `GET /capabilities` & `GET /admin/configuration` | 200 OK | HTTP 200 on both endpoints | **PASS** |
| 12 | **FOREST_OFFICER regression** | `GET /capabilities` vs `POST /capabilities` & `/admin` | 200 (Read) / 403 (Write) | HTTP 200 on GET; HTTP 403 on POST and Admin | **PASS** |
| 13 | **FIELD_AGENT regression** | `GET /capabilities` without read scope | 403 Forbidden | HTTP 403 (`DENY:INSUFFICIENT_SCOPE`) | **PASS** |
| 14 | **Capability Sub-resources** | `GET /capabilities/{id}/contract`, `/versions` | 200 OK | HTTP 200 (Metadata & Contract resolved) | **PASS** |

---

## 3. Full Regression Suite Execution Evidence

### 3.1 VANA Read-Only Test Suite
```text
pytest -W ignore tests/test_vana_readonly_auth.py -v
============================= test session starts =============================
platform win32 -- Python 3.14.6, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\desktop\Desktop\masterdb-ingestion-certification-service
collected 15 items

tests/test_vana_readonly_auth.py::test_1_no_bearer_token_returns_401 PASSED       [  6%]
tests/test_vana_readonly_auth.py::test_2_invalid_token_returns_401 PASSED        [ 13%]
tests/test_vana_readonly_auth.py::test_3_expired_token_returns_401 PASSED        [ 20%]
tests/test_vana_readonly_auth.py::test_4_valid_vana_readonly_token_returns_200 PASSED [ 26%]
tests/test_vana_readonly_auth.py::test_5_valid_token_without_required_scope_returns_403 PASSED [ 33%]
tests/test_vana_readonly_auth.py::test_6_vana_token_post_request_rejected PASSED [ 40%]
tests/test_vana_readonly_auth.py::test_7_vana_token_put_request_rejected PASSED  [ 46%]
tests/test_vana_readonly_auth.py::test_8_vana_token_delete_request_rejected PASSED [ 53%]
tests/test_vana_readonly_auth.py::test_9_vana_token_accessing_admin_endpoint_returns_403 PASSED [ 60%]
tests/test_vana_readonly_auth.py::test_10_revoked_token_returns_401 PASSED       [ 66%]
tests/test_vana_readonly_auth.py::test_10b_revoked_token_by_token_string_returns_401 PASSED [ 73%]
tests/test_vana_readonly_auth.py::test_11_admin_permissions_continue_working PASSED [ 80%]
tests/test_vana_readonly_auth.py::test_12_forest_officer_permissions_continue_working PASSED [ 86%]
tests/test_vana_readonly_auth.py::test_13_field_agent_permissions_restricted PASSED [ 93%]
tests/test_vana_readonly_auth.py::test_14_vana_token_can_access_capability_sub_resources PASSED [100%]

============================= 15 passed in 13.68s =============================
```

### 3.2 Capability & VANA Integration Regression Suites
```text
pytest -W ignore tests/test_capability_discovery.py tests/test_fixed_test_identity_boundary.py \
  tests/test_capability_contract.py tests/test_capability_authorization.py \
  tests/test_vana_integration.py -q
.................................................................        [100%]
============================= 65 passed in 61.62s =============================
```

### 3.3 Auth Service & Authorization Boundary Suites
```text
pytest -W ignore tests/test_auth_service.py tests/test_t2_authorization.py -q
..................                                                       [100%]
============================= 18 passed in 13.32s =============================
```

### 3.4 Authentication Security Hardening Suite
```text
pytest -W ignore tests/test_authentication_security.py -q
................................                                         [100%]
============================= 32 passed in 22.98s =============================
```

---

## 4. Test Summary & Regression Proof
- **Total Tests Executed:** 130
- **Total Tests Passed:** 130
- **Total Tests Failed:** 0
- **Regressions Introduced:** 0
- **Security Invariants Maintained:**
  1. No unauthenticated user can discover the capability catalog (401).
  2. No token lacking `masterdb:capabilities:read` can discover the capability catalog (403).
  3. No read-only VANA token can register or mutate capabilities (403/405).
  4. No read-only VANA token can access administrative endpoints (403).
  5. Expired and revoked tokens immediately fail closed (401).
