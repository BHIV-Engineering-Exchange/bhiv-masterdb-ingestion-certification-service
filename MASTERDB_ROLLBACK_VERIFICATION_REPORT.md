# MasterDB Rollback Verification Report

**Script:** [scripts/vm_deploy_rollback.sh](scripts/vm_deploy_rollback.sh)  
**Test Suite:** [tests/test_cicd_deployment_governance.py](tests/test_cicd_deployment_governance.py)  
**Date:** 2026-12-17  

---

## 1. Rollback Defects Fixed

| Defect in Legacy `cicd.yml` | Fix in `scripts/vm_deploy_rollback.sh` |
|---|---|
| Saved unexpanded `${IMAGE_TAG}` in `history/compose_*.yml`, causing auto-rollback to re-run the broken new image and manual rollback to expand `${IMAGE_TAG}` to empty | Captures `docker inspect` `RepoDigests[0]` (or `Image` ID) into `history/previous_image.ref` and writes resolved immutable `image:` into `docker-compose.yml` & `history/compose_*.yml` |
| Did not verify previous image existed before replacing container | Runs `docker image inspect "$PREV_IMAGE"` before stopping `masterdb-api` |
| Did not back up `.env` | Saves `history/env_${TIMESTAMP}.bak` with `chmod 600` and restores on rollback |
| Only checked container `Health.Status`, ignoring `/ready` | Verifies container `healthy` AND HTTP `200` on both `/health` and `/ready` for both forward deploy and rollback |

---

## 2. Verified Production & Rollback Image Digests (Docker Hub Read-Only API)

| Role | Tag | Verified `linux/amd64` Immutable Digest | Last Pushed (UTC) |
|---|---|---|---|
| Current Production Image | `bhiv/masterdb-ingestion-certification-service:9f2f420` | `bhiv/masterdb-ingestion-certification-service@sha256:32d067548ecc7f4090fc2a93029da273ab94c568cbe9602c24e76d41ac1b49c2` | `2026-12-17T04:10:35Z` |
| Rollback Image | `bhiv/masterdb-ingestion-certification-service:2065d70` | `bhiv/masterdb-ingestion-certification-service@sha256:2dc02bb7a0f7deea7cf5448ddc1692943ce4b4369d61badef1b5dd83ecac5793` | `2026-12-14T05:35:57Z` |

---

## 3. Verification Status (Simulated vs. Real Container Blocker)

Executed `pytest tests/test_cicd_deployment_governance.py -v --tb=short` (`15/15 PASSED` total; `7/7` script simulation tests using isolated mock `docker` and `curl` binaries).
- **Local Docker Daemon Blocker:** Attempted to start Docker Desktop (`C:\Program Files\Docker\Docker\Docker Desktop.exe`), but the Linux engine (`//./pipe/dockerDesktopLinuxEngine`) failed to initialize within 90s on this host. Live container rollback remains an external VM/Docker-host verification item.
- **Invalid/Mutable Image Rejection (4 cases: empty, `:latest`, `:abc1234`, `@sha256:nothex`):** **4/4 PASSED** (exited non-zero with `ERROR:`, previous running image untouched).
- **`test_deploy_script_captures_previous_digest_and_succeeds`:** **PASSED** (captured `OLD_DIGEST` into `history/previous_image.ref`, backed up `env_*.bak` and `compose_*.yml`, deployed `NEW_DIGEST`).
- **`test_deploy_script_rolls_back_to_exact_previous_digest_on_health_failure`:** **PASSED** (simulated `/health`/`/ready` failure on `NEW_DIGEST`; automatically restored `OLD_DIGEST` and `docker-compose.yml` and exited non-zero).
- **`test_manual_rollback_restores_previous_immutable_digest`:** **PASSED** (`rollback` subcommand restored `OLD_DIGEST` and verified `/health` & `/ready`).

---

## 4. Database Migration Compatibility & When Automatic Rollback Is Unsafe

- **PostgreSQL Persistence:** `masterdb-postgres` (`postgres:16-alpine`) and volume `masterdb_postgres_data` are never stopped or removed during API deploy or rollback.
- **Safe Rollback Cases:** Application-only code changes (PR #24 `ArtifactStore`, PR #25 auth hardening) and additive/nullable schema changes are safe for automatic container rollback.
- **Unsafe Automatic Rollback Cases:** Destructive schema migrations (column drops, incompatible type changes, non-reversible data rewrites). In those cases, operators must restore from a pre-deployment `pg_dump` snapshot rather than rolling back the API container alone (`allow_migration_rollback` acknowledgement input is provided on `deploy-production.yml`).
