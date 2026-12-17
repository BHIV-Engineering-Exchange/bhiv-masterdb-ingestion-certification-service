# Sarathi Audit Correlation Report (Final Staging Verification)

**Prepared For:** Hemanth (Sarathi Authority Owner) & Kavy (MasterDB Governance Owner)  
**Hemanth Sign-Off Status:** **FINAL SECURITY & AUDIT SIGN-OFF RECORDED for PR #25 @ commit `24d3ee5`** (referencing `REPLY_TO_HARIOM_FINAL_SIGNOFF_24d3ee5.md`)
**Verification Window:** `2026-12-17T06:16:09Z` – `2026-12-17T06:20:43Z` (after Sarathi `X-Sarathi-Execution-ID` audit correlation deployment at `2026-12-17T05:38:00Z`)  
**Sarathi Endpoint:** `POST https://sarathi.blackholeinfiverse.com/sarathi/enforce`  
**Caller:** `evaluator_id=bhiv.masterdb.e2e_client.test.v1`, `X-Sarathi-Issuer-Id=masterdb_e2e_client_test`  
**Clock Skew Measured:** `+29.162s` (`Sarathi Date: Thu, 17 Dec 2026 06:16:31 GMT` vs local Windows clock)

---

## Live Sarathi Request & MasterDB Audit Correlation Table

