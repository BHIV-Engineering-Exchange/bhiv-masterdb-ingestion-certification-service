# MasterDB CI/CD Approval Gate Verification

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Date:** 2026-12-17  

---

## 1. Independently Verified Operational Controls (`gh api`)

Verified via authorized read-only `gh api` calls on `2026-12-17`:
- **Repository Visibility & Permissions:** `public` (`"private": false, "visibility": "public"` — GitHub Environments with Required Reviewers are supported by plan). Current engineering account: `admin: false, maintain: false, push: true`.
- **Workflow Inventory (`.github/workflows/`):** Only two workflow files exist: `cicd.yml` and `deploy-production.yml`.
- **GitHub Environments (`gh api .../environments`):** `{"total_count": 0, "environments": []}` and `GET .../environments/production` returned **HTTP `404 Not Found`**.
  - **Consequence:** Required reviewers, prevent self-review, `main`-only deployment restriction, and admin bypass disabled are **NOT YET ACTIVE operationally** on GitHub until a repo admin creates the `production` Environment.
- **Branch Protection (`gh api .../branches/main/protection`):** Returned **HTTP `404 Not Found`** (not configured or requires admin scope).

---

## 2. Fail-Closed Enforcement in `deploy-production.yml`

Because `production` is not yet configured in GitHub Settings, `.github/workflows/deploy-production.yml` is engineered to **fail closed** on both `deploy` and `rollback`:
1. Both jobs declare `environment: production` (triggering GitHub's native Required Reviewers pause once configured).
2. Both jobs run a pre-flight `gh api "repos/${REPO}/environments/production"` check **before** `sshpass`, `.env` creation, `scp`, or `ssh`, and **exit 1** if the environment does not exist OR has zero `required_reviewers` protection rules.
3. `deploy` validates:
   - `image_digest` starts with the trusted repository prefix `${DOCKER_USERNAME}/${IMAGE_NAME}@sha256:` and matches `^.+@sha256:[0-9a-fA-F]{64}$` (rejecting `:latest`, bare tags, and untrusted repositories).
   - `commit_sha` matches `^[0-9a-fA-F]{7,40}$`, exists in git (`git cat-file -e`), and `${DOCKER_USERNAME}/${IMAGE_NAME}:${SHORT_SHA}` resolves via `docker buildx imagetools inspect` to the **exact** supplied `image_digest`.
4. `concurrency: group: masterdb-production-deploy, cancel-in-progress: false` blocks parallel production deployments.
5. `cicd.yml` `test` job (`pull_request`) references **zero** secrets (`secrets.*`), and `build` runs only on `github.event_name == 'push' && github.ref == 'refs/heads/main'`.

---

## 3. Required GitHub Environment Settings (Admin Action Required)

Repository admin (Kavy / Org Admin) must configure the `production` Environment in **GitHub Settings -> Environments -> `production`** with:
1. **Required reviewers:** 1–2 designated approvers (e.g., Kavy and/or Alay).
2. **Prevent self-review:** **Enabled** (checked) so the user who triggers `workflow_dispatch` cannot approve their own deployment.
3. **Deployment branches and tags:** **Selected branches and tags** -> `main` only.
4. **Administrator bypass control:** **Do NOT allow administrators to bypass configured protection rules** (leave bypass unchecked/disabled on `production` environment and branch protection).

---

## 4. Verification Classification (Implemented vs. Simulated vs. Operational)

- **Implemented Controls (`.github/workflows/cicd.yml`, `.github/workflows/deploy-production.yml`, `scripts/vm_deploy_rollback.sh`):**
  - Merge/`push` to `main` runs `test` + `build` only (no deploy/rollback job).
  - `deploy-production.yml` runs only on `workflow_dispatch`, enforces `concurrency: cancel-in-progress: false`, targets `environment: production`, checks `gh api .../environments/production` `required_reviewers` before `sshpass`/`.env`, and validates `TRUSTED_PREFIX` + `git cat-file -e` + `docker buildx imagetools inspect`.
- **Simulated Tests (`tests/test_cicd_deployment_governance.py` — `15/15 PASSED`):**
  - `test_cicd_workflow_separates_merge_from_production_deploy` & `test_deploy_production_workflow_enforces_gates_and_concurrency`: **PASSED**.
  - `test_approval_gate_logic_fails_closed_when_reviewers_missing` (`5` cases: missing env, empty rules, wait_timer-only, empty reviewers, valid reviewer): **5/5 PASSED**.
  - `test_trusted_repository_prefix_blocks_untrusted_registry_digest`: **PASSED**.
  - `vm_deploy_rollback.sh` mock `docker`/`curl` tests (4 invalid image rejections, deploy, health-failure auto-rollback, manual rollback): **7/7 PASSED**.
- **Independently Verified Operational Controls:**
  - Live GitHub Actions CI run `50005844435`: `Test Application` **PASS**, `Build and Push` **skipping** on `pull_request`.
  - Operational `production` GitHub Environment & branch protection: **NOT YET CONFIGURED (`HTTP 404`)** — blocked on repo admin setup.
