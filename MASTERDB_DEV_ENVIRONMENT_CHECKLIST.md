# MASTERDB Dev Environment Provisioning & Deployment Checklist

**Owner:** MASTERDB Platform Owner / DevOps Engineering  
**Target Service:** Isolated Non-Production Dev Container (`docker-compose.dev.yml`)  
**Scope:** Non-production CMO integration testing (GET-only verification)  
**Date:** 2026-12-11  

> [!IMPORTANT]
> **Critical Guardrails:**
> - **Do not deploy without explicit Platform Owner approval.**
> - **Do not modify production** (`.github/workflows/cicd.yml`, `docker-compose.yml`, `.env`, Render production, `https://kosha.blackholeinfiverse.com`, `163.128.209.18:30308`).
> - **Do not write to live MDU** (`https://parakosha.blackholeinfiverse.com`).
> - **Do not weaken RS256 verification** or commit `.env.dev`, `*.pem`, `*.key`, or tokens.

---

## 1. Pre-Provisioning Code & Git Hygiene

- [x] **Duplicate-line syntax errors resolved** in `auth/service.py` and `main.py` without altering auth logic (`python -m py_compile` passed).
- [x] **`.gitignore` exception added** (`!.env.dev.example` and `!.env.example` in `.gitignore`) while `.env*` continues ignoring `.env` and `.env.dev`.
- [ ] **Git hygiene check before commit/deploy:**
  - Confirm `git check-ignore -v .env.dev` reports `.gitignore:27:.env*`.
  - Confirm `git status` shows no `.env`, `.env.dev`, `*.pem`, `*.key`, or credential files staged.
  - Confirm `git diff .github/workflows/cicd.yml docker-compose.yml` is empty.

---

## 2. Exact Secrets Required from Authorized Identity & DevOps Owners

| Secret / Credential | Provisioning Owner | Target Destination | Format / Constraints |
|---|---|---|---|
| **Dev/Staging Sarathi RS256 Public Key** (`AUTH_JWT_PUBLIC_KEY`) | **TANTRA Sarathi / Identity Team** | `.env.dev` (or Dev secret manager) | PEM SPKI public key (`>= 2048`-bit RSA), single-line `\n`-escaped without surrounding quotes (or mounted file via `AUTH_JWT_PUBLIC_KEY_PATH`). |
| **CMO Actor RS256 Bearer Token** (`MASTERDB_DEV_BEARER_TOKEN`) | **TANTRA Sarathi / Identity Team** | CMO test runner / secure local file | Signed with Sarathi Dev RSA private key (`alg: RS256`, `iss: tantra-sarathi`, `aud: masterdb`, `sub: cmo-agent`, `roles: ["cmo-agent", "ecosystem-reader"]`, `scopes: ["masterdb:capabilities:read"]`, finite `exp`, unique `jti`). |
| **Dev `AUTH_JWT_SECRET`** | **MASTERDB DevOps / Platform Owner** | `.env.dev` | `>= 32`-char random hex (`python -c "import secrets; print(secrets.token_hex(32))"`). Must differ from production. |
| **Dev `AUTH_PASSWORD`** *(if local `/auth/token` needed)* | **MASTERDB DevOps / Platform Owner** | `.env.dev` | High-entropy Dev-only password; distinct from `ADMIN_PASSWORD` and production. |
| **Dev `ADMIN_PASSWORD`** *(if Dev admin revocation/config needed)* | **MASTERDB DevOps / Platform Owner** | `.env.dev` | High-entropy Dev-only admin password; distinct from `AUTH_PASSWORD` and production. |

---

## 3. Variable-by-Variable `.env.dev` Creation Checklist

Copy `.env.dev.example` to `.env.dev` (never commit `.env.dev`) and validate every entry:

- [ ] `ENVIRONMENT=development` (non-production mode; never `production` for Dev sandbox).
- [ ] `JWT_ALGORITHM=RS256` (keeps RS256 default active).
- [ ] `MASTERDB_STORAGE_DIR=/app/dev_data` (isolated Dev path).
- [ ] `MASTERDB_DATABASE_URL=sqlite:////app/dev_data/masterdb_dev.db` (isolated Dev SQLite DB; does not touch Postgres `masterdb-postgres`).
- [ ] `AUTH_REVOCATION_STORE_PATH=/app/dev_data/revoked_tokens.json` (persistent Dev revocation ledger).
- [ ] `AUTH_JWT_PUBLIC_KEY` replaced with real Dev RSA public key PEM (unquoted single-line `\n`-escaped) or `AUTH_JWT_PUBLIC_KEY_PATH` set to mounted `.pem`.
- [ ] `AUTH_ISSUER=tantra-sarathi,masterdb`
- [ ] `AUTH_JWT_AUDIENCE=masterdb,tantra-bridge`
- [ ] `AUTH_JWT_SECRET` replaced with freshly generated 64-char hex secret.
- [ ] `AUTH_ALLOWED_ACTORS=cmo-agent,dev-reader`
- [ ] `AUTH_PASSWORD` replaced with freshly generated Dev password.
- [ ] `ADMIN_PASSWORD` replaced with distinct freshly generated Dev admin password.
- [ ] `AUTH_ROLES_CMO_AGENT=ecosystem-reader,cmo-agent`
- [ ] `AUTH_ENTITLED_APPS_CMO_AGENT=CMO_AGENT,cmo-agent`
- [ ] `MDU_BASE_URL=` and `MDU_API_KEY=` **left empty** (verified zero outbound writes to live MDU).
- [ ] `PRAVAH_BHIV_BUCKET=` and `PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE=` **omitted/empty**.
- [ ] `RATE_LIMIT_MAX_REQUESTS=120` and `RATE_LIMIT_WINDOW_SECONDS=60`.

