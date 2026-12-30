# CMO–MasterDB Deployment Safeguards Audit

**Date (UTC):** 2026-12-30  
**Scope:** Read-only audit of `.github/workflows/cicd.yml` (`bhiv-masterdb-eddsa` @ `1407b39`) and GitHub `production` environment settings.

---

## 1. Findings Summary

| Safeguard Check | Observed State | Risk / Status |
|---|---|---|
| **MasterDB `main` CI/CD deploy trigger** | `.github/workflows/cicd.yml` line 182–191: `deploy` runs on **`github.event_name == 'push'`** to `refs/heads/main` (as well as `workflow_dispatch`). | **HIGH RISK:** Merging a PR to `main` automatically triggers production deployment. |
| **GitHub `production` environment reviewers** | `gh api repos/BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service/environments/production` returned `"protection_rules": []` and `"can_admins_bypass": true`. | **HIGH RISK:** No `required_reviewers` protection rule is configured on GitHub `production`, so push-to-main deploy will not pause for human approval. |
| **Image digest pinning** | `cicd.yml` passes `IMAGE_DIGEST` from `build` job (`needs.build.outputs.image_digest`) to VM deploy. | **PASS** (digest-based release artifact). |
| **Rollback behavior** | `cicd.yml` supports `workflow_dispatch` `action: rollback` and automatic API rollback on deploy failure (`masterdb-local-rollback:<release_id>`, requiring unchanged PostgreSQL schema). | **PARTIAL:** Automatic rollback assumes backward-compatible PostgreSQL schema. |
| **Database migration safeguards** | `cmo.cmo_workflows` / `cmo.cmo_workflow_audit` use idempotent `CREATE TABLE IF NOT EXISTS` (`001_create_cmo_workflows.sql`) and `CMO_AUTO_MIGRATE=false` in production; `sarathi_replay.py` idempotently ensures `sarathi_consumed_tokens` / `sarathi_write_decisions`. | **PASS** (idempotent DDL; no destructive auto-drop). |

---

## 2. Recommended Safeguard Configuration (Do Not Apply Without Authorization)

1. **GitHub `production` Environment Protection Rule (`BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`):**
   - Add `required_reviewers` (at least 1–2 authorized leads, e.g., Kavy / Infra Owner).
   - Set `can_admins_bypass: false` (or `prevent_self_review: true`).
   - Restrict `deployment_branch_policy` to `protected_branches: true` (`main` only).
   - Example GitHub API / UI target state:
     ```json
     {
       "wait_timer": 0,
       "prevent_self_review": true,
       "reviewers": [{"type": "User", "id": "<authorized-reviewer-id>"}],
       "deployment_branch_policy": {"protected_branches": true, "custom_branch_policies": false}
     }
     ```
2. **CI/CD Workflow Trigger Hardening (`.github/workflows/cicd.yml`):**
   - Restrict `deploy` job to `github.event_name == 'workflow_dispatch'` (matching `deploy-production.yml` pattern) so merging a PR to `main` never auto-deploys without explicit dispatch and environment reviewer approval.
