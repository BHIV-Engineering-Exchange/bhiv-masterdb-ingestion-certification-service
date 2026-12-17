# Sarathi Live Audit Correlation Report (For Hemanth)

**Caller (`evaluator_id`):** `bhiv.masterdb.e2e_client.test.v1`  
**Key ID (`key_id`):** `bhiv.masterdb.e2e_client.test.v1#k1`  
**`X-Sarathi-Issuer-Id`:** `masterdb_e2e_client_test`  
**Sarathi Endpoint:** `POST https://sarathi.blackholeinfiverse.com/sarathi/enforce`  
**Date:** 2026-12-16 (UTC)  

> **Security Note:** No raw JWTs, private keys, or API keys are included in this correlation log.

| Test Case | UTC Timestamp | `trace_id` | `X-Sarathi-Execution-ID` | Sarathi HTTP | MasterDB Endpoint | MasterDB HTTP | Expected | Actual | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1a: Fresh token `GET /production/health` (A) | `2026-12-16T08:11:44Z` | `897dcd40-831d-4725-bbb6-53bd0177b63a` | `00b034c3-8335-47e1-8ee4-0a65652707df` | `200` | `GET /production/health (:8000)` | `200` | `200` | `200` (`actor=bhiv.masterdb.e2e_client.test.v1`) | **PASS** |
| T1b: Same-instance replay `GET /production/health` (A) | `2026-12-16T08:11:44Z` | `897dcd40-831d-4725-bbb6-53bd0177b63a` | `00b034c3-8335-47e1-8ee4-0a65652707df` | `reuse(200)` | `GET /production/health (:8000)` | `401` | `401` | `401 DENY:REPLAY` | **PASS** |
| T2a: Fresh token `GET /tantra/capabilities` (A) | `2026-12-16T08:12:11Z` | `c1c0b907-d39f-4997-91de-c2424fe1b8b4` | `19ffdc2a-6265-41f5-8445-e108eeff70ed` | `200` | `GET /tantra/capabilities (:8000)` | `200` | `200` | `200` (`13` capabilities) | **PASS** |
| T2b: Same-instance replay `GET /tantra/capabilities` (A) | `2026-12-16T08:12:11Z` | `c1c0b907-d39f-4997-91de-c2424fe1b8b4` | `19ffdc2a-6265-41f5-8445-e108eeff70ed` | `reuse(200)` | `GET /tantra/capabilities (:8000)` | `401` | `401` | `401 DENY:REPLAY` | **PASS** |
| T2c: Cross-instance replay `GET /tantra/capabilities` (B) | `2026-12-16T08:12:11Z` | `c1c0b907-d39f-4997-91de-c2424fe1b8b4` | `19ffdc2a-6265-41f5-8445-e108eeff70ed` | `reuse(200)` | `GET /tantra/capabilities (:8001)` | `401` | `401` | `401 DENY:REPLAY` | **PASS** |
| T3: Concurrent 8-thread race (A & B) | `2026-12-16T08:12:38Z` | `197e2f49-0e79-42e0-ab40-7f8d9629111b` | `8bbb4dd6-d585-47a3-ad4b-cb2c9d7cfb15` | `200` | `GET /tantra/capabilities (:8000/:8001)` | `[200, 401x7]` | `[200, 401x7]` | `[200, 401, 401, 401, 401, 401, 401, 401]` | **PASS** |
| T4: Valid `masterdb.read@v1` on `POST /vajra/permissions` | `2026-12-16T08:13:06Z` | `c6f21ba1-3173-474f-b0fd-e743477a378b` | `0ca30c42-cc69-4ea0-98b8-ee58f80ebc45` | `200` | `POST /vajra/permissions (:8000)` | `403` | `403 DENY:POLICY_MISMATCH` | `403 DENY:POLICY_MISMATCH` | **PASS** |
| T5: Wrong audience (`workflow-executor`) | `2026-12-16T08:13:33Z` | `c66eb429-f484-44b3-bd9b-eacab42921ae` | `d101c729-e642-4050-9c40-24f8d7e86b12` | `403` | `N/A` | `N/A` | `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED` | `403 ERR_TANTRA_AUDIENCE_NOT_ALLOWED` | **PASS** |
| T6: `DENY` decision | `2026-12-16T08:13:34Z` | `591bd543-cfe9-4b21-b2c4-8f9ff83c4513` | `dda9f53c-4de8-4807-87f2-27a4ef97ab38` | `200` | `N/A` | `N/A` | No token issued | `has_token=False` | **PASS** |
| T7: Duplicate decision replay at Sarathi | `2026-12-16T08:13:35Z` | `897dcd40-831d-4725-bbb6-53bd0177b63a` | `0af017d0-d9f3-4e57-98b4-21ec6c342fb6` | `409` | `N/A` | `N/A` | `409 ERR_TANTRA_REPLAY` | `409 ERR_TANTRA_REPLAY` | **PASS** |
| T8: Expired token (`>60s`) at MasterDB | `2026-12-16T08:13:35Z` | `d2c6dc39-f7b1-4dd6-85c9-35b16de53046` | `44976f1a-2358-4ee1-9ea1-07b35af5e678` | `200` | `GET /tantra/capabilities (:8000)` | `401` | `401 (expired)` | `401 Sarathi token is expired or not yet valid.` | **PASS** |
| T9: Restart replay persistence (A pre/post restart) | `2026-12-16T09:06:48Z` | `930bccdf-9392-47aa-aa4f-872f0719f79a` | `004af83b-af7e-45b8-847e-87e9e1fd03b1` | `200` | `GET /production/health (:8000)` | `200` → `401` | `200` then `401` | `200` pre-restart, `401 DENY:REPLAY` post-restart | **PASS** |

