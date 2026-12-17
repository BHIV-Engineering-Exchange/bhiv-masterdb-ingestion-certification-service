# MasterDB Production Deployment Governance Report

**Branch:** `fix/cicd-deployment-governance` (based on `origin/main` @ `9f2f420`)  
**Date:** 2026-12-17  
**Governance Status:** **IMPLEMENTED & VERIFIED LOCALLY; PRODUCTION DEPLOYMENT REMAINS UN-AUTHORIZED**

---

## 1. CI/CD Audit Findings (Pre-Remediation `origin/main`)

1. **Automatic Production Deployment on `push` to `main`:** `.github/workflows/cicd.yml` included `deploy` (`Deploy to VM`) with `if: github.event_name == 'push' || ...`, causing any merge into `main` to deploy automatically to the production VM.
2. **Broken Rollback Mechanism:** `history/compose_${TIMESTAMP}.yml` saved unexpanded `${IMAGE_TAG}`, so auto-rollback re-deployed the broken new `$SHORT_SHA` and manual rollback expanded `${IMAGE_TAG}` to empty/default. Neither captured the running container's immutable `RepoDigest` nor backed up `.env` or verified `/ready`.
3. **Missing Approval Gate & Concurrency Protection:** Neither `deploy` nor `rollback` referenced `environment: production`, validated immutable `@sha256:` image digests, or set `concurrency` to prevent overlapping VM deployments.

---

## 2. Implemented Deployment Governance Architecture

- **CI Build & Test ([.github/workflows/cicd.yml](.github/workflows/cicd.yml)):**
  - Triggers on `pull_request` (`main`) and `push` (`main`).
  - Runs `test` (`pytest -q`) and `build` (builds/pushes `:${SHORT_SHA}` and `:latest`, and publishes immutable `image_digest` output `<repo>@sha256:<64-hex>`).
  - **Contains NO `deploy` or `rollback` job.** Merging PR #24, PR #25, or this PR into `main` cannot automatically deploy to production.
- **Protected Production Deploy & Rollback ([.github/workflows/deploy-production.yml](.github/workflows/deploy-production.yml)):**
  - Triggers **only** on `workflow_dispatch` (`action`: `deploy` | `rollback`, `image_digest`, `commit_sha`, `allow_migration_rollback`).
  - Enforces `concurrency: group: masterdb-production-deploy, cancel-in-progress: false`.
  - Targets `environment: production` on both `deploy` and `rollback` jobs.
  - Fails closed if the `production` GitHub Environment does not exist or lacks `required_reviewers`.
  - Rejects mutable `:latest` or unpinned image tags; requires `@sha256:[0-9a-fA-F]{64}` and verified `commit_sha` (`7-40` hex chars).
  - Delegates VM execution to [scripts/vm_deploy_rollback.sh](scripts/vm_deploy_rollback.sh).

---

## 3. Safe Integration Sequence (Preventing Legacy Auto-Deploy on Merge)

Because `origin/main` still has the legacy `.github/workflows/cicd.yml` until this PR is merged:
- **Important:** Merging a PR modifies `main` and GitHub Actions evaluates the workflow file **on the resulting `main` commit** for `push` events. Once `fix/cicd-deployment-governance` is merged into `main`, the new `.github/workflows/cicd.yml` on `main` has **no `deploy` job**, so that merge push runs `test` + `build` only and will **not** deploy to the VM.
- **Required Order of Operations:**
  1. Repo admin (Kavy) creates the GitHub `production` Environment with **Required Reviewers** (see [MASTERDB_CICD_APPROVAL_GATE_VERIFICATION.md](MASTERDB_CICD_APPROVAL_GATE_VERIFICATION.md)).
  2. Review and merge this CI/CD governance PR (`fix/cicd-deployment-governance`) **first** before PR #24 and PR #25.
  3. Review and merge PR #24 (`fix/artifactstore-path-traversal`), then synchronize PR #25 (`feat/vajra-sarathi-eddsa-auth`) against `main`, re-run regression, and merge PR #25.
  4. Only after explicit deployment approval, trigger `MasterDB Production Deploy & Rollback` (`workflow_dispatch`) with the published immutable `image_digest` and `commit_sha`, approved by the `production` Environment required reviewers.
- **Defense-in-Depth Option:** Prior to merging PR #26, a repository admin may optionally disable `MasterDB CI/CD` in the GitHub Actions UI, merge PR #26 to `main`, and immediately re-enable `MasterDB CI/CD`.
- **Docker Daemon Verification Note:** Local host Docker Desktop engine (`//./pipe/dockerDesktopLinuxEngine`) is not running, so live container rollback could not be executed locally; all deploy/rollback script paths were verified via `scripts/vm_deploy_rollback.sh` with isolated mock `docker`/`curl` binaries (`9/9 PASSED`), and live container rollback should be smoke-checked on staging VM during the first authorized rollout.
