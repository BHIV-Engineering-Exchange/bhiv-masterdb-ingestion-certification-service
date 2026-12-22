# MasterDB Updated `.env` Audit Report (`env_(7)`)

**Date:** 2026-12-19  
**Files Compared (Strictly Redacted):** `env_(6)` (`75` lines, `4,231` bytes, `22` unique keys, `3` duplicates) vs. `env_(7)` (`71` lines, `3,992` bytes, `22` unique keys, **`0` duplicates**)  
**Final Verdict:** **`HISTORICAL — SUPERSEDED BY INTERNAL POSTGRESQL DECISION (Kavy)`**  
> **Superseding Decision Note (2026-12-19 / 2026-12-22):** Kavy's later decision **retains internal PostgreSQL at `postgres:5432/masterdb`** (external PostgreSQL migration canceled). In `env_(7)`, decoded `MASTERDB_DATABASE_URL` password **matches** `POSTGRES_PASSWORD` (`password_match=True`, `len=25`); `url_matches_deploy_template=False` reflects raw vs. URL-encoded password representation rather than a credential mismatch. The `env_(6)` -> `env_(7)` `POSTGRES_PASSWORD` length change (`27` -> `25`) remains **unconfirmed**, and the `audit_records` concurrency failure and `deploy-production.yml:136-140` duplicate-variable risk remain **`OPEN`**.

---

## 1. Validation Summary

| Check | Result | Evidence |
|---|---|---|
| **Syntax Check** | **PASS** | `0` malformed lines / anomalies in `env_(7)`. |
| **Duplicate Keys** | **PASS** | **`0` duplicate keys** (all `3` duplicates from `env_(6)` resolved). |
| **Key Preservation** | **PASS** | Exact same `22` unique keys (`0` added, `0` removed). |
| **`MDU_BASE_URL` (Kavy-Approved)** | **PASS** | Single entry at `L008`: `https://parakosha.blackholeinfiverse.com` (`sha256:be7e8c36` unchanged). |
| **`AUTH_ENTITLED_APPS_TANTRA_EXECUTION` (Kavy-Approved)** | **PASS** | Single entry at `L062`: `TANTRA` (`sha256:07538dbd` unchanged). |
| **RS256 & Auth Invariants** | **PASS** | `JWT_ALGORITHM=RS256`, `AUTH_ISSUER=tantra-sarathi`, `AUTH_JWT_AUDIENCE=masterdb`, `AUTH_JWT_PUBLIC_KEY` (`sha256:7d4b6ba2`), `AUTH_JWT_SECRET` (`sha256:57428859`), `AUTH_PASSWORD` (`sha256:1f477039`), `AUTH_ENTITLED_APPS_TANTRA_CORE=TANTRA`, `AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER=TANTRA` all preserved unchanged. Both TANTRA policies remain fail-closed (`confirmed: False`). |
| **`MASTERDB_DATABASE_URL` Selection** | **BLOCKED** | `env_(7)` **removed** external `dpg-da23fi0jo6nc73fjau5g-a/masterdb_db` (`env_(6)` L037) and **kept** internal `postgres:5432/masterdb` (`env_(7)` L054), contradicting Kavy's external PostgreSQL direction and lacking runtime VM verification. |
| **`POSTGRES_PASSWORD` / DB Credential Integrity** | **FLAGGED** | **`POSTGRES_PASSWORD` changed from `len=27 (sha256:6767de92)` to `len=25 (sha256:b249ade0)`**, and `MASTERDB_DATABASE_URL` hash changed from `sha256:35e8069c` to `sha256:ba900786`! Must confirm with Alay whether intentional, redacted/placeholder, or truncated. |
| **`deploy-production.yml:140` Override Risk** | **FLAGGED** | `.github/workflows/deploy-production.yml:140` appends `MASTERDB_DATABASE_URL=postgresql://masterdb:<url-encoded POSTGRES_PASSWORD>@postgres:5432/masterdb` on every deploy, which overrides any external URL inside `MASTERDB_ENV_FILE`. |

---

## 2. Preserved Unchanged Settings (`18` Keys)

All other keys matched `env_(6)` identically (by value or SHA-256 hash): `ENVIRONMENT=production`, `MDU_API_KEY` (`len=46, sha256:15032c66`), `AUTH_JWT_SECRET` (`len=64, sha256:57428859`), `MASTERDB_STORAGE_DIR=/tmp/masterdb`, `PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE` (empty), `RATE_LIMIT_MAX_REQUESTS=120`, `RATE_LIMIT_WINDOW_SECONDS=60`, `POSTGRES_DB=masterdb`, `POSTGRES_USER=masterdb`, `AUTH_PASSWORD` (`len=64, sha256:1f477039`), `AUTH_JWT_PUBLIC_KEY` (`len=392, sha256:7d4b6ba2`), `AUTH_ISSUER=tantra-sarathi`, `AUTH_AUDIENCE` (`len=8, sha256:c86e54f4`), `AUTH_ENTITLED_APPS_TANTRA_CORE=TANTRA`, `PRAVESH_AUTH_API_URL=https://pravesh.blackholeinfiverse.com/api`, `JWT_ALGORITHM=RS256`, `AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER=TANTRA`, `AUTH_JWT_AUDIENCE=masterdb`.