---

## Seven Additional Trace IDs Accounted For (2026-12-16 UTC)

Verified from local execution logs (`task-249.log`, `run_live_sarathi_e2e.py`, and Swagger UI CDP runs):

| Sarathi Time (UTC) | `trace_id` | Verified Origin | Reached MasterDB? |
| --- | --- | --- | --- |
| `07:45:39` | `1d6b05cb-5d6e-4d54-9470-85ed92953069` | Initial `run_live_sarathi_e2e.py` run before `leeway=5` / clock-skew wait (`ImmatureSignatureError` locally due to 28.6s OS clock lag) | No |
| `07:46:00` | `9915f15b-bf4f-469c-9bb8-5eeffd2f5d7c` | Second `run_live_sarathi_e2e.py` run with `leeway=5` before clock-skew wait (`ImmatureSignatureError` locally) | No |
| `08:16:52` | `3d159dad-ee94-4b7f-acf0-f0e6c5b1e052` | Swagger UI CDP run (`task-282` / `task-249.log` at `13:46:51 IST`) — `GET /production/health` `200` + replay `401` (`swagger_p13_health_200.png`, `swagger_p13_replay_401.png`) | Yes (`200` → `401`) |
| `08:17:22` | `0b3fc677-d1d0-4ef9-9d91-9333f0eeb5f0` | Swagger UI CDP run (`task-282`) second token acquisition before `authorize_bearer` modal timeout | No |
| `08:18:32` | `46443dde-18e2-4158-b94f-11cdafe1456b` | Swagger UI CDP retry (`task-288`) before `/tantra/capabilities` selector timeout | No |
| `08:19:27` | `f99b2631-a93c-4f62-990a-5e7bc99a6765` | Swagger UI CDP retry (`task-293`) before `/tantra/capabilities` selector timeout | No |
| `08:20:42` | `a472bf92-8c5f-4dec-b6c2-ac3aa5f7c8b2` | Swagger UI CDP retry (`task-300`) before `/tantra/capabilities` selector timeout | No |

**Clock Drift Note:** `w32tm /query /status` on the local Windows test host returned `The service has not been started. (0x80070426)`, causing the `28.6s` lag behind Sarathi UTC. Production MasterDB servers must run NTP so local clocks remain within Sarathi's `5s` leeway.