Every independent `/sarathi/enforce` request used a fresh `trace_id` and `X-Sarathi-Execution-ID`, except `T8` (intentional duplicate-decision replay of `T1a`'s signed decision with a new `X-Sarathi-Execution-ID`) and `T1b`/`T2b`/`T2c` (intentional MasterDB JWT replay using the already-issued token from `T1a`/`T2a`). Zero raw JWTs, API keys, or private keys appear below.

| Test ID | UTC Timestamp | `trace_id` | `X-Sarathi-Execution-ID` | JWT `jti` | Sarathi HTTP | MasterDB Endpoint & HTTP | Expected | Actual | Status |
|---|---|---|---|---|---|---|---|---|---|
| `T0a` | `2026-12-17T06:16:09Z` | `N/A` | `N/A` | `N/A` | `N/A` | `GET /docs & /openapi.json (:8000)` -> `200 / 200` | `200 / 200` | `docs=200, openapi=200` | **PASS** |
| `T0b` | `2026-12-17T06:16:10Z` | `N/A` | `N/A` | `N/A` | `N/A` | `GET /docs & /openapi.json (:8001)` -> `200 / 200` | `200 / 200` | `docs=200, openapi=200` | **PASS** |
| `T1a` | `2026-12-17T06:16:10Z` | `ebfdd4c1-d221-43db-a9f0-e8e05df5514c` | `1b680dfe-0121-4658-9b0e-224c2e88edf2` | `a3e440f0-aa28-4a8e-beb2-190c0b941dd7` | `200` | `GET /production/health (:8000)` -> `200` | `200` | `200 actor=bhiv.masterdb.e2e_client.test.v1` | **PASS** |
| `T1b` | `2026-12-17T06:16:10Z` | `ebfdd4c1-d221-43db-a9f0-e8e05df5514c` | `1b680dfe-0121-4658-9b0e-224c2e88edf2` | `a3e440f0-aa28-4a8e-beb2-190c0b941dd7` | `reuse(200)` | `GET /production/health (:8000)` -> `401` | `401` | `401 DENY:REPLAY` | **PASS** |
| `T2a` | `2026-12-17T06:16:38Z` | `ae99c65b-5e02-4265-8487-ffd6d722e8ee` | `ad83fa26-0741-40da-9532-f3b58381b53a` | `44b39552-401b-4e69-a10a-b81561c703a2` | `200` | `GET /tantra/capabilities (:8000)` -> `200` | `200` | `200` | **PASS** |
| `T2b` | `2026-12-17T06:16:38Z` | `ae99c65b-5e02-4265-8487-ffd6d722e8ee` | `ad83fa26-0741-40da-9532-f3b58381b53a` | `44b39552-401b-4e69-a10a-b81561c703a2` | `reuse(200)` | `GET /tantra/capabilities (:8000)` -> `401` | `401` | `401 DENY:REPLAY` | **PASS** |
| `T2c` | `2026-12-17T06:16:38Z` | `ae99c65b-5e02-4265-8487-ffd6d722e8ee` | `ad83fa26-0741-40da-9532-f3b58381b53a` | `44b39552-401b-4e69-a10a-b81561c703a2` | `reuse(200)` | `GET /tantra/capabilities (:8001)` -> `401` | `401` | `401 DENY:REPLAY` | **PASS** |
| `T3` | `2026-12-17T06:17:07Z` | `31c9c1ff-bf11-4b46-97ee-a32a00c46308` | `c94a7ad1-e6a9-453d-9ca2-901e9bef641e` | `9b448eab-21c6-422d-b66c-c426eb004a4b` | `200` | `GET /tantra/capabilities (:8000/:8001)` -> `[200, 401x7]` | `[200, 401x7]` | `[200, 401, 401, 401, 401, 401, 401, 401]` | **PASS** |
| `T4` | `2026-12-17T06:17:35Z` | `c87aa0c2-709e-4e0a-b084-bdee3830a47e` | `0ca1fb14-8b67-48bb-9f58-a2ba8e435711` | `b3feb8d3-6436-4291-a989-191d4f9de7da` | `200` | `POST /vajra/permissions (:8000)` -> `403` | `403 DENY:POLICY_MISMATCH` | `403 DENY:POLICY_MISMATCH` | **PASS** |
| `T5` | `2026-12-17T06:18:04Z` | `78e50277-a352-4518-bc5b-4e36edb4d0bb` | `9e5719cb-3578-437b-a5ab-3a3f89bfc04b` | `266671ad-d6e2-4ca9-abc2-f6597a077930` | `200` | `GET /production/audit (:8000)` -> `403` | `403 DENY:POLICY_MISMATCH` | `403 DENY:POLICY_MISMATCH` | **PASS** |
| `T6` | `2026-12-17T06:18:32Z` | `19eb2f1d-310b-4ec4-8688-945c6e908fdb` | `1d920706-1e38-49f1-8f63-6bba4de65558` | `N/A` | `403` | `N/A` | `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED` | `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED` | **PASS** |
| `T7` | `2026-12-17T06:18:32Z` | `121b148d-fdc4-47bf-9e93-dc0ff3dc202d` | `594a5f4e-6f70-499b-a18e-178212529555` | `N/A` | `200` | `N/A (no token issued)` | `No token issued` | `status=200 has_token=False` | **PASS** |
| `T8` | `2026-12-17T06:18:33Z` | `ebfdd4c1-d221-43db-a9f0-e8e05df5514c` | `c5c03800-7c34-445c-a6b5-427f9161e847` | `N/A` | `409` | `N/A` | `409 ERR_TANTRA_REPLAY` | `409 ERR_TANTRA_REPLAY` | **PASS** |
| `T9` | `2026-12-17T06:18:33Z` | `ba30b0f8-b55f-41d3-a8eb-f744e8af3a87` | `4779040f-2eaa-4807-af57-1c799c997239` | `61da27cf-6d03-4877-8e77-468787c7be27` | `200` | `GET /production/health (:8000)` -> `pre=200, post=401` | `pre=200, post=401` | `pre=200, post=401` | **PASS** |
| `T10` | `2026-12-17T06:19:06Z` | `3fe49daf-c344-41d2-b6f8-64ec1f9893db` | `4b98a81f-3178-4bcf-8f12-07cbd6f14a1b` | `fb9b9016-8e60-4f5c-ba0e-ecc7ec20f642` | `200` | `GET /tantra/capabilities (:8000)` -> `401` | `401 (expired)` | `401 expired` | **PASS** |
| `T11a` | `2026-12-17T06:20:42Z` | `N/A` | `N/A` | `rs256-jti-ff0bd6a4896148efb06b4b10a16e0834` | `N/A (local RS256)` | `GET /tantra/capabilities (:8000)` -> `200` | `200` | `200` | **PASS** |
| `T11b-1` | `2026-12-17T06:20:42Z` | `N/A` | `N/A` | `rs256-jti-9f60c86f5b9e4553a52fce44d1aa8377` | `N/A (local RS256)` | `GET /tantra/capabilities (:8000)` -> `401` | `401` | `401 privileged role rejected (FOREST_OFFICER)` | **PASS** |
| `T11b-2` | `2026-12-17T06:20:43Z` | `N/A` | `N/A` | `rs256-jti-4d1ce61a68d64c3891bc68c48c9ce56c` | `N/A (local RS256)` | `GET /tantra/capabilities (:8000)` -> `401` | `401` | `401 privileged role rejected (Admin)` | **PASS** |

---

## Earlier Diagnostic Run (`2026-12-17T06:10:53Z` – `06:14:xxZ`, `14/18 PASSED`)

The earlier run (`task-873.log`) issued 10 Sarathi `/sarathi/enforce` calls and was repeated because `AUTH_SARATHI_CALLERS_JSON` in the test harness omitted `"allowed_operations": ["masterdb:read"]`, causing `T1a`, `T2a`, `T3`, and `T9` to fail with `403 DENY:SARATHI_POLICY_DENIED`. See [SARATHI_EARLIER_RUN_INVESTIGATION_REPORT.md](SARATHI_EARLIER_RUN_INVESTIGATION_REPORT.md) for the full 10-call correlation table (`84bfc1cc...`, `503ee779...`, `f60989e4...`, `32efcfda...`, `3ec1a0ae...`, `77f47bb6...`, `eb78ccb7...`, `078e3c8c...`, `559fc2fb...`).
