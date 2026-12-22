# MasterDB `.env` Duplicate Configuration Cleanup Report

**Date:** 2026-12-19  
**Status:** **`BLOCKED — STOPPED (No `.env` Modified; Production Copy Not Present Locally)`**  
**MasterDB Endpoint Checks:** **User-reported successful** *(not independently verified in this session)*.  
**Scope:** Local copy inspection only. No secrets were read in plaintext, printed, committed, or modified; no live services or production settings were touched.

---

## 1. Inspected Local Files (Redacted Duplicate-Key Audit)

| File Path | Unique Keys | Duplicate Keys | `MDU_BASE_URL` | `MASTERDB_DATABASE_URL` | `AUTH_ENTITLED_APPS_TANTRA_EXECUTION` |
|---|---:|---:|---|---|---|
| `bhiv-masterdb-ingestion-certification-service\.env.dev` | 9 | 0 | *(absent)* | `postgresql://<redacted>@127.0.0.1:5433/masterdb_dev` | *(absent)* |
| `bhiv-masterdb-ingestion-certification-service\.env.example` | 30 | 0 | `https://parakosha.blackholeinfiverse.com` | *(absent)* | `TANTRA` |
| `masterdb-main-wt\.env.example` | 30 | 0 | `https://parakosha.blackholeinfiverse.com` | *(absent)* | `TANTRA` |
| `masterdb-main-wt\.env.dev.example` | 18 | 0 | `<non-url>` | `sqlite:////app/dev_data/masterdb_dev.db` | *(absent)* |
| `C:\Users\Microsoft\Downloads\env` .. `env (5)` | 1–22 | 0 | *(absent)* | *(absent)* | *(absent)* |

*(Also checked `masterdb-local-staging-wt`, `masterdb-policy-split-wt`, `masterdb-cicd-wt`, `masterdb-hotfix-wt`, and `masterdb-pkg-hotfix-wt`: only `.env.example` and `.env.dev.example` templates are present.)*

---

## 2. Why Cleanup Is Stopped (Blockers & Ambiguities)

1. **Active Local Copy Not Supplied:** The production `MASTERDB_ENV_FILE` / `.env` containing the duplicate `MDU_BASE_URL`, `MASTERDB_DATABASE_URL`, and `AUTH_ENTITLED_APPS_TANTRA_EXECUTION` entries (previously referenced in `SARATHI_V15_IMPLEMENTATION_AND_OPS_GUIDE.md:58`) is not present in any local MasterDB workspace or `C:\Users\Microsoft\Downloads`.
2. **Unconfirmed Authoritative `MDU_BASE_URL`:** While `.env.example` lists `https://parakosha.blackholeinfiverse.com`, the two competing values inside the actual `MASTERDB_ENV_FILE` are not visible here and cannot be confirmed without inspecting the supplied copy.
3. **Unconfirmed Active `MASTERDB_DATABASE_URL`:** `.github/workflows/deploy-production.yml:140` appends `MASTERDB_DATABASE_URL=postgresql://masterdb:<redacted>@postgres:5432/masterdb` to `.env` during deployment. Without inspecting the actual `MASTERDB_ENV_FILE` entries, the active PostgreSQL target cannot be confirmed without guessing.

---

## 3. Unresolved Configuration Choices & Rayyan Review Checklist

1. **Supply Local Copy:** Provide the actual local copy of the production `.env` / `MASTERDB_ENV_FILE` containing the duplicate entries (never commit to GitHub).
2. **Confirm `MDU_BASE_URL`:** Confirm the effective runtime value inside `MASTERDB_ENV_FILE` (`.env.example` shows `https://parakosha.blackholeinfiverse.com`, which is unverified against the active VM `.env`).
3. **Confirm `MASTERDB_DATABASE_URL`:** Confirm the active PostgreSQL target and whether `MASTERDB_ENV_FILE` should omit `MASTERDB_DATABASE_URL` because `.github/workflows/deploy-production.yml:140` injects `postgresql://masterdb:<redacted>@postgres:5432/masterdb` automatically during deployment.
4. **Confirm `AUTH_ENTITLED_APPS_TANTRA_EXECUTION`:** Retain exactly one `AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA`.
5. **Preserve & Validate:** Once the copy is supplied and choices above are confirmed, remove only redundant entries, preserve all JWT settings, keys, credentials, and entitlements unchanged, validate `.env` syntax and zero duplicate keys, and deliver the corrected local `.env` + sanitized before/after diff to Rayyan.
