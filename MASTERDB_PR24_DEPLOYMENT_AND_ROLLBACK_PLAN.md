# MasterDB PR #24 Deployment and Rollback Plan

**Pull Request:** `PR #24` (`fix/artifactstore-path-traversal` → `main`, commit `d6e431f`)  
**Base:** `origin/main` (`9f2f420`)  
**Date:** 2026-12-17  

---

## 1. Deployment Scope & Affected Services

- **Files Changed (4 files, `+235 / -7`):**
  - `services/artifact_store.py`: Strict safe-segment validation (`^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$`, blocking `..`, `/`, `\`, `:`, `\x00`) and resolved-path containment (`resolve().relative_to(base)` + symlink rejection) across `report_path`, `save`, `load`, `delete`, `persist_target_dataset`, `get_target_dataset`, and `list_target_records`.
  - `models.py`: Strict `request_id` validation (`^[A-Za-z0-9_-]{1,64}$`) on `CapabilityAccessRequest` and `CapabilityRetrieveRequest`.
  - `services/capability_registry_service.py`: Defense-in-depth `request_id` validation in `request_access()` and `get_access_contract()`.
  - `tests/test_artifact_store_security.py`: 37 regression test cases covering legitimate operations, path traversal, Windows path escapes, symlink escapes, and all 3 access-request route aliases (`/tantra/access/request`, `/access/request`, `/capabilities/access/request`).
- **Affected Services / Routes:**
  - All `ArtifactStore`-backed stores (`capability_store`, `grant_store`, `dam_feature_store_attributes`, `dam_feature_store_geometries`, `reports`).
  - Access-request route aliases: `POST /tantra/access/request`, `POST /access/request`, `POST /capabilities/access/request`.
  - Capability retrieval and grant resolution (`get_access_contract`).
- **No Database Migration Required:** Purely application-level input validation and filesystem path containment.

---

## 2. CI/CD Auto-Deploy Behavior & Approval Gate Preservation

> **Critical CI/CD Observation (`.github/workflows/cicd.yml:121-131`):**
> The `deploy` job (`Deploy to VM`) has:
> ```yaml
> if: |
>   github.event_name == 'push' ||
>   (github.event_name == 'workflow_dispatch' &&
>    github.event.inputs.action == 'deploy')
> ```
> **Because `.github/workflows/cicd.yml` triggers `on: push: branches: [main]`, merging PR #24 into `main` WILL automatically trigger production VM deployment (`Deploy to VM`) after `test` and `build` succeed.**

### Preserving Separate Approval Gates
1. **Option A (Recommended before merge):** Configure a GitHub `production` Environment with **Required Reviewers** on the `deploy` job (or remove `github.event_name == 'push'` from `deploy.if` so production deployment only runs on `workflow_dispatch` with `action=deploy`).
2. **Option B (If workflow unchanged):** Hold merging PR #24 until **both** Kavy's code-review approval and production deployment window authorization are granted, because merge → `push` to `main` → auto-deploy.

---

## 3. Rollback Procedure

1. **Automated CI/CD Rollback:** Trigger `.github/workflows/cicd.yml` via `workflow_dispatch` with `action=rollback` (reverts to the previous deployed image/snapshot in `$DEPLOY_DIR/history`).
2. **Git Revert:** If rolling back in `main`, `git revert <merge_commit_sha>` and push to `main` (re-deploys prior baseline; no schema rollback needed).

---

## 4. Post-Deployment Verification

1. `GET /health` → `200 {"status": "ok"}`.
2. `GET /ready` → `200 {"status": "ok", "checks": {..., "vajra_db": "ok"}}`.
3. Verify legitimate capability discovery (`GET /tantra/capabilities` → `200`) and dams ingestion (`POST /dams/ingest`) continue to function normally.
4. Verify an invalid traversal `request_id` (e.g. `../cap-mangrove-monitoring`) on `POST /tantra/access/request` is rejected with HTTP `422` (do not probe production with destructive payloads; verify via authorized test token or staging).
