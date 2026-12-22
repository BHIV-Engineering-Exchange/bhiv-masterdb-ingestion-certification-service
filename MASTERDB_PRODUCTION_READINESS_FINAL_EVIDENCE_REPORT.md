# MasterDB Production Readiness Final Evidence Report

**Date:** 2026-12-18  
**Verified `origin/main` Baseline:** `fb96316f0cbcc157e7d8780dc75fd8bf49cca82c`  
**Scope:** Documentation-only final evidence reconciliation. No application code, policies, keys, GitHub settings, VM services, or production configurations were modified.  
**Final Production Readiness Status:** **`BLOCKED`**

---

## 1. Executive Summary & Evidence Classification

MasterDB's codebase on `origin/main` (`fb96316`) includes **all** merged remediation PRs: **PR #24** (`6c672cc`), **PR #25** (`cc52516`), **PR #26** (`d520f7a`), **PR #27** (`432e1da`, merged `2026-12-18T06:41:47Z`), and **PR #28** (`fb96316`, merged `2026-12-18T06:47:44Z`), with passing post-merge CI and zero unintended production deployments.

However, **production deployment and RS256 retirement remain `BLOCKED`** pending missing operational evidence and authorizations. Evidence below is strictly separated into **VERIFIED**, **OWNER-REPORTED**, **UNCONFIRMED**, and **APPROVAL REQUIRED**:

