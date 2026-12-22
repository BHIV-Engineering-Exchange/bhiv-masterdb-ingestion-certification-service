# MasterDB `.env` Review Handoff (For Rayyan, Alay & Kavy)

**Date:** 2026-12-19  
**Deployment Approval Status:** **`HISTORICAL — SUPERSEDED BY INTERNAL POSTGRESQL DECISION (Kavy)`**  
> **Superseding Decision Note (2026-12-19 / 2026-12-22):** Kavy's later decision **retains internal PostgreSQL at `postgres:5432/masterdb`**. Historical external-DB notes below are retained for audit traceability. `POSTGRES_PASSWORD` length change (`27` -> `25`) remains **unconfirmed**; raw vs. URL-encoded password representation is distinct from an actual credential mismatch (`password_match=True` after URL decoding). The `audit_records` concurrency failure and `deploy-production.yml:136-140` duplicate-variable risk remain **`OPEN`**.

---

## 1. What Passed in `env_(7)`
- Zero duplicate keys (`22` unique keys, `0` duplicates, `0` syntax anomalies).
- `MDU_BASE_URL=https://parakosha.blackholeinfiverse.com` (single entry, Kavy-approved).
- `AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA` (single entry, Kavy-approved).
- All RS256 auth settings (`JWT_ALGORITHM=RS256`, `AUTH_ISSUER=tantra-sarathi`, `AUTH_JWT_AUDIENCE=masterdb`, `AUTH_JWT_PUBLIC_KEY`, `AUTH_JWT_SECRET`, `AUTH_PASSWORD`), entitlements (`TANTRA_CORE=TANTRA`, `TANTRA_SARATHI_READER=TANTRA`), and fail-closed TANTRA policies (`confirmed: False`) are unchanged.

---

## 2. What Remains Blocked / Must Be Confirmed Before Deployment
1. **Confirm Active Database Target (`Alay` -> `Kavy` / `Rayyan`):**
   - `env_(7)` removed the external Render-style URL (`dpg-da23fi0jo6nc73fjau5g-a/masterdb_db`) and kept internal `postgres:5432/masterdb`.
   - Run the read-only DB identity check on `masterdb-api` and share only `host`, `port`, `db`, `inet_server_addr`, `inet_server_port`, and PostgreSQL `version` (zero credentials).
2. **Confirm `POSTGRES_PASSWORD` / `MASTERDB_DATABASE_URL` Hash Change (`Alay`):**
   - `POSTGRES_PASSWORD` changed from `len=27 (sha256:6767de92)` in `env_(6)` to `len=25 (sha256:b249ade0)` in `env_(7)`, and `MASTERDB_DATABASE_URL` changed from `sha256:35e8069c` to `sha256:ba900786`.
   - Confirm whether this was intentional rotation, placeholder redaction, or accidental truncation before updating GitHub secrets.
3. **Resolve `deploy-production.yml:140` Override (`Alay` / `Kavy`):**
   - `.github/workflows/deploy-production.yml:140` appends `MASTERDB_DATABASE_URL=postgresql://masterdb:<url-encoded POSTGRES_PASSWORD>@postgres:5432/masterdb` on every deploy. If external PostgreSQL (`dpg-da23fi0jo6nc73fjau5g-a/masterdb_db`) is authoritative, `deploy-production.yml:140` must be updated in a separate reviewed PR before deploying.
4. **No Live Action Taken:** No `.env` committed, no secrets printed, no deployment, no restart, and no policy activation performed.
