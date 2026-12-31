# CMO–MasterDB Deployment Safeguards Audit

**Scope:** Read-only audit of `.github/workflows/cicd.yml` and GitHub `production` environment settings in both `bhiv-masterdb-ingestion-certification-service` and `bhiv-cmo-agent`.

---

## 1. Findings Summary

| Repository | Auto-Deploy Trigger | GitHub `production` Environment | Required Reviewers / Admin Bypass | Status |
|---|---|---|---|---|
| **MasterDB (`bhiv-masterdb-ingestion-certification-service`)** | `.github/workflows/cicd.yml` `deploy` runs on `push` to `refs/heads/main` and `workflow_dispatch`; `jobs.deploy` sets `environment: production`. | Exists (`id: 32101712859`), but **`protection_rules: []`**, **`can_admins_bypass: true`**, `deployment_branch_policy: null`. | None enforced at runtime. | **HIGH RISK — BLOCKED ON ADMIN** |
| **CMO (`bhiv-cmo-agent`)** | `.github/workflows/cicd.yml` `build` runs on `github.event_name != 'pull_request' && github.ref == 'refs/heads/main'`; `deploy` (`needs: build`) auto-deploys on `push` to `main`. | **Not configured** (`GET /environments` → `total_count: 0`, `environments: []`); `deploy`/`rollback` on `main` lack `environment: production`. | None enforced at runtime. | **HIGH RISK — SAFEGUARD PR #9 OPEN + BLOCKED ON ADMIN** |

---

## 2. Safeguard Remediation

1. **CMO Safeguard Draft PR #9 (Prepared):** `https://github.com/BHIV-Engineering-Exchange/bhiv-cmo-agent/pull/9` (`chore/cmo-production-environment-safeguard`) binds `jobs.deploy` and `jobs.rollback` to `environment: production` (CI run `52914921484` `success`).
2. **GitHub Admin Action Required (Both Repos):**
   - Create `production` environment in `bhiv-cmo-agent`.
   - Configure independent `required_reviewers`, `prevent_self_review: true`, `can_admins_bypass: false`, and `deployment_branch_policy: protected_branches: true` (`main`) in both repositories.
   - Restrict `deploy` triggers to `workflow_dispatch` or behind verified environment reviewer gates before merging PR #8 and PR #35.
