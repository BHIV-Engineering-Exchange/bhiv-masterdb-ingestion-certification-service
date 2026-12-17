# MasterDB Post-Deployment Verification Checklist

**Date:** 2026-12-17  
**Scope:** Executed by Alay / Release Owner immediately after an approved `workflow_dispatch` production deployment.

1. **Container & Digest Verification:**
   - Confirm `masterdb-api` is running the exact approved immutable `@sha256:...` digest (`docker inspect -f '{{index .RepoDigests 0}}' masterdb-api`).
   - Confirm `history/previous_image.ref` and `history/env_*.bak` (`0600`) were captured before cutover.
2. **Health & Readiness:**
   - `GET /health` -> HTTP `200` (`{"status": "ok"}`).
   - `GET /ready` -> HTTP `200` (`vajra_db: ok`).
3. **Authentication & Security Boundaries:**
   - Confirm RS256 privileged roles (`ADMIN`, `FOREST_OFFICER`, mixed-case) are rejected (`401`).
   - Confirm non-privileged RS256 `ecosystem-reader` remains functional on `GET /tantra/capabilities` (until Stage 2 retirement).
   - Confirm staging test caller `bhiv.masterdb.e2e_client.test.v1` is **not** registered in production `AUTH_SARATHI_CALLERS_JSON`.
   - Confirm `ArtifactStore` traversal `request_id` (e.g. `../cap-mangrove-monitoring`) is rejected with `422` in staging/authorized test.
4. **Logs & Clock Drift:**
   - Inspect container logs for startup errors or `SECURITY_DECISION` anomalies.
   - Verify host NTP (`timedatectl status`) shows `System clock synchronized: yes`.
