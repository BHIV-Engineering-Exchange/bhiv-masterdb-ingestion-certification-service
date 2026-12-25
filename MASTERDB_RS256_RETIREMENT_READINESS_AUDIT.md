# MasterDB RS256 Retirement Readiness Audit

**Date:** 2026-12-18  
**Baseline:** `origin/main` @ `fb96316f0cbcc157e7d8780dc75fd8bf49cca82c` (Open PRs: [#27](https://github.com/BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service/pull/27) @ `a2c2306`, [#28](https://github.com/BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service/pull/28) @ `baae4dc`)  
**Decision:** **`BLOCKED`**

---

## 1. Hemanth Section 2a–2d Procedure & Production Log Coverage Status

- **Authoritative Spec Availability (`REPLY_TO_HARIOM_KEY_MISMATCH.md`):** **`BLOCKED`** — `REPLY_TO_HARIOM_KEY_MISMATCH.md` was not present in the workspace, `scratch/`, or `.user_uploaded/`. Exact section 2a–2d commands cannot be invented or reconstructed from memory.
- **Production Log Coverage Window & Accepted Caller Evidence:** **`BLOCKED`** — Authorized read-only SSH/VM log access is unavailable from this host. Production RS256 usage vs. rejected attempts vs. zero-traffic confirmation cannot be claimed without Alay's sanitized production evidence.

---

## 2. Sanitized Production Audit Checklist (Owner: Alay / DevOps)

1. Execute Hemanth's exact read-only commands from `REPLY_TO_HARIOM_KEY_MISMATCH.md` (sections 2a–2d and 4) on the production VM without printing secrets, private keys, raw API keys, or JWTs.
2. Capture the **exact UTC log coverage window** (start/end timestamps) and summarize:
   - Accepted RS256 callers (`iss`, `sub`, `aud`, `alg`, target endpoints, request counts).
   - Rejected RS256 attempts (`401`/`403` denial reasons such as `DENY:REPLAY`, privileged role blocks).
3. Verify runtime RS256 public key loading (`AUTH_JWT_PUBLIC_KEY` / `AUTH_JWT_PUBLIC_KEY_PATH`) against the independently verified `2048`-bit key fingerprint `85f7a27b9eb18864b4b419b041ea622702aaf02be06d864a1ba170d1e73bef11` and confirm `masterdb_rs256.key` private-key custody.
4. Confirm `.env` contains `ENVIRONMENT=production`, `MASTERDB_DATABASE_URL`, `AUTH_SARATHI_ENABLED=true`, and both `allowed_policies` + `allowed_operations` for every registered Sarathi caller.
5. Run the authorized read-only Docker rollback pre-check on the VM (`9f2f420` / `2065d70` digests).

---

## 3. Authentication Settings & Historical Key Custody Reconciliation

- **Current `origin/main` Auth Posture:** Dual-stack `JWT_ALGORITHM=RS256,EdDSA` supported; RS256 preserved for non-privileged `ecosystem-reader` callers; privileged `ADMIN_ROLES`/`OPERATOR_ROLES` (including `FOREST_OFFICER` and mixed-case variants) blocked on RS256 in production; all 8 unconfirmed Sarathi policies remain `confirmed: False` (`auth/sarathi_registry.py`); `bhiv.masterdb.e2e_client.test.v1` remains suspended/staging-only.
- **Public-Key Fingerprint Reconciliation:**
  - **Alay's Supplied Key (`2048`-bit RSA):** `85f7a27b9eb18864b4b419b041ea622702aaf02be06d864a1ba170d1e73bef11` (verified COMPLETE; Alay confirmed no separate staging key exists on the VM).
  - **TANTRA Reported Key:** `8e7c57c65e815d7e9bd83e3d9d8cc81f42bbbbeaa5990d138b31091a7356aa88` (**MISMATCH** vs. Alay's key; authoritative provenance pending).
  - **Compromised Key Prefixes (Hemanth):** `02facc3e`, `5a1d95f0`, `b8fc4000` (no match on Alay's supplied key or local test keys).
  - **Pending Custody:** Production runtime key-loading evidence and `masterdb_rs256.key` private-key custody remain unverified locally.

---

## 4. Consumer Owner-Confirmation Checklists

### 4.1 VANA Owner Checklist
- [ ] Confirm whether any VANA service or job calls MasterDB in production (and list endpoints, `iss`, `sub`, `aud`).
- [ ] Confirm whether RS256 tokens are cached or minted per-request with unique `jti`.
- [ ] Provide written sign-off confirming either (a) zero VANA MasterDB dependency or (b) completed migration to per-request Sarathi EdDSA.

### 4.2 CMO Agent Owner Checklist (`bhiv-cmo-agent-v111` / Hariom)
- [ ] Confirm elimination of `self._cached_service_token` (`src/evidence_rag/api/masterdb_client.py:154`) and static `api_settings.masterdb_bearer_token` (`line 173`) token reuse.
- [ ] Audit `POST /pravah/*` dependencies (`POST /pravah/pravah/events`, `POST /pravah/pipeline/execute` — gated by `require_admin_operator`).
- [ ] Register dedicated Sarathi EdDSA caller (`allowed_policies` + `allowed_operations`), verify per-request token issuance, and provide written sign-off.

### 4.3 VAJRA Owner Checklist (`bhiv-VAJRA_Blockchain`)
- [ ] Confirm no off-repo relay-chain script or external VAJRA caller sends or caches RS256 JWTs for MasterDB (in-repo audit of `bhiv-VAJRA_Blockchain` found `0` direct MasterDB/`tantra-sarathi` HTTP client references; uses `X-Pravesh-Token` + VAJRA JWTs).
- [ ] Confirm whether any external caller relies on the 2 `require_admin_operator` routes in `api/vajra.py`.
- [ ] Provide written sign-off for RS256 retirement.

*(TANTRA Core, TANTRA Execution, and SETU remain tracked under Milestone M2 with Ranjit / Kavy / Hemanth.)*

---

## 5. Impact of EdDSA-Only Deployment on 35 Operator/Admin Routes & Consumers

- **Route Scope (`MASTERDB_OPERATOR_ROUTE_COMPATIBILITY_REPORT.md`):** `35` routes use `require_admin_operator` (`main.py`: `30`, `api/pravah.py`: `3`, `api/vajra.py`: `2`).
- **Consumer & Auth Impact when `JWT_ALGORITHM=EdDSA`:**
  1. **All RS256 Callers Rejected (`401`):** Any unmigrated consumer sending RS256 (`tantra-sarathi-reader`, CMO Agent cached/static bearer, VANA if active, TANTRA Core/Execution, SETU) will immediately fail with `401`.
  2. **Operator/Admin Routes (`35` routes):** Production RS256 already rejects privileged `ADMIN`/`OPERATOR`/`FOREST_OFFICER` roles. Under EdDSA-only, callers requiring `POST /pravah/*` or `api/vajra.py` operator routes must hold an explicitly registered Sarathi caller with matching `allowed_policies` + `allowed_operations`, **and** those policies must first be explicitly approved (`confirmed: True` in `auth/sarathi_registry.py`); otherwise they remain fail-closed (`403`).
  3. **Workflow `.env` Check:** `.github/workflows/deploy-production.yml:153-164` requires `AUTH_JWT_SECRET` to remain non-empty even when `JWT_ALGORITHM=EdDSA`, and requires `AUTH_SARATHI_PINNED_KEYS` or `AUTH_SARATHI_PINNED_KEYS_PATH` whenever `EDDSA` is enabled.

---

## 6. Approved Deployment Workflow Inspection (`.github/workflows/deploy-production.yml` & `cicd.yml`)

- **Trigger Separation (`cicd.yml`):** `pull_request` and `push` to `main` only run `Test Application` (`pytest -q`) and `Build and Push Docker Image (No Auto-Deploy)`; no automatic production deployment exists.
- **Approval Gate & Concurrency (`deploy-production.yml`):** `workflow_dispatch` only (`deploy` / `rollback`), `concurrency: group: masterdb-production-deploy, cancel-in-progress: false`, `environment: production`, plus fail-closed `gh api repos/${REPO}/environments/production` check requiring `required_reviewers`. *(Currently `environments/production` and `branches/main/protection` return `404 Not Found`, so the workflow fails closed until Kavy configures them.)*
- **Secret Preservation & `.env` Validation:** Writes `chmod 600 .env` from `secrets.MASTERDB_ENV_FILE` and `secrets.POSTGRES_PASSWORD`; validates `ENVIRONMENT=production`, `JWT_ALGORITHM` subset of `{RS256, EDDSA}`, `AUTH_JWT_SECRET`, `AUTH_ISSUER`, `AUTH_JWT_AUDIENCE`, RS256 key (if `RS256`), and Sarathi pinned key (if `EDDSA`).
- **Immutable Image & Rollback Restrictions:** `deploy` enforces `${DOCKER_USERNAME}/masterdb-ingestion-certification-service@sha256:<64-hex>` (rejects `:latest`), `commit_sha` (`7-40` hex) in git, and exact match against `docker buildx imagetools inspect`. `rollback` runs `scripts/vm_deploy_rollback.sh rollback` with explicit `ALLOW_MIGRATION_ROLLBACK` boolean confirmation when rolling back across schema migrations.
- **Mandatory PostgreSQL Configuration:** Injects `POSTGRES_DB=masterdb`, `POSTGRES_USER=masterdb`, `POSTGRES_PASSWORD`, and `MASTERDB_DATABASE_URL=postgresql://masterdb:<url-encoded POSTGRES_PASSWORD>@postgres:5432/masterdb`.

---

## 7. EdDSA-Only Staging Verification Plan

1. **Startup & Configuration:** Start isolated staging MasterDB (`ENVIRONMENT=production`, `MASTERDB_ENV=production`, `JWT_ALGORITHM=EdDSA`, `AUTH_SARATHI_ENABLED=true`, `AUTH_SARATHI_PINNED_KEYS_PATH` set, `AUTH_JWT_SECRET` set, isolated PostgreSQL `MASTERDB_DATABASE_URL`); verify clean startup and fail-closed refusal if `MASTERDB_DATABASE_URL` is absent.
2. **Health & Readiness:** Verify `GET /health` and `GET /ready` return `200` with PostgreSQL connected.
3. **RS256 Rejection:** Send a valid-signature RS256 `tantra-sarathi` JWT to `GET /production/health` and `GET /tantra/capabilities`; verify HTTP `401` rejection.
4. **Sarathi Policy Isolation & Replay:** Using an authorized staging Sarathi EdDSA token (`masterdb.read@v1`), verify `200` on `GET /production/health` and `GET /tantra/capabilities`, `401` on replay, `403` on unconfirmed/unmapped policies (`masterdb.tantra.access.request@v1`, `masterdb.tantra.retrieve@v1`, etc.), and `403` on the `35` `require_admin_operator` routes without explicit confirmed policy authorization.

---

## 8. Final Decision & Remaining Owners

**RS256 Retirement Readiness:** **`BLOCKED`**

1. **Hariom / Kavy (Missing Spec):** Supply `REPLY_TO_HARIOM_KEY_MISMATCH.md` (sections 2a–2d & 4) so the exact approved read-only production commands are documented and executed.
2. **Alay (DevOps):** Run sections 2a–2d on production VM, supply sanitized log coverage window & RS256 caller evidence, confirm runtime key loading & `masterdb_rs256.key` custody, and complete VM Docker rollback smoke check.
3. **VANA, CMO Agent (Hariom), VAJRA, & TANTRA/SETU (Ranjit) Owners:** Complete owner-confirmation checklists, eliminate RS256 token caching (`bhiv-cmo-agent-v111`), resolve `85f7a27b...` vs. `8e7c57c6...` provenance, and confirm EdDSA migration.
4. **Hemanth (Sarathi):** Review PR #28, resolve key-provenance mismatch, and register authorized staging/production EdDSA callers.
5. **Kavy (Repo Admin):** Configure GitHub `production` Environment (`required_reviewers`, prevent self-review, `main`-only, admin bypass disabled) and `main` branch protection, authorize PR #27 / PR #28 merges, and grant final RS256 retirement approval after zero-RS256-traffic evidence.
