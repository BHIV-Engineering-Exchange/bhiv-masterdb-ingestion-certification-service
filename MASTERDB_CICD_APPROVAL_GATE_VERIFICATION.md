# MasterDB CI/CD Approval Gate Verification

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Date:** 2026-12-17  

---

## 1. GitHub Plan, Permissions & Environment Audit

Verified via `gh api`:
- **Repository Visibility:** `public` (`"private": false, "visibility": "public"`) — GitHub Environments with **Required Reviewers** protection rules are supported on this repository's GitHub plan.
- **Current Account Permissions:** `{"admin": false, "maintain": false, "pull": true, "push": true, "triage": true}` — the current engineering account cannot create or modify GitHub Environments (requires `admin` / owner role).
- **Current Repository Environments (`gh api .../environments`):** `{"total_count": 0, "environments": []}` — the `production` GitHub Environment has **not yet been created** by a repository admin.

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

## 4. Local Verification Evidence (`tests/test_cicd_deployment_governance.py`)

- `test_cicd_workflow_separates_merge_from_production_deploy`: **PASSED** (confirms `cicd.yml` has no `deploy`/`rollback` jobs, `test` has zero `secrets.*`, `build` is gated on `push` to `main`).
- `test_deploy_production_workflow_enforces_gates_and_concurrency`: **PASSED** (confirms `workflow_dispatch`-only trigger, `environment: production`, `required_reviewers` gate before `sshpass`, trusted-repo & commit-to-digest verification, `umask 077`, and `cancel-in-progress: false`).
