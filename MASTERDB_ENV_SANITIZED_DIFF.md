# MasterDB Production `.env` Sanitized Diff & Non-Deployable Review Draft

**Date:** 2026-12-19  
**Source Inspected:** `env_(6)` (`75` lines, `4,231` bytes, `22` unique keys, **`3` duplicate keys**, `0` syntax anomalies)  
**Final Status:** **`HISTORICAL — SUPERSEDED BY INTERNAL POSTGRESQL DECISION (Kavy)`**  
> **Superseding Decision Note (2026-12-19 / 2026-12-22):** Kavy's later decision **retains internal PostgreSQL at `postgres:5432/masterdb`**. Historical `dpg-da23fi0jo6nc73fjau5g-a/masterdb_db` diff lines are preserved for audit history only. `POSTGRES_PASSWORD` length change (`27` -> `25`) remains **unconfirmed**; `audit_records` concurrency failure and `deploy-production.yml:136-140` duplicate-variable risk remain **`OPEN`**.  
**Note:** Because Alay's active runtime PostgreSQL identity check (`current_database()`, `inet_server_addr()`, `inet_server_port()`, `version()`) has not yet been provided, **no deployable `.env` was finalized** and all secrets remain strictly redacted.

---

## 1. Exact Sanitized Before / After Diff (`env_(6)`)

```diff
--- env_(6) (75 lines, 22 unique keys, 3 duplicate keys)
+++ MASTERDB_ENV_CLEANED_REVIEW.draft (NON-DEPLOYABLE — redacted review draft, 22 unique keys, 0 duplicates)
@@ L008 / L062 — MDU_BASE_URL (identical duplicate; Kavy-approved) @@
-MDU_BASE_URL=https://parakosha.blackholeinfiverse.com   # L008 (retained)
-MDU_BASE_URL=https://parakosha.blackholeinfiverse.com   # L062 (duplicate removed)
+MDU_BASE_URL=https://parakosha.blackholeinfiverse.com

@@ L037 / L055 — MASTERDB_DATABASE_URL (CONFLICTING duplicate — last-definition-wins!) @@
-MASTERDB_DATABASE_URL=postgresql://<redacted>@dpg-da23fi0jo6nc73fjau5g-a/masterdb_db   # L037 (external PostgreSQL)
-MASTERDB_DATABASE_URL=postgresql://<redacted>@postgres:5432/masterdb                   # L055 (internal Docker Compose; overrides L037!)
+# PENDING RUNTIME VERIFICATION (Alay):
+# Confirm whether active masterdb-api connects to external dpg-da23fi0jo6nc73fjau5g-a/masterdb_db (L037)
+# OR internal postgres:5432/masterdb (L055, appended by .github/workflows/deploy-production.yml:140).
+MASTERDB_DATABASE_URL=postgresql://<redacted>@<PENDING_RUNTIME_VERIFIED_HOST>/<PENDING_DB_NAME>

@@ L060 / L066 — AUTH_ENTITLED_APPS_TANTRA_EXECUTION (identical duplicate; Kavy-approved) @@
-AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA   # L060 (retained)
-AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA   # L066 (duplicate removed)
+AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA
```

---

## 2. Non-Deployable Redacted Review Draft (`22` Unique Keys, `0` Duplicates)

```env
ENVIRONMENT=production
MDU_BASE_URL=https://parakosha.blackholeinfiverse.com
MDU_API_KEY=<redacted len=46>
AUTH_JWT_SECRET=<redacted len=64>
MASTERDB_STORAGE_DIR=/tmp/masterdb
MASTERDB_DATABASE_URL=postgresql://<redacted>@<PENDING_RUNTIME_VERIFIED_HOST>/<PENDING_DB_NAME>
PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE=<redacted len=0>
RATE_LIMIT_MAX_REQUESTS=<redacted len=3>
RATE_LIMIT_WINDOW_SECONDS=<redacted len=2>
POSTGRES_DB=masterdb
POSTGRES_USER=masterdb
POSTGRES_PASSWORD=<redacted len=27>
AUTH_PASSWORD=<redacted len=64>
AUTH_JWT_PUBLIC_KEY=<redacted len=392>
AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA
AUTH_ISSUER=tantra-sarathi
AUTH_AUDIENCE=<redacted len=8>
AUTH_ENTITLED_APPS_TANTRA_CORE=<redacted len=6>
PRAVESH_AUTH_API_URL=<redacted len=42>
JWT_ALGORITHM=RS256
AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER=<redacted len=6>
AUTH_JWT_AUDIENCE=masterdb
```

> **Preservation Guarantee:** All `19` non-duplicate variables, `JWT_ALGORITHM=RS256`, `AUTH_ISSUER=tantra-sarathi`, `AUTH_JWT_AUDIENCE=masterdb`, `AUTH_JWT_PUBLIC_KEY`, existing entitlements, and credentials are preserved unchanged. Both TANTRA policies remain fail-closed (`confirmed: False`).
