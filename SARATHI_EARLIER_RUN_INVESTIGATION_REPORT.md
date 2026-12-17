# Sarathi Earlier Staging Run Investigation Report (2026-12-17 06:10–06:14 UTC)

**Date:** 2026-12-17  
**Source Evidence:** `task-873.log` (`C:\Users\Microsoft\.gemini\antigravity\brain\0bf20478-8f0f-4186-9660-6e0dbce72210\.system_generated\tasks\task-873.log`)  
**Caller:** `bhiv.masterdb.e2e_client.test.v1` (`X-Sarathi-Issuer-Id: masterdb_e2e_client_test`)

---

## 1. Root Cause of the Earlier Run (`14/18 PASSED`, `4 FAILED`) & Why It Was Repeated

Between `06:10:53Z` and `06:14:xxZ` on `2026-12-17`, our first execution of `run_final_sarathi_staging_e2e.py` (`task-873`) issued **10 Sarathi `/sarathi/enforce` requests** against live `https://sarathi.blackholeinfiverse.com`:
- **Why 4 MasterDB checks failed (`T1a`, `T2a`, `T3`, `T9`):**
  The staging harness's `AUTH_SARATHI_CALLERS_JSON` configured `"allowed_policies": ["masterdb.read@v1"]` but **omitted `"allowed_operations": ["masterdb:read"]`**. As a result, MasterDB fail-closed authorization returned HTTP `403 DENY:SARATHI_POLICY_DENIED: Operation 'masterdb:read' is not permitted for caller 'bhiv.masterdb.e2e_client.test.v1'`.
- **Why replay & negative checks still passed (`T1b`, `T2b`, `T2c`, `T4`, `T5`, `T6`, `T7`, `T8`, `T10`, `T11`):**
  Because `jti` consumption occurred before policy evaluation (or policy mismatch / expiry / Sarathi-side rejection occurred as expected), `14/18` checks passed.
- **Remediation & Repeat Run (`task-899`, `06:16:09Z` – `06:20:43Z`):**
  We added `"allowed_operations": ["masterdb:read"]`, `"roles": ["ecosystem-reader"]`, `"entitlements": ["TANTRA"]` to the test harness's `AUTH_SARATHI_CALLERS_JSON` (and simultaneously hardened `auth/sarathi_registry.py` to derive forbidden service roles from `ADMIN_ROLES | OPERATOR_ROLES`) and re-ran the full suite, achieving **18/18 PASSED**.

---

## 2. Complete Correlation of All 10 Sarathi Calls in the Earlier Run (`task-873`)

Note: `T8` intentionally re-submitted `T1a`'s signed decision (`trace_id=84bfc1cc-e8b4-4e4b-a29b-3db8266753be`) with a new `X-Sarathi-Execution-ID` (`8967196e-b8c8-4c88-be00-4f3e3ef84058`) to verify Sarathi `409 ERR_TANTRA_REPLAY`, so the 10 calls span **9 unique `trace_id`s** (including the 7 positive-issuance `trace_id`s) and **10 unique `X-Sarathi-Execution-ID`s**.

| # | Test ID | `trace_id` | `X-Sarathi-Execution-ID` | JWT `jti` | Sarathi HTTP | MasterDB HTTP & Actual Outcome |
|---|---|---|---|---|---|---|
| 1 | `T1a` | `84bfc1cc-e8b4-4e4b-a29b-3db8266753be` | `967cb032-8741-48e3-a182-b7b67251de09` | `ce5c5222-d57e-40e0-b0b1-1a6a5190d4f2` | `200` | `403` (**FAIL** — missing `allowed_operations` in test harness) |
| 2 | `T2a` | `503ee779-2eda-4a16-8dc7-82aa1bac0fea` | `bc00ecb4-f1f6-4937-bbca-8204dbda0626` | `46c96f0f-210b-4ced-a582-71dff0f179f7` | `200` | `403` (**FAIL** — `DENY:SARATHI_POLICY_DENIED: Operation 'masterdb:read'`) |
| 3 | `T3` | `f60989e4-2c4a-4728-9a87-f804d1c41816` | `7ee3a417-3bbd-4dcd-b9a9-e653bec6e09c` | `26cdd7f2-c978-48ab-89ea-59f07cd0cc07` | `200` | `[401x7, 403]` (**FAIL** — 1st hit `403`, 7 concurrent hits `401` replay) |
| 4 | `T4` | `32efcfda-997d-4c69-bd2b-e621adf2c2d4` | `a8bd6cd0-f081-470d-a093-e3994ebb359a` | `b9db8075-d5bd-44b9-95bd-ab2c3ee17811` | `200` | `403` (**PASS** — `POST /vajra/permissions` rejected) |
| 5 | `T5` | `3ec1a0ae-c96c-4cab-b496-81b1111941a2` | `48dce9f7-1f74-4112-8f9b-6b0b405edbfb` | `e8f32fa9-7826-411c-8431-cf6a42b40b72` | `200` | `403` (**PASS** — `GET /production/audit` rejected) |
| 6 | `T6` | `77f47bb6-0f5f-4a8e-8a17-8c6b4f3f4946` | `54f3d947-dab5-40f9-970c-4791bfaa9ec3` | `N/A` | `403` | `N/A` (**PASS** — `ERR_TANTRA_AUDIENCE_NOT_ALLOWED`) |
| 7 | `T7` | `eb78ccb7-3c23-4091-8818-af46432e853e` | `668d17d8-7865-4955-bf33-93491bf16635` | `N/A` | `200` | `N/A` (**PASS** — `DENY` decision, no token issued) |
| 8 | `T8` | `84bfc1cc-e8b4-4e4b-a29b-3db8266753be` | `8967196e-b8c8-4c88-be00-4f3e3ef84058` | `N/A` | `409` | `N/A` (**PASS** — `ERR_TANTRA_REPLAY` on duplicate `T1a` decision) |
| 9 | `T9` | `078e3c8c-6199-4645-8f7c-a0eb0d810848` | `b6d0bea4-a5c9-434d-9845-13233a201a7f` | `5a754ce7-93ff-4cac-839c-5fa0cb78521d` | `200` | `pre=403, post=401` (**FAIL** on `pre=403`, restart replay `401` worked) |
| 10 | `T10` | `559fc2fb-4573-4f37-be0c-db14014012e9` | `bba082f9-0c88-4a3e-ac66-6927f23d6377` | `3550314a-fe55-47bd-b50d-e4bd79e07f35` | `200` | `401` (**PASS** — expired token rejected) |