---

## 4. Docker Compose Isolation & Runtime Pre-Flight Checklist

Verify `docker-compose.dev.yml` isolation **before** starting (only after `.env.dev` exists and approval is granted):

- [ ] **Compose syntax validation:**
  ```powershell
  docker compose -f docker-compose.dev.yml config --quiet
  ```
- [ ] **Separate database verified:** Uses `sqlite:////app/dev_data/masterdb_dev.db`; no `postgres` service or `masterdb_postgres_data` volume attached.
- [ ] **Separate storage verified:** Uses dedicated volume `masterdb_dev_data:/app/dev_data`; shares zero volumes with `docker-compose.yml` (`masterdb_datasets`, `masterdb_reports`, `masterdb_registry_store`, etc.).
- [ ] **Localhost-only binding verified:** Port mapping is `127.0.0.1:8001:8000` (not `0.0.0.0:30308`).
- [ ] **Container non-root `appuser` volume permission check:** `Dockerfile` runs as `USER appuser` and `/app/dev_data` is not pre-created in `Dockerfile`. On first Linux container startup, verify `appuser` can write `/app/dev_data` (or pre-initialize volume permissions) so SQLite/revocation persistence does not fail with `PermissionError`.
- [ ] **Separate network verified:** Uses `masterdb-dev-network`, isolated from `masterdb-network`.

---

## 5. Post-Approval Startup & Health Verification

Run **only after explicit Platform Owner approval**:

```powershell
# 1. Start isolated Dev container
docker compose -f docker-compose.dev.yml up -d --build

# 2. Verify health, readiness, and MDU isolation
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8001/health"
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8001/ready"
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8001/mdu/status"  # Expect configured: false

# 3. Verify fail-closed auth (no token -> 401)
try { Invoke-WebRequest -Method Get -Uri "http://127.0.0.1:8001/capabilities" } catch { $_.Exception.Response.StatusCode }
```

---

## 6. Five Approved GET-Only CMO Verification Checks

Execute with `Authorization: Bearer <CMO_RS256_TOKEN>` (never log or print token):

1. **Discovery (`GET`):**
   - `GET http://127.0.0.1:8001/capabilities?domain=marketing` -> Expect `200 OK` (`cap-cmo-marketing-intelligence`).
   - `GET http://127.0.0.1:8001/capabilities/cap-cmo-marketing-intelligence` -> Expect `200 OK`.
   - `GET http://127.0.0.1:8001/discovery/packages` -> Expect `200 OK` (`count: 0` unless Dev package seeded).
2. **Schema (`GET`):**
   - `GET http://127.0.0.1:8001/capabilities/cap-cmo-marketing-intelligence/contract` -> Expect `200 OK` (`inputs`, `outputs`, `mdu_contract_ref`).
   - `GET http://127.0.0.1:8001/datasets/ds-cmo-marketing-001/schema` -> Expect `200 OK` (`source: "placeholder"` / `"registry-declared"`, no live MDU call).
3. **Provenance (`GET`):**
   - `GET http://127.0.0.1:8001/datasets/ds-cmo-marketing-001/provenance` -> Expect `404` on empty Dev package store unless `ds-cmo-marketing-001` package is pre-seeded (`200` if seeded).
4. **Relationships (`GET`):**
   - `GET http://127.0.0.1:8001/bcaes/registries` -> Expect `200 OK`.
   - `GET http://127.0.0.1:8001/bcaes/relationships/{object_id}` -> Expect `200` for seeded `object_id`, `404` on unseeded object.
5. **Validation (`GET`):**
   - `GET http://127.0.0.1:8001/bcaes/validate/architecture` -> Expect `200 OK`.
   - `GET http://127.0.0.1:8001/status/ds-cmo-marketing-001` and `GET http://127.0.0.1:8001/report/ds-cmo-marketing-001` -> Expect `404` on empty Dev report store unless a validation report is seeded (`200` if seeded).

---

## 7. Teardown / Rollback

```powershell
docker compose -f docker-compose.dev.yml down -v
```
