# MasterDB–Sarathi Deployment Checklist (For Alay / DevOps)

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Branch / PR:** `feat/vajra-sarathi-eddsa-auth` (`PR #23`)  
**Date:** 2026-12-16  

---

## 1. Required Environment Variables (No Secret Values Included)

Because `/run/secrets/...` files are not mounted in `docker-compose.yml`, supply `AUTH_SARATHI_PINNED_KEYS` and `AUTH_SARATHI_CALLERS_JSON` **inline** in the deployment `.env` / secret manager:

```env
ENVIRONMENT=production
JWT_ALGORITHM=RS256,EdDSA

# Shared PostgreSQL (REQUIRED when AUTH_SARATHI_ENABLED=true in production; SQLite is rejected)
MASTERDB_DATABASE_URL=postgresql+psycopg2://<USER>:<PASSWORD>@<PG_HOST>:<PORT>/<DB_NAME>

# Authoritative Sarathi v1.5 EdDSA Configuration
AUTH_SARATHI_ENABLED=true
AUTH_SARATHI_ISSUER=https://sarathi.bhiv.internal/authority
AUTH_SARATHI_AUDIENCE=masterdb
AUTH_SARATHI_PINNED_KEYS={"34c9360e7c217c451550d82a78a2321fbe219e4e8ca7abedbabd64428ec4b164":"-n20blueFa_FLURCtxozlATby0PqafpgQy7b4cR-V8I"}
AUTH_SARATHI_CALLERS_JSON={"bhiv.masterdb.e2e_client.test.v1":{"enabled":true,"roles":["ecosystem-reader"],"scopes":["masterdb:capabilities:read"],"entitlements":["TANTRA"],"allowed_policies":["masterdb.read@v1"],"allowed_operations":["masterdb:read"]}}

# Legacy RS256 Compatibility (Stage 1 Dual-Stack; remove in Stage 2)
AUTH_JWT_SECRET=<STRONG_32+_CHAR_SECRET>
AUTH_JWT_PUBLIC_KEY=<PEM_OR_BASE64_DER_PUBLIC_KEY>
AUTH_ISSUER=tantra-sarathi
AUTH_JWT_AUDIENCE=masterdb
AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER=TANTRA
```

- If `POST /tantra/access/request` is tested with `bhiv.masterdb.e2e_client.test.v1`, also set:
  `AUTH_ENTITLED_APPS_BHIV_MASTERDB_E2E_CLIENT_TEST_V1=TANTRA`.
- **Never** use non-production sample keys (`6a07e8cc...`, `619dc8d1...`) in Staging or Production.

---

## 2. Database Migration & Maintenance

- **Automatic Idempotent Migration:** `SarathiReplayStore` creates `sarathi_consumed_tokens` and `sarathi_write_decisions` in `MASTERDB_DATABASE_URL` on first use.
- **Scheduled Cleanup:** Schedule `SarathiReplayStore().purge_expired_jtis()` periodically (e.g. every 5–15 minutes) to prune expired `jti` rows while retaining `sarathi_write_decisions`.

---

## 3. Staged Rollout & Rollback

1. **Stage 1 (Staging Migration / Dual-Stack):** Deploy with `JWT_ALGORITHM=RS256,EdDSA`, `AUTH_SARATHI_ENABLED=true`, and NTP active (`<5s` skew vs Sarathi UTC). Verify `/ready` (`vajra_db: "ok"`). *(Phase 13 live Sarathi v1.5 E2E verified 13/13 PASS; Phase 14 security hardening verified 1,191 passed, 1 skipped, 0 failed.)*
2. **Stage 2 (Recommended Production Target — EdDSA-Only):** Run production with `JWT_ALGORITHM=EdDSA` and remove `AUTH_JWT_PUBLIC_KEY*` / `AUTH_ISSUER=tantra-sarathi` once staging migration is complete (retirement date set by Kavy).
3. **Rollback:** Set `AUTH_SARATHI_ENABLED=false` and `JWT_ALGORITHM=RS256` (disables EdDSA even if `AUTH_SARATHI_PINNED_KEYS` remains set; additive replay tables remain backward-compatible).