- **VERIFIED (Direct Code, GitHub CLI, and Local Test Evidence):**
  - PR #27 (`432e1da`, CI run `50242042877`) and PR #28 (`fb96316`, CI run `50242856263`) are **MERGED** into `origin/main` (`fb96316`), and `MasterDB Production Deploy & Rollback` run history is `[]`.
  - On `fb96316`: PostgreSQL 17.6 + security/startup suite **34/34 passed**; local EdDSA RFC 7638 `kid` suite **7/7 passed**; Phase 24 local RS256 integration **62/62 passed**; simulated rollback **15/15 passed**; full `pytest` regression baseline **1,223 passed, 9 skipped, 0 failed**.
  - Policy matrix (`auth/sarathi_registry.py:14-31`): `masterdb.read@v1` (`confirmed: True`); all 9 remaining policies (including `masterdb.tantra.access.request@v1` and `masterdb.tantra.retrieve@v1`) remain `confirmed: False`.
  - Supplied Alay `2048`-bit RSA public key DER SHA-256 = `85f7a27b9eb18864b4b419b041ea622702aaf02be06d864a1ba170d1e73bef11` (does not match compromised prefixes `02facc3e`, `5a1d95f0`, `b8fc4000`; mismatches TANTRA's `8e7c57c6...`).
  - All `35` `require_admin_operator` routes enumerated on `fb96316`; all `35` are inaccessible to Sarathi service identities under EdDSA-only (`auth/sarathi_registry.py:39` forbids privileged roles; none mapped in `_SARATHI_ROUTE_BINDINGS`).
  - `bhiv-cmo-agent-v111/src/evidence_rag/api/masterdb_client.py` caches `self._cached_service_token` / static `masterdb_bearer_token` and calls `POST /pravah/events` & `GET /pravah/ledger`; `bhiv-VAJRA_Blockchain` has `0` direct MasterDB HTTP calls.
  - `gh api` returned `permissions: {"admin": false, "maintain": false, "pull": true, "push": true, "triage": true}` and `HTTP 404 Not Found` on `branches/main/protection` and `environments/production` (verification/access limitation).
- **OWNER-REPORTED / OWNER-CONFIRMED:**
  - **Production Container Logs (Supplied & Analyzed):** Available MasterDB production container logs were supplied and analyzed externally with **limited log coverage** (bounded to the current container lifecycle), and **no successful RS256 authentication was observed** in that supplied window. *(Note: Exact raw log files were not stored in this local workspace.)*
  - **VAJRA (Prakash Yadav — OWNER-CONFIRMED):** Confirmed no current production MasterDB RS256 signing dependency. *(Future static-token and passthrough risks remain preserved.)*
  - **CMO Agent (OWNER-CONFIRMED: NO CURRENT PRODUCTION RS256 DEPENDENCY):** Written owner confirmation states MasterDB production integration is `BLOCKED` (`BLK-002` / `GAP-24`), zero live MasterDB production calls occur, `MASTERDB_BEARER_TOKEN` is unconfigured in production, `/auth/token` and `/pravah/*` are not actively used against production, and current operation uses local `RecordStore` fallback (no current production CMO workflows affected by MasterDB RS256 retirement). *(Future integration requirements: eliminate client token caching/reuse before Sarathi integration, and add EdDSA support to `security.py` alongside/replacing `AUTH_STRICT_RS256=true` if future inbound Sarathi verification is needed.)*
  - **Alay (VM Staging Key):** Confirmed no separate staging RS256 key exists on the VM.
- **UNCONFIRMED:**
  - **VANA** production usage (no local repo; awaiting written owner confirmation).
  - **TANTRA Core, TANTRA Execution, SETU** production versions, zero-caching status, and `8e7c57c6...` key provenance (**Ranjit**).
  - **Log retention vs. container recreation** history (**Hemanth & Alay** pending VM investigation).
  - **Historical `masterdb_rs256.key` custody & runtime key loading** (**Alay**).
  - **Unidentified callers** across the `35` `require_admin_operator` routes (`UNCONFIRMED`).
  - **Live VM Docker rollback smoke test** (**Alay** pending).
  - **GitHub `environments/production` & `branches/main/protection`** actual state (blocked by `admin: false` / `404` API limitation).
- **APPROVAL REQUIRED (Kavy & Hemanth):**
  - **Kavy:** Confirm/configure GitHub `production` Environment (`required_reviewers`, prevent self-review, `main`-only, admin bypass off) and `main` branch protection; confirm reserved `.test.v1` application entitlements; decide authorization model for the `35` operator routes under EdDSA-only; approve policy activation (`confirmed: True`) or future Stage 2 RS256 retirement when ready.
  - **Hemanth:** Register reserved `.test.v1` staging callers when authorized; resolve `85f7a27b...` vs. `8e7c57c6...` key provenance; complete VM log-retention investigation with Alay; align on `35` operator-route policy design.

---

## 2. Verified Completed Work (Evidence Baseline)

| Item | Evidence Status | Verified Result |
|---|---|---|
| **PR #24 (`ArtifactStore` traversal)** | **VERIFIED** | Merged (`6c672cc`, `2026-12-17T09:32:30Z`) |
| **PR #25 (Sarathi EdDSA + RS256/VAJRA hardening)** | **VERIFIED** | Merged (`cc52516`, `2026-12-17T09:58:04Z`) |
| **PR #26 (CI/CD governance + rollback script)** | **VERIFIED** | Merged (`d520f7a`, `2026-12-17T09:26:40Z`) |
| **PR #27 (`package_registry_service.py` `created_at` fix)** | **VERIFIED** | **MERGED** (`432e1da5242061932b6edf0400785b32255f00fa`, `2026-12-18T06:41:47Z`); post-merge CI run `50242042877` `success` |
| **PR #28 (TANTRA policy split + PG `access_grants`)** | **VERIFIED** | **MERGED** (`fb96316f0cbcc157e7d8780dc75fd8bf49cca82c`, `2026-12-18T06:47:44Z`); post-merge CI run `50242856263` `success` |
| **Auto-Deploy History** | **VERIFIED** | `MasterDB Production Deploy & Rollback` run history = `[]` (zero unintended deployments) |
| **Local Tests on `fb96316` / Baseline** | **VERIFIED** | PG 17.6 + security/startup `34/34`; EdDSA RFC 7638 `kid` `7/7`; Phase 24 RS256 `62/62`; simulated rollback `15/15`; full `pytest` `1,223 passed, 9 skipped, 0 failed` |

---

## 3. Phase 1 — RS256 Retirement Readiness & Consumer Source Evidence

### 3.1 Production Container Log Audit & Pending Retention Investigation
- **Supplied Container Logs (`OWNER-REPORTED`):** Available MasterDB production container logs were supplied and analyzed, with **limited log coverage** (reflecting only the active/available container log window). **No successful RS256 authentication was identified** within that supplied log window.
- **Pending Log-Retention vs. Container-Recreation Investigation (`UNCONFIRMED` — Owners: Hemanth & Alay):** Because older historical logs may be missing due to container rotation or container recreation (`masterdb-api`), **Hemanth and Alay** still have a pending VM investigation into actual log retention vs. container recreation history. Zero matches in the limited window cannot alone prove zero historical RS256 usage.
- **Current RS256 Configuration (`VERIFIED`):** Preserved unchanged (`JWT_ALGORITHM=RS256,EdDSA` dual-stack; no keys retired or rotated).

### 3.2 Consumer RS256 Dependency & Confirmation Status

| Consumer | Evidence Classification | Verified / Reported Findings | Preserved Risks & Required Confirmation |
|---|---|---|---|
| **VAJRA (`bhiv-VAJRA_Blockchain`)** | **OWNER-CONFIRMED** (Prakash Yadav) + **VERIFIED** (repo) | **Prakash Yadav** confirmed **no current production MasterDB RS256 signing dependency**. In-repo audit shows `0` direct MasterDB HTTP client calls (`bridge/gateway.py:10` performs internal RS256 verification only). | **Current Prod:** None. **Future Integration Risks:** Static-token reuse, token passthrough, or off-repo relay-chain/operator scripts calling MasterDB (`/vajra/users`, `/vajra/transactions/{tx_id}`) must remain guarded. |
| **CMO Agent (`bhiv-cmo-agent-v111`)** | **OWNER-CONFIRMED: NO CURRENT PRODUCTION RS256 DEPENDENCY** + **VERIFIED** (code) | **Written Owner Confirmation:** MasterDB prod integration is `BLOCKED` (`BLK-002` / `GAP-24`); no live MasterDB prod calls; `MASTERDB_BEARER_TOKEN` unconfigured in prod; `/auth/token` & `/pravah/*` unused against prod; operating on local `RecordStore` fallback. *(Code verified: `masterdb_client.py` caches `self._cached_service_token` & supports `masterdb_bearer_token`.)* | **Current Prod:** **No current production CMO workflows affected by MasterDB RS256 retirement.** **Future Integration Requirements:** Must fix client token caching/reuse before Sarathi integration; `security.py` (`AUTH_STRICT_RS256=true`) requires EdDSA support if future inbound Sarathi verification is needed. |
| **VANA** | **UNCONFIRMED** | No VANA client repository exists locally; MasterDB only references VANA as an optional 6-tuple verification integration in `capability_registry_service.py`. | **UNCONFIRMED in production:** Written confirmation required from **VANA Owner** confirming whether VANA calls MasterDB in production and signing off on RS256 retirement. |

---

## 4. Phase 2 — Complete Inventory of All 35 `require_admin_operator` Routes (`origin/main` @ `fb96316`)

- **Authentication Mechanism (`VERIFIED`):** `Depends(require_admin_operator)` (`auth/dependencies.py:235-245`) -> `Depends(get_identity)` -> requires `find_privileged_roles(identity.roles)` (`ADMIN_ROLES | OPERATOR_ROLES`: `bhiv-admin`, `admin`, `operator`, `bcaes-editor`, `ingest:operator`, `engineer`, `forest_officer`, case-normalized). Non-production `AUTH_ADMIN_ACTORS` (`admin,bhiv-admin,ops,kavy`) is disabled in production (`admin_actors = set()`).
- **EdDSA-Only Impact (`VERIFIED`):** **ALL 35 ROUTES BECOME INACCESSIBLE TO SARATHI SERVICE IDENTITIES** under `JWT_ALGORITHM=EdDSA` only (`auth/sarathi_registry.py:39` forbids privileged roles on Sarathi callers; none mapped in `_SARATHI_ROUTE_BINDINGS`). Unidentified production callers are marked `UNCONFIRMED`; do not assume any route is unused from limited container logs alone.

| # | Method | Exact Route Path | Source File & Handler (`fb96316`) | Auth & Required Roles | Policy / Scope Ref | Calling Apps | Prod Usage Evidence | Owner | EdDSA-Only Impact & Decision Needed |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `POST` | `/pravah/pravah/events` | `api/pravah.py:72` (`ingest_event`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.pravah.write@v1` proposed) | `bhiv-cmo-agent-v111` (OWNER-CONFIRMED: no active prod calls; local `RecordStore` fallback / `BLK-002`), `UNCONFIRMED` others | Limited logs: none observed; retention pending | CMO Agent / Pravah Owner | **INACCESSIBLE**; decide human operator vs. policy-based Sarathi auth for future integration |
| 2 | `POST` | `/pravah/pravah/replay` | `api/pravah.py:146` (`replay_events`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.pravah.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Pravah Owner | **INACCESSIBLE**; confirm caller & auth path |
| 3 | `POST` | `/pravah/pipeline/execute` | `api/pravah.py:207` (`execute_pipeline_route`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.pravah.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Pravah Owner | **INACCESSIBLE**; confirm caller & auth path |
| 4 | `GET` | `/vajra/users` | `api/vajra.py:235` (`list_vajra_users`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | `masterdb.vajra.read@v1` (`confirmed: False`, unmapped) | `UNCONFIRMED` (Prakash Yadav confirmed no prod RS256 dep) | Limited logs: none observed; retention pending | VAJRA Owner (Prakash Yadav) | **INACCESSIBLE**; confirm if used & bind policy if needed |
| 5 | `PATCH` | `/vajra/transactions/{tx_id}` | `api/vajra.py:326` (`update_vajra_transaction`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | `masterdb.vajra.write@v1` (`confirmed: False`, unmapped) | `UNCONFIRMED` (Prakash Yadav confirmed no prod RS256 dep) | Limited logs: none observed; retention pending | VAJRA Owner (Prakash Yadav) | **INACCESSIBLE**; confirm if used & bind policy if needed |
| 6 | `POST` | `/validate` | `main.py:1086` (`validate_dataset`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.certification.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | MasterDB / Kavy | **INACCESSIBLE**; confirm operator workflow |
| 7 | `POST` | `/certify` | `main.py:1103` (`certify_dataset`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.certification.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | MasterDB / Kavy | **INACCESSIBLE**; confirm operator workflow |
| 8 | `POST` | `/packages/register` | `main.py:1385` (`register_package`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.registry.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | MasterDB / Kavy | **INACCESSIBLE**; confirm operator workflow |
| 9 | `POST` | `/packages/promote` | `main.py:1405` (`promote_package`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.registry.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | MasterDB / Kavy | **INACCESSIBLE**; confirm operator workflow |
| 10 | `POST` | `/packages/deprecate` | `main.py:1430` (`deprecate_package`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.registry.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | MasterDB / Kavy | **INACCESSIBLE**; confirm operator workflow |
| 11 | `POST` | `/packages/{package_id}/knowledge-object` | `main.py:1494` (`register_knowledge_object`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.registry.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | MasterDB / Kavy | **INACCESSIBLE**; confirm operator workflow |
| 12 | `POST` | `/tantra/datasets/register` | `main.py:1583` (`tantra_register_dataset`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.tantra.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | TANTRA / Ranjit | **INACCESSIBLE**; confirm if TANTRA Core calls this |
| 13 | `POST` | `/shared/{service_name}/register` | `main.py:1704` (`register_shared_record`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.shared.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Shared Services / Kavy | **INACCESSIBLE**; confirm consumer & auth path |
| 14 | `PUT` | `/shared/{service_name}/{record_id}` | `main.py:1721` (`update_shared_record`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.shared.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Shared Services / Kavy | **INACCESSIBLE**; confirm consumer & auth path |
| 15 | `POST` | `/shared/{service_name}/{record_id}/deprecate` | `main.py:1740` (`deprecate_shared_record`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.shared.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Shared Services / Kavy | **INACCESSIBLE**; confirm consumer & auth path |
| 16 | `POST` | `/bcaes/convergence/{object_id}` | `main.py:2139` (`upsert_bcaes_convergence`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.bcaes.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | BCAES Owner | **INACCESSIBLE**; confirm BCAES caller & auth path |
| 17 | `POST` | `/connectors/geospatial/ingest` | `main.py:3104` (`geospatial_connector_ingest`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 18 | `POST` | `/earthquakes/usgs/ingest` | `main.py:3124` (`ingest_usgs_earthquakes`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 19 | `POST` | `/aisstream/ingest` | `main.py:3171` (`ingest_aisstream_positions`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 20 | `POST` | `/aircraft/adsb/military/ingest` | `main.py:3225` (`ingest_military_aircraft`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 21 | `POST` | `/wildfires/firms/ingest` | `main.py:3266` (`ingest_firms_active_fires`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 22 | `POST` | `/traffic/tomtom/ingest` | `main.py:3298` (`ingest_tomtom_traffic`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 23 | `POST` | `/weather/wind/{model}/ingest` | `main.py:3348` (`ingest_wind_forecast`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Weather / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 24 | `POST` | `/weather/open-meteo/ingest` | `main.py:3397` (`ingest_open_meteo_current`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Weather / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 25 | `POST` | `/weather/radar/verify` | `main.py:3549` (`verify_noaa_radar`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Weather / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 26 | `POST` | `/weather/lightning/verify` | `main.py:3692` (`verify_lightning_density`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Weather / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 27 | `POST` | `/cyclones/nhc/ingest` | `main.py:3697` (`ingest_noaa_cyclones`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Weather / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 28 | `POST` | `/weather/satellite/verify` | `main.py:3824` (`verify_satellite_cloud_product`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Weather / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 29 | `POST` | `/natural-earth/{dataset}/ingest` | `main.py:3851` (`ingest_natural_earth_dataset`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 30 | `POST` | `/dams/ingest` | `main.py:3926` (`ingest_gods_eye_view_dams`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 31 | `POST` | `/events/bhote-koshi/ingest` | `main.py:4018` (`ingest_bhote_koshi_event`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 32 | `POST` | `/geospatial/3d-tiles/photorealistic/verify` | `main.py:4134` (`verify_photorealistic_tiles`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 33 | `POST` | `/geospatial/satellite-imagery/verify` | `main.py:4213` (`verify_satellite_imagery_endpoint`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 34 | `POST` | `/geospatial/terrain/verify` | `main.py:4261` (`verify_world_terrain_endpoint`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |
| 35 | `POST` | `/geospatial/vector-basemap/verify` | `main.py:4310` (`verify_vector_basemap_endpoint`) | `require_admin_operator` (`ADMIN \| OPERATOR`) | None (`masterdb.ingest.write@v1` proposed) | `UNCONFIRMED` | Limited logs: none observed; retention pending | Geospatial / Ingest Owner | **INACCESSIBLE**; confirm ingest scheduler/caller |

---

## 5. Phase 3 — TANTRA and SETU Staging Configuration Matrix (Reconciled to Reserved `.test.v1` Identities)

| Consumer | Reserved Caller ID (`evaluator_id`) | Registration Status | Roles & Scopes | Workflow Policies & `confirmed` Status | Allowed Operations | Application ID & Entitlement Env Var | Owners & Approval Required Before Activation |
|---|---|---|---|---|---|---|---|
| **TANTRA Execution (Staging)** | `bhiv.tantra.execution.test.v1` | **RESERVED / UNREGISTERED** in live Sarathi | `["ecosystem-reader"]`; no wildcard scopes | `masterdb.read@v1` (`confirmed: True`) for capability/contract reads; `masterdb.tantra.retrieve@v1` (`confirmed: False` — fail-closed) for capability retrieval | `["masterdb:read"]` *(add `"tantra:retrieve"` only after approval)* | `TANTRA` (`AUTH_ENTITLED_APPS_BHIV_TANTRA_EXECUTION_TEST_V1=TANTRA` — pending Kavy) | **Hemanth** (caller reg + policy approval), **Kavy** (entitlement + policy approval), **Ranjit** |
| **TANTRA Core (Staging)** | `bhiv.tantra.core.test.v1` | **RESERVED / UNREGISTERED** in live Sarathi | `["ecosystem-reader"]`; no wildcard scopes | `masterdb.read@v1` (`confirmed: True`) for capability/contract reads; `masterdb.tantra.access.request@v1` (`confirmed: False`) for grant creation; `masterdb.tantra.retrieve@v1` (`confirmed: False`) if Core retrieves | `["masterdb:read"]` *(add `"tantra:access:request"`, `"tantra:retrieve"` only after approval)* | `TANTRA` (`AUTH_ENTITLED_APPS_BHIV_TANTRA_CORE_TEST_V1=TANTRA` — pending Kavy) | **Hemanth**, **Kavy**, **Ranjit** (confirm prod version & no JWT caching) |
| **SETU (Staging Python Helper)** | `bhiv.setu.test.v1` *(or `bhiv.setu.client.test.v1`, must decouple from `tantra-core`)* | **RESERVED / UNREGISTERED** in live Sarathi | `["ecosystem-reader"]`; no wildcard scopes | `masterdb.read@v1` (`confirmed: True`) for discovery/contract reads; `masterdb.tantra.access.request@v1` (`confirmed: False`) / `masterdb.tantra.retrieve@v1` (`confirmed: False`) only if SETU performs those workflows | `["masterdb:read"]` *(add TANTRA ops only if required & approved)* | `SETU` (`AUTH_ENTITLED_APPS_BHIV_SETU_TEST_V1=SETU` — pending Kavy) | **SETU Owner / Ranjit** (decouple identity), **Hemanth**, **Kavy** |
| *(Reference)* **E2E Test Caller** | `bhiv.masterdb.e2e_client.test.v1` | **REGISTERED (SUSPENDED)** | `["ecosystem-reader"]` | `masterdb.read@v1` (`confirmed: True`) | `["masterdb:read"]` | `masterdb` | **Hemanth** (remains suspended; staging-only) |

---

## 6. Phase 4 — GitHub Governance & VM Rollback Evidence

### 6.1 GitHub Governance Verification & Verified Repository Administrator
- **Verified Repository Metadata (`gh api`):** `owner: BHIV-Engineering-Exchange`, current CLI token `permissions: {"admin": false, "maintain": false, "pull": true, "push": true, "triage": true}`.
- **API Verification Results:** `branches/main/protection` returned `HTTP 404 Not Found`; `environments/production` returned `HTTP 404 Not Found`.
- **Interpretation & Verified Administrator:** Under `admin: false`, these `404` responses are recorded as **verification failures / access limitations**, not proof that controls do not exist. **Kavy** is the verified repository/platform administrator responsible for confirming/configuring `production` Environment (`required_reviewers`, prevent self-review, `main`-only deployment, admin bypass disabled) and `main` branch protection.
- **Workflow Controls (`.github/workflows/deploy-production.yml`):** `workflow_dispatch` only (`deploy` / `rollback`), `concurrency: group: masterdb-production-deploy`, `environment: production`, fail-closed `gh api` check for `required_reviewers`, immutable `@sha256:<64-hex>` + `commit_sha` verification, and `ALLOW_MIGRATION_ROLLBACK` guard.

### 6.2 VM Rollback & `JWT_ALGORITHM` Compatibility Risks (Authorized VM Owner: Alay)
- **Authorized VM Rollback Owner:** **Alay (DevOps)** — verified via VM deployment/rollback ownership (`scripts/vm_deploy_rollback.sh`, `9f2f420` / `2065d70`).
- **Simulated Rollback (`VERIFIED`):** `tests/test_cicd_deployment_governance.py` passed **15/15** (`7/7` isolated mock `docker`/`curl` script simulations).
- **Live VM Docker Smoke Test (`UNCONFIRMED` / Pending Alay):** Not yet executed on VM (`9f2f420` `@sha256:32d06754...` / `2065d70` `@sha256:2dc02bb7...`).
- **Compatibility Risks:** Switching to `JWT_ALGORITHM=EdDSA` breaks unmigrated RS256 callers (`401`) and blocks all `35` operator routes for Sarathi identities; rolling back to an RS256-only image rejects EdDSA callers (`401`) and re-exposes pre-PR #25 auth behavior. `deploy-production.yml:153` still requires `AUTH_JWT_SECRET` in `.env` even under `JWT_ALGORITHM=EdDSA`.

---

## 7. Remaining Decisions, Release Blockers & Stakeholder Messages

### 7.1 Decisions Requiring Kavy's Approval (`APPROVAL REQUIRED`)
1. **GitHub Governance:** Confirm/configure `environments/production` (`required_reviewers`, prevent self-review, `main`-only, admin bypass disabled) and `branches/main/protection`.
2. **Entitlements & Staging Policies:** Confirm `AUTH_ENTITLED_APPS_BHIV_TANTRA_EXECUTION_TEST_V1=TANTRA`, `AUTH_ENTITLED_APPS_BHIV_TANTRA_CORE_TEST_V1=TANTRA`, and `AUTH_ENTITLED_APPS_BHIV_SETU_TEST_V1=SETU`, and approve `masterdb.tantra.access.request@v1` / `masterdb.tantra.retrieve@v1` only when ready to move off `confirmed: False`.
3. **35 `require_admin_operator` Routes Under EdDSA-Only:** Decide whether operator/admin routes remain human-operator-only or receive explicit policy-based Sarathi authorization.
4. **Stage 2 RS256 Retirement:** Grant Stage 2 RS256 retirement approval only after M1–M6 exit criteria, consumer confirmations, and log-retention evidence are complete.

### 7.2 Exact Release Blockers (`BLOCKED`) & Responsible Owners
1. **VM Log-Retention vs. Container-Recreation Investigation & Key Custody (Alay & Hemanth):** Supplied container logs had limited coverage with no RS256 auth observed; pending VM log-retention vs. container-recreation investigation, runtime RS256 key-loading evidence, `masterdb_rs256.key` custody, and live VM Docker rollback smoke test (**Alay**).
2. **Remaining Consumer Owner Confirmations (VANA Owner, Ranjit / TANTRA & SETU):** VANA production usage remains `UNCONFIRMED`; TANTRA Core/Execution/SETU production versions & zero-caching sign-offs pending. *(**VAJRA** [Prakash Yadav] and **CMO Agent** are both **OWNER-CONFIRMED: NO CURRENT PRODUCTION RS256 DEPENDENCY**; their future integration guardrails — VAJRA static-token/passthrough risks, CMO Agent `_cached_service_token` removal & `security.py` EdDSA support — are tracked separately from current production blockers.)*
3. **Key Provenance Mismatch (Hemanth / Alay / Ranjit):** `85f7a27b...` (Alay) vs. `8e7c57c6...` (TANTRA) unresolved.
4. **35 Operator Routes Architecture Decision (Kavy / Hemanth):** No confirmed Sarathi policy path exists for the `35` `require_admin_operator` routes under EdDSA-only.
5. **GitHub Governance & Entitlements (Kavy):** Confirm/configure `environments/production` (`required_reviewers`) and `branches/main/protection` (`404` under `admin: false` token) and confirm `.test.v1` application entitlements.

### 7.3 Short Stakeholder Messages

- **To Alay (DevOps):**
  > Hi Alay — Following review of the supplied limited MasterDB container logs (no RS256 auth observed in that window), please complete with Hemanth the VM log-retention vs. container-recreation investigation, and share: (1) runtime RS256 public-key loading confirmation vs `85f7a27b...` and `masterdb_rs256.key` custody, and (2) results of the live VM Docker rollback smoke check (`9f2f420` / `2065d70`).

- **To Kavy (Repo / Platform Admin):**
  > Hi Kavy — PR #27 and #28 are both merged on `main` (`fb96316`) with passing CI. `gh api` returned `404` under `admin: false` for `environments/production` and `branches/main/protection`. Please confirm/configure `production` Environment (`required_reviewers`, prevent self-review, `main`-only, admin bypass off) and `main` branch protection, confirm `AUTH_ENTITLED_APPS_BHIV_TANTRA_EXECUTION_TEST_V1=TANTRA` (plus Core/SETU entitlements), and decide on the 35 `require_admin_operator` routes under EdDSA-only.

- **To Hemanth (Sarathi):**
  > Hi Hemanth — Please complete the VM log-retention vs. container-recreation check with Alay, resolve the RS256 key mismatch (`85f7a27b...` vs TANTRA `8e7c57c6...`), confirm the staging `.test.v1` caller registration plan (`bhiv.tantra.execution.test.v1`, `bhiv.tantra.core.test.v1`, `bhiv.setu.test.v1` with `masterdb.tantra.access.request@v1` & `masterdb.tantra.retrieve@v1` still `confirmed: False`), and align on future policy authorization for the 35 operator routes.

- **To CMO Agent Owner / Hariom:**
  > Hi Hariom — Thank you for confirming in writing that CMO Agent has **no current production MasterDB RS256 dependency** (`BLK-002` / `GAP-24`, `MASTERDB_BEARER_TOKEN` unconfigured, `/auth/token` & `/pravah/*` unused in prod, operating on local `RecordStore` fallback). We have recorded this as **OWNER-CONFIRMED** while tracking future integration prerequisites separately (removing `self._cached_service_token`/static token reuse in `masterdb_client.py` and adding EdDSA support to `security.py` alongside `AUTH_STRICT_RS256=true` when future Sarathi integration begins).

- **To VANA Owner:**
  > Hi VANA Team — We found no VANA client repo locally. Please confirm in writing whether any VANA service calls MasterDB in production (and if so, endpoints, `iss`/`sub`/`aud`, and token reuse behavior) or confirm zero VANA RS256 dependency so we can close M2/M5 sign-off.

- **To VAJRA Owner (Prakash Yadav):**
  > Hi Prakash — Thank you for confirming VAJRA has no current production MasterDB RS256 signing dependency. We have recorded that in the readiness report while preserving guardrails against future static-token reuse, token passthrough, or off-repo callers to `/vajra/users` or `/vajra/transactions/{tx_id}`.

- **To Ranjit (TANTRA / SETU):**
  > Hi Ranjit — Please confirm production versions of TANTRA Core, TANTRA Execution, and SETU (decoupled from `tantra-core`), confirm zero RS256 JWT caching in production, and confirm the TANTRA RS256 key provenance (`8e7c57c6...` vs `85f7a27b...`).
