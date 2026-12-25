# MasterDB Production `.env` Cleanup Change Summary (Rayyan Review)

**Date:** 2026-12-19  
**Source File:** `env_(6)` (`75` lines, `4,231` bytes, `22` unique keys, `3` duplicate keys, `0` syntax anomalies)  
**Final Status:** **`HISTORICAL — SUPERSEDED BY INTERNAL POSTGRESQL DECISION (Kavy)`**  
> **Superseding Decision Note (2026-12-19 / 2026-12-22):** Kavy's later owner decision **retains internal PostgreSQL at `postgres:5432/masterdb`** (no external PostgreSQL migration). Historical external-DB references below are preserved for audit traceability only. The `POSTGRES_PASSWORD` length change (`env_(6)` `len=27` -> `env_(7)` `len=25`) remains **unconfirmed**; raw vs. URL-encoded password representation (`url_matches_deploy_template=False`) is distinct from an actual credential mismatch (`password_match=True` when decoded). The `audit_records` concurrency failure and `deploy-production.yml:136-140` duplicate-variable risk remain **`OPEN`**.  
**Scope:** Local, read-only/draft preparation only. No live VM changes, service restarts, deployments, policy activations, secret commits, or GitHub pushes performed.

---

## 1. Duplicate Keys Identified in `env_(6)`

| Variable | Occurrences | Values (Redacted) | Resolution Status |
|---|---|---|---|
| `MDU_BASE_URL` | L008, L062 | Both `https://parakosha.blackholeinfiverse.com` | **Safe to deduplicate** -> keep single `https://parakosha.blackholeinfiverse.com` (Kavy-approved). |
| `AUTH_ENTITLED_APPS_TANTRA_EXECUTION` | L060, L066 | Both `TANTRA` | **Safe to deduplicate** -> keep single `TANTRA` (Kavy-approved). |
| `MASTERDB_DATABASE_URL` | **L037, L055** | **L037:** `postgresql://<redacted>@dpg-da23fi0jo6nc73fjau5g-a/masterdb_db`<br>**L055:** `postgresql://<redacted>@postgres:5432/masterdb` | **CONFLICT — `BLOCKED` PENDING RUNTIME VERIFICATION.** In standard `.env` loaders, **L055 (last definition) overrides L037**. |

---

## 2. Critical Comparison with `.github/workflows/deploy-production.yml`

Lines `L052–L055` of `env_(6)`:
```text
L052 POSTGRES_DB = masterdb
L053 POSTGRES_USER = masterdb
L054 POSTGRES_PASSWORD = <redacted len=27>
L055 MASTERDB_DATABASE_URL = postgresql://<redacted>@postgres:5432/masterdb
```
match **line-for-line** what `.github/workflows/deploy-production.yml:136-140` appends on every deploy!
- **Key Risk:** Kavy confirmed `MASTERDB_DATABASE_URL` should use **external PostgreSQL** (`dpg-da23fi0jo6nc73fjau5g-a/masterdb_db` at `L037`), yet **`L055` (`@postgres:5432/masterdb`) is sitting *after* `L037`**, so standard `.env` parsers (`python-dotenv`, Docker Compose `env_file`) resolve **`@postgres:5432/masterdb`** as the effective runtime URL — meaning the live container may actually be connected to the internal Docker `postgres` container instead of `dpg-da23fi0jo6nc73fjau5g-a/masterdb_db`!
- **Note on `AUTH_ENTITLED_APPS_*`:** All existing entitlements (`TANTRA_EXECUTION=TANTRA`, `TANTRA_CORE`, `TANTRA_SARATHI_READER`) are preserved unchanged; both new TANTRA policies (`masterdb.tantra.access.request@v1`, `masterdb.tantra.retrieve@v1`) remain fail-closed (`confirmed: False`).
- **Note on Auth:** `JWT_ALGORITHM=RS256`, `AUTH_ISSUER=tantra-sarathi`, `AUTH_JWT_AUDIENCE=masterdb`, `AUTH_JWT_PUBLIC_KEY`, and all secrets are preserved unchanged.

---

## 3. Remaining Blocker & Required Actions Before Finalizing

1. **Alay (DevOps) — Verify Effective Live Database Identity:** Run on `masterdb-api` (no secrets printed):
   ```bash
   docker exec masterdb-api python3 -c '
   import os, urllib.parse
   u = urllib.parse.urlparse(os.environ.get("MASTERDB_DATABASE_URL", ""))
   print("host=", u.hostname, "port=", u.port, "db=", u.path.lstrip("/"))
   '
   docker exec masterdb-api python3 -c '
   import os, psycopg2
   conn = psycopg2.connect(os.environ["MASTERDB_DATABASE_URL"])
   cur = conn.cursor()
   cur.execute("SELECT current_database(), inet_server_addr(), inet_server_port(), version();")
   print(cur.fetchone())
   conn.close()
   '
   ```
2. **Alay / Kavy / Rayyan — Decide Database Target & Fix Workflow:**
   - If **external PostgreSQL** (`dpg-da23fi0jo6nc73fjau5g-a/masterdb_db`) is authoritative: remove `L055` (and review whether `L052–L054` `POSTGRES_*` are unused) **AND** update `.github/workflows/deploy-production.yml:140` in a separate reviewed PR so future deploys stop re-injecting internal `@postgres:5432/masterdb`.
   - If **internal Docker PostgreSQL** (`postgres:5432/masterdb`) is actually the live database holding production data: **do not switch** `MASTERDB_DATABASE_URL` to `L037` without a planned data migration and Kavy's explicit approval.
3. **Final Step After Confirmation:** Once Alay supplies the runtime DB identity and Kavy confirms which URL is active, generate the final non-committed cleaned `.env` (removing only the 3 duplicate lines, preserving all 19 other variables byte-for-byte) for Rayyan's sign-off.
