# MASTERDB Non-Production (Dev) Provisioning & CMO Integration Plan

**Document Type:** DevOps & Backend Security Implementation Plan (Pre-Execution / Approval Required)  
**Target Repository:** `masterdb-ingestion-certification-service` (`main` @ `284ef75e81ab13573238da79b6fbe1cd974ad8bf`)  
**Audience:** MASTERDB Platform Owner  
**Date:** 2026-12-11  

> [!CAUTION]
> **Execution & Security Guardrails:**
> - **No production modifications:** Production endpoints (`https://kosha.blackholeinfiverse.com`, `https://bhiv-masterdb-ingestion-certification.onrender.com`, VM `163.128.209.18:30308`), production secrets, and `.github/workflows/cicd.yml` remain **untouched**.
> - **No live MDU writes:** `MDU_BASE_URL` and `MDU_API_KEY` must remain **unset** (or point to an isolated local/dev stub) in Dev so zero write or mutating traffic reaches `https://parakosha.blackholeinfiverse.com`.
> - **No invented credentials or weakened RS256:** All secret/key placeholders below must be generated locally or supplied by TANTRA Sarathi. RS256 verification rules in `auth/service.py` and `security/middleware.py` are preserved intact.
> - **No deployment without explicit approval:** This document is a plan + proposed patch only; no files were modified and no services were deployed.

---

## 1. Existing Authentication & Deployment Inspection Summary

### 1.1 Authentication Implementation (`auth/` & `security/`)
- **`auth/service.py` (`AuthService`):**
  - `JWT_ALGORITHM` (`auth/service.py:26`) defaults to `RS256` and only accepts `RS256` or `HS256`.
  - When `ENVIRONMENT` / `APP_ENV` / `MASTERDB_ENV` is `production` or `prod`:
    - `AUTH_JWT_SECRET` (or `JWT_SECRET`) is required (`auth/service.py:115-119`).
    - `JWT_ALGORITHM=HS256` raises `RuntimeError` (`auth/service.py:122-124`).
    - `AUTH_JWT_PUBLIC_KEY` or `AUTH_JWT_PUBLIC_KEY_PATH` (RSA >= 2048 bits) is mandatory (`auth/service.py:127-138`).
    - `POST /auth/token` fails closed with HTTP `403` (`"Local token issuance is prohibited in production mode."`, `auth/service.py:295-296`).
    - `decode_token()` rejects incoming `HS256` tokens (`auth/service.py:556-557`) and rejects issuer `masterdb-test-fixture` (`auth/service.py:497-498`).
  - When `ENVIRONMENT` is non-production (e.g., `development` or `staging`):
    - Both `RS256` (verified against `AUTH_JWT_PUBLIC_KEY` / `_PATH`) and `HS256` (verified against `AUTH_JWT_SECRET` / `JWT_SECRET`) are accepted by `decode_token()`.
    - `POST /auth/token` (`main.py:2139-2157`) is enabled **only if** `AUTH_JWT_SECRET`, `AUTH_ALLOWED_ACTORS`, and `AUTH_PASSWORD`/`MASTERDB_AUTH_PASSWORD`/`ADMIN_PASSWORD` are configured. Caller-supplied `roles` are ignored; roles are resolved server-side via `resolve_roles()`.
  - Token revocation is supported in memory and persisted to `AUTH_REVOCATION_STORE_PATH` (or `$MASTERDB_STORAGE_DIR/revoked_tokens.json`, `auth/service.py:172-177`).
- **`auth/dependencies.py` & `auth/models.py`:**
  - `get_identity` enforces `Authorization: Bearer <JWT>` (`401 DENY:MISSING_IDENTITY` / `DENY:INVALID_CREDENTIALS`).
  - `require_capabilities_read` (`require_scope("masterdb:capabilities:read")`) validates `ADMIN_ROLES` (`bhiv-admin`, `admin`, `ADMIN`), `*` scope, explicit `scopes`, or `ROLE_PERMISSIONS` (`operator`, `bcaes-editor`, `ingest:operator`, `ecosystem-reader`, `FOREST_OFFICER`). Note: plain `viewer` and `dashboard-viewer` map to `[]` in `ROLE_PERMISSIONS`.
- **`security/middleware.py` (`RS256JWTVerifier` & `SecurityMiddleware`):**
  - Protects `/production/*` routes with mandatory `RS256` + `jti` replay mitigation (`ReplayMitigationTable`), reading `AUTH_JWT_PUBLIC_KEY` / `AUTH_JWT_PUBLIC_KEY_PATH`.
- **`services/capability_registry_service.py`:**
  - `cap-cmo-marketing-intelligence` (`ds-cmo-marketing-001`) is seeded on startup (`lines 593-631`) with `required_purpose="marketing_intelligence"` and `required_roles=["ecosystem-reader", "viewer", "operator", "admin", "APPROVED_CONSUMER", "cmo-agent"]`.
  - D4 Entitlement Gate (`lines 101-139`) requires `AUTH_ENTITLED_APPS_<ACTOR_CLEAN>` (e.g., `AUTH_ENTITLED_APPS_CMO_AGENT`) for `POST /access/request` and retrieval.

### 1.2 Exact Deployment Platform & Available Configuration
- **CI/CD VM Pipeline (`.github/workflows/cicd.yml` + `docker-compose.yml` + `Dockerfile`):**
  - Single workflow triggered on `main` pushes: builds `Dockerfile` (Python 3.11-slim, `uvicorn main:app --host 0.0.0.0 --port 8000`), pushes image to DockerHub, generates `.env` from GitHub Actions secrets (`MASTERDB_ENV_FILE`, `POSTGRES_PASSWORD`), and deploys via SSH/SCP to `${{ secrets.VM_IP }}` exposing `START_PORT: "30308"` (`30308:8000`) with `postgres:16-alpine`.
  - No `dev` or `staging` workflow/branch target exists in `.github/workflows/cicd.yml`.
- **Render PaaS (`evidence_packet/deployment_proof/masterdb_deployment_status.md`):**
  - Production service `bhiv-masterdb-ingestion-certification.onrender.com` managed via Render Dashboard Environment Variables.
- **Local Development:**
  - `uvicorn main:app --reload` (`http://127.0.0.1:8000`) or isolated local Docker Compose.

---

## 2. Exact Missing Dev Configuration & Expected Formats

Based on `.env` (inspected by variable name only) and `services/startup_config.py`, the following Dev variables are currently missing or unconfigured:

| Variable Name | Required for Dev | Expected Format & Validation Rules | Purpose |
|---|---|---|---|
| `ENVIRONMENT` | **Yes** | `development` or `staging` (must **not** be `production` or `prod` if using local Dev `/auth/token` or Dev SQLite storage) | Activates non-production Dev mode (`auth/service.py:106-112`, `main.py:504-510`) |
| `JWT_ALGORITHM` | **Recommended** | `RS256` (default; keep `RS256` in Dev to match production crypto behavior) | Enforces RS256 token verification (`auth/service.py:26`) |
| `AUTH_JWT_PUBLIC_KEY` | **Yes (if RS256)** | PEM public key (`-----BEGIN PUBLIC KEY-----\n...\n-----END PUBLIC KEY-----`, `\n`-escaped if single-line env var) or base64 DER SPKI; RSA **>= 2048 bits** (`security/public_key.py:14-38`) | Verifies RS256 Bearer tokens issued by TANTRA Sarathi Dev/Staging or Dev RSA keypair |
| `AUTH_JWT_PUBLIC_KEY_PATH` | Optional alternative | Filesystem path to PEM file (e.g., `/run/secrets/dev_rs256_public.pem`) | Alternative to inline `AUTH_JWT_PUBLIC_KEY` (`auth/service.py:97-103`) |
| `AUTH_ISSUER` | Optional | Comma-separated issuers (e.g., `tantra-sarathi-dev`) | Extends built-in RS256 allowlist (`tantra-sarathi`, `masterdb`, `masterdb-production`, plus `masterdb-local` in non-prod) (`auth/service.py:500-507`) |
| `AUTH_JWT_AUDIENCE` | Optional | Comma-separated audiences (e.g., `masterdb-dev`) | Extends built-in audience allowlist (`masterdb`, `tantra-bridge`, `masterdb-production`) (`auth/service.py:517-519`) |
| `AUTH_JWT_SECRET` | **Yes** | Random hex/string **>= 32 chars** (generate with `python -c "import secrets; print(secrets.token_hex(32))"`) | Required by `startup_config.py:129` and non-prod HS256 `/auth/token` (`auth/service.py:298`) |
| `AUTH_ALLOWED_ACTORS` | **Yes (if using `/auth/token`)** | Comma-separated lowercase/case-insensitive actor list (e.g., `cmo-agent,dev-reader`) | Fail-closed allowlist for `POST /auth/token` (`auth/service.py:306-311`) |
| `AUTH_PASSWORD` | **Yes (if using `/auth/token`)** | High-entropy password string (distinct from `ADMIN_PASSWORD` and any prod secret) | Password for non-admin actors calling `POST /auth/token` (`auth/service.py:313,338`) |
| `ADMIN_PASSWORD` | Optional (if admin needed) | High-entropy admin password (must differ from `AUTH_PASSWORD`) | Required if minting admin tokens via `POST /auth/token` (`auth/service.py:314,334`) |
| `AUTH_ROLES_CMO_AGENT` | **Yes (for scoped reads)** | Comma-separated roles (e.g., `ecosystem-reader,cmo-agent`) | Grants `masterdb:capabilities:read` via `ROLE_PERMISSIONS["ecosystem-reader"]` without granting admin roles (`auth/service.py:269-275`, `auth/models.py:24`) |
| `AUTH_ENTITLED_APPS_CMO_AGENT` | **Yes (for CMO access grants)** | Comma-separated application IDs (e.g., `CMO_AGENT,cmo-agent`) | Satisfies D4 Entitlement Gate (`services/capability_registry_service.py:131-137`) |
| `MASTERDB_STORAGE_DIR` or `MASTERDB_DATABASE_URL` | **Yes (for durable Dev)** | Directory path (e.g., `/app/dev_data`) or SQLAlchemy URL (`sqlite:////app/dev_data/masterdb_dev.db` or Dev Postgres URL) | Prevents loss of registered packages/grants/revocations across Dev restarts (`main.py:490-502`) |
| `MDU_BASE_URL` & `MDU_API_KEY` | **Keep UNSET in Dev** | Empty / omitted | Prevents any outbound calls or writes to live MDU (`https://parakosha.blackholeinfiverse.com`); adapter degrades to local placeholder contracts (`services/mdu_client.py:43-63`) |
| `PRAVAH_BHIV_BUCKET` & `PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE` | **Keep UNSET in Dev** | Empty / omitted | Prevents outbound calls to live ecosystem services |

*(Note: Client/test runner variables such as `MASTERDB_BASE_URL`, `MASTERDB_BEARER_TOKEN`, `MASTERDB_ACTOR`, and `MASTERDB_PASSWORD` are **not** read by the MASTERDB server; they belong only in the CMO client/test runner configuration.)*

---

## 3. RS256 Verification & TANTRA Sarathi Token Issuance Mechanics

### 3.1 How RS256 Public-Key Verification Works
1. **Key Loading (`security/public_key.py:14-38`, `auth/service.py:91-103,448-458`):**
   - `AuthService` reads `AUTH_JWT_PUBLIC_KEY` (replacing literal `\n` with newlines) or falls back to `AUTH_JWT_PUBLIC_KEY_PATH`.
   - `load_rsa_public_key()` accepts PEM (`-----BEGIN PUBLIC KEY-----`) or base64-encoded DER `SubjectPublicKeyInfo`, and rejects non-RSA keys or RSA keys `< 2048` bits.
   - `RS256JWTVerifier` (`security/middleware.py:57-118`) uses the same `AUTH_JWT_PUBLIC_KEY` / `_PATH` for `/production/*` routes.
2. **Claim & Signature Enforcement (`auth/service.py:447-553`):**
   - Signature verified with `algorithms=["RS256"]` and `verify_nbf=True`.
   - Revocation checked via `is_token_revoked(jti=jti, token=token)`.
   - `iat` future clock skew rejected if `iat > time.time() + 300`.
   - `sub` required (non-empty string).
   - `iss` must be in `{"tantra-sarathi", "masterdb", "masterdb-production"}` (+ `AUTH_ISSUER`; `masterdb-local` and `masterdb-test-fixture` only in non-prod).
   - `aud` must overlap `{"masterdb", "tantra-bridge", "masterdb-production"}` (+ `AUTH_JWT_AUDIENCE`).
   - Either `roles` (non-empty list of strings) or `scopes`/`scope` must be present.

### 3.2 How TANTRA Sarathi Issues Trusted Tokens
Verified from `auth/service.py:500-553`, `tests/test_cross_service_contract.py:48-80`, and `evidence_packet/runtime_logs/masterdb_handshake.md:70-77`:
- TANTRA Sarathi (`https://sarathi-9n5g.onrender.com` / TANTRA Identity Team) acts as an external asymmetric JWT issuer signing tokens with its **RSA >= 2048-bit private key** (`alg: "RS256"`).
- MASTERDB does **not** perform live JWKS HTTP fetches (`JWKS_URL` is not implemented in `auth/service.py`). Instead, Sarathi's **public key PEM** must be configured in MASTERDB's `AUTH_JWT_PUBLIC_KEY` (or `AUTH_JWT_PUBLIC_KEY_PATH`).
- **Required Claims in a Sarathi-Issued CMO Read Token:**
  ```json
  {
    "iss": "tantra-sarathi",
    "aud": "masterdb",
    "sub": "cmo-agent",
    "roles": ["cmo-agent", "ecosystem-reader"],
    "scopes": ["masterdb:capabilities:read"],
    "jti": "<uuid>",
    "iat": 1797000000,
    "nbf": 1796999998,
    "exp": 1797003600
  }
  ```
- **Why these exact claims matter:**
  - `iss: "tantra-sarathi"` sets `identity.is_tantra_verified = True` (`auth/service.py:544`).
  - `aud: "masterdb"` satisfies audience validation (`auth/service.py:517`).
  - `sub: "cmo-agent"` maps to `AUTH_ENTITLED_APPS_CMO_AGENT` for D4 entitlement checks.
  - `roles: ["cmo-agent", "ecosystem-reader"]` + `scopes: ["masterdb:capabilities:read"]` satisfy both `require_capabilities_read` (`main.py:2577`) and `cap-cmo-marketing-intelligence` `required_roles` (`services/capability_registry_service.py:623`), without granting `admin`, `bhiv-admin`, or `operator` write privileges.
- **Alternative Non-Prod RS256 Issuance (when Sarathi Dev key is unavailable):**
  - The MASTERDB Platform Owner can generate an isolated **Dev-only** RSA 2048-bit keypair (never used in prod, never committed to Git), put the Dev public key in Dev `AUTH_JWT_PUBLIC_KEY`, and mint a short-lived Dev RS256 token via `scripts/issue_vana_token.py --algorithm RS256 --actor cmo-agent --roles "cmo-agent,ecosystem-reader" --scope "masterdb:capabilities:read" --issuer masterdb --audience masterdb --private-key-path <DEV_ONLY_PRIVATE_KEY_PATH>`.

---

## 4. Exact Files Requiring Changes (When Approved)

| File | Change Type | Purpose | Touches Prod? |
|---|---|---|---|
| `auth/service.py` | Bugfix patch (pre-existing dirty working tree) | Remove 4 duplicate/syntax-breaking lines left in working tree without altering auth logic | No |
| `main.py` | Bugfix patch (pre-existing dirty working tree) | Remove 4 duplicate `identity` parameters & 4 duplicate docstrings on `/capabilities*` routes without altering auth logic | No |
| `.env.dev.example` *(new)* | Dev template | Safe, secret-free template documenting Dev-only environment variables (`ENVIRONMENT=development`, `MDU_BASE_URL` unset, etc.) | No |
| `docker-compose.dev.yml` *(new)* | Dev compose | Isolated Dev container/port (`127.0.0.1:8001:8000`), isolated volumes (`masterdb_dev_*`), reads `.env.dev` (gitignored) | No |
| `.gitignore` | Ignore rule check | Verify `.env.dev`, `*.pem`, `*.key`, and `dev_data/` are gitignored before creating local Dev files | No |

**Files explicitly kept UNTOUCHED (Production Protection):**
- `.github/workflows/cicd.yml`
- `docker-compose.yml`
- `.env` (existing local file — keep separate from `.env.dev`)
- `security/middleware.py`, `security/public_key.py`, `auth/dependencies.py`, `auth/models.py` (no weakening of RS256 or RBAC)
- Render Dashboard for `bhiv-masterdb-ingestion-certification` and `https://kosha.blackholeinfiverse.com`

---

## 5. Separate Proposed Patch: Resolve Duplicate-Line Syntax Errors (Auth Behavior Unchanged)

Currently, `python -m py_compile auth/service.py main.py` fails with:
- `auth/service.py:373`: `IndentationError: expected an indented block after function definition on line 372`
- `main.py:2577`: `SyntaxError: duplicate argument 'identity' in function definition`

Below is the **exact proposed patch** to restore valid Python syntax while preserving 100% of the intended VANA/CMO scope enforcement (`require_capabilities_read`), token revocation, and `issue_token()` behavior.

### 5.1 Proposed Patch for `auth/service.py`

```diff
--- a/auth/service.py
+++ b/auth/service.py
@@ -369,10 +369,8 @@ class AuthService:
         )
         return token, expires_at, trusted_roles
 
-    def issue_token(self, actor: str, roles: List[str]) -> tuple:
     def issue_token(
         self,
         actor: str,
         roles: Optional[List[str]] = None,
         scopes: Optional[List[str]] = None,
         expiry_minutes: Optional[int] = None,
         jti: Optional[str] = None,
     ) -> tuple:
         """Returns (token, expires_at_iso)."""
         if not actor or not str(actor).strip():
             raise AuthTokenError("Token actor/subject cannot be empty.")
 
-        expires_at = datetime.now(timezone.utc) + timedelta(minutes=self._expiry_minutes)
         exp_minutes = expiry_minutes if expiry_minutes is not None else self._expiry_minutes
         expires_at = datetime.now(timezone.utc) + timedelta(minutes=exp_minutes)
         token_jti = jti or uuid.uuid4().hex
@@ -532,14 +530,10 @@ class AuthService:
 
             # roles validation (either valid roles or valid scopes must be present)
             roles = payload.get("roles")
-            if roles is None or not isinstance(roles, list):
             if (roles is None or not isinstance(roles, list)) and not parsed_scopes:
                 raise AuthTokenError("Token is missing required roles claim.")
-            valid_roles = [r for r in roles if isinstance(r, str) and r.strip()]
-            if not valid_roles:
             valid_roles = [r for r in (roles or []) if isinstance(r, str) and r.strip()]
             if not valid_roles and not parsed_scopes:
                 raise AuthTokenError("Token contains no valid roles.")
```

### 5.2 Proposed Patch for `main.py`

```diff
--- a/main.py
+++ b/main.py
@@ -226,7 +226,6 @@ from services import startup_config
 from auth.constants import ADMIN_ROLE
 
 from auth.models import AuthIdentity, TokenRequest, TokenResponse, ADMIN_ROLES, OPERATOR_ROLES
-from auth.dependencies import get_identity, require_admin_operator
 from auth.dependencies import get_identity, require_admin_operator, require_capabilities_read, require_scope
     
 from auth.service import AuthService, AuthTokenError, log_security_decision
@@ -2573,10 +2572,8 @@ def list_capabilities(
     domain: Optional[str] = Query(None),
     status: Optional[str] = Query(None),
     search: Optional[str] = Query(None),
-    identity: AuthIdentity = Depends(get_identity),
     identity: AuthIdentity = Depends(require_capabilities_read),
 ) -> List[Capability]:
-    """Step 2: Discover governed MASTERDB capabilities through TANTRA integration path."""
     """Step 2: Discover governed MASTERDB capabilities through TANTRA integration path.
     Requires 'masterdb:capabilities:read' scope or administrative privilege."""
     return tantra_interface_service.discover_capabilities(domain=domain, status=status, search=search)
@@ -2586,10 +2583,8 @@ def list_capabilities(
 @app.get("/tantra/capabilities/{capability_id}", response_model=Capability)
 def get_capability(
     capability_id: str,
-    identity: AuthIdentity = Depends(get_identity),
     identity: AuthIdentity = Depends(require_capabilities_read),
 ) -> Capability:
-    """Retrieve capability metadata by capability_id."""
     """Retrieve capability metadata by capability_id.
     Requires 'masterdb:capabilities:read' scope or administrative privilege."""
     try:
@@ -2602,10 +2597,8 @@ def get_capability(
 @app.get("/tantra/capabilities/{capability_id}/contract", response_model=CapabilityContract)
 def get_capability_contract(
     capability_id: str,
-    identity: AuthIdentity = Depends(get_identity),
     identity: AuthIdentity = Depends(require_capabilities_read),
 ) -> CapabilityContract:
-    """Step 3: Machine-readable Capability Contract resolution."""
     """Step 3: Machine-readable Capability Contract resolution.
     Requires 'masterdb:capabilities:read' scope or administrative privilege."""
     try:
@@ -2617,10 +2610,8 @@ def get_capability_contract(
 @app.get("/capabilities/{capability_id}/versions", response_model=List[Capability])
 def get_capability_versions(
     capability_id: str,
-    identity: AuthIdentity = Depends(get_identity),
     identity: AuthIdentity = Depends(require_capabilities_read),
 ) -> List[Capability]:
-    """Return immutable registered versions of a capability."""
     """Return immutable registered versions of a capability.
     Requires 'masterdb:capabilities:read' scope or administrative privilege."""
     try:
```

*(Note: `auth/models.py` lines 4 and 9–11 are also shadowed by lines 5 and 12–14; they compile cleanly today and can optionally be deduped in a separate cleanup if desired without affecting runtime behavior.)*

---

## 6. Dev-Only Deployment Configuration (Proposed)

### 6.1 Proposed `.env.dev.example` (Secret-Free Template)

```dotenv
# ==============================================================================
# MASTERDB Non-Production (Dev) Environment Template
# Copy to .env.dev (NEVER commit .env.dev or real keys to Git).
# ==============================================================================

# --- Environment Mode (Non-Production) ----------------------------------------
ENVIRONMENT=development
JWT_ALGORITHM=RS256

# --- Isolated Persistence (Dev-only SQLite / local volume) --------------------
MASTERDB_STORAGE_DIR=/app/dev_data
MASTERDB_DATABASE_URL=sqlite:////app/dev_data/masterdb_dev.db
AUTH_REVOCATION_STORE_PATH=/app/dev_data/revoked_tokens.json

# --- RS256 Verification (Authoritative TANTRA Sarathi Dev Public Key or Dev RSA Key)
# Replace with PEM public key (>= 2048-bit RSA). Never use tests/identity_fixtures.py keys in shared Dev.
AUTH_JWT_PUBLIC_KEY="-----BEGIN PUBLIC KEY-----\nREPLACE_WITH_DEV_RS256_PUBLIC_KEY\n-----END PUBLIC KEY-----"
AUTH_ISSUER=tantra-sarathi,masterdb
AUTH_JWT_AUDIENCE=masterdb,tantra-bridge

# --- Local Non-Prod Auth & Secret Hygiene -------------------------------------
# Generate with: python -c "import secrets; print(secrets.token_hex(32))"
AUTH_JWT_SECRET=CHANGE_ME_DEV_ONLY_64_HEX_CHARS
AUTH_ALLOWED_ACTORS=cmo-agent,dev-reader
AUTH_PASSWORD=CHANGE_ME_DEV_ONLY_STANDARD_PASSWORD
ADMIN_PASSWORD=CHANGE_ME_DEV_ONLY_ADMIN_PASSWORD

# --- Least-Privilege CMO Actor Role & D4 Application Entitlement --------------
AUTH_ROLES_CMO_AGENT=ecosystem-reader,cmo-agent
AUTH_ENTITLED_APPS_CMO_AGENT=CMO_AGENT,cmo-agent

# --- External Ecosystem Isolation (MUST remain unset in Dev) ------------------
# Leave MDU_BASE_URL, MDU_API_KEY, PRAVAH_BHIV_BUCKET, PRAVAH_BHIV_INSIGHT_FLOW_BRIDGE unset
# so Dev never calls or writes to live MDU (parakosha.blackholeinfiverse.com) or prod services.
MDU_BASE_URL=
MDU_API_KEY=

# --- Rate Limiting ------------------------------------------------------------
RATE_LIMIT_MAX_REQUESTS=120
RATE_LIMIT_WINDOW_SECONDS=60
```

### 6.2 Proposed `docker-compose.dev.yml` (Isolated Dev Service)

```yaml
services:
  masterdb-dev-api:
    build:
      context: .
      dockerfile: Dockerfile
    container_name: masterdb-dev-api
    ports:
      - "127.0.0.1:8001:8000"
    env_file:
      - .env.dev
    volumes:
      - masterdb_dev_data:/app/dev_data
    healthcheck:
      test: ["CMD", "curl", "-f", "http://127.0.0.1:8000/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 20s
    restart: unless-stopped
    networks:
      - masterdb-dev-network

volumes:
  masterdb_dev_data:
    name: masterdb_dev_data

networks:
  masterdb-dev-network:
    name: masterdb-dev-network
    driver: bridge
```

*(If deploying to a remote Dev VM or separate Render Web Service instead of localhost Docker, bind behind TLS/HTTPS reverse proxy—never plaintext HTTP for Bearer tokens as warned in `VAJRA_MASTERDB_IMPLEMENTATION_EVIDENCE.md:178,193`—and name the Render service `bhiv-masterdb-ingestion-certification-dev` with its own isolated Render Disk/Postgres.)*

---

## 7. Step-by-Step Dev Provisioning Procedure (Post-Approval)

1. **Pre-Flight Hygiene & Syntax Fix:**
   - Review and apply the Section 5 duplicate-line patch to `auth/service.py` and `main.py` (without changing auth semantics).
   - Verify `.gitignore` excludes `.env.dev`, `*.pem`, `*.key`, and `dev_data/`.
2. **Verify Local Compilation & Auth Tests:**
   - Run `python -m py_compile auth/service.py auth/models.py auth/dependencies.py main.py`.
   - Run the auth/CMO test suites locally (fast, isolated, no network calls).
3. **Provision Dev Secrets (Zero Hardcoding):**
   - Generate `AUTH_JWT_SECRET`, `AUTH_PASSWORD`, and `ADMIN_PASSWORD` locally with `secrets.token_hex(32)` (never reuse production credentials).
   - Obtain the **Dev/Staging TANTRA Sarathi RS256 public key** from the TANTRA Identity Team (or generate an isolated Dev-only 2048-bit RSA keypair if testing local RS256 before Sarathi Dev is ready).
   - Populate `.env.dev` (or the dedicated Dev Render/VM secret store) with Section 6.1 variables, keeping `MDU_BASE_URL` and `MDU_API_KEY` empty.
4. **Provision Least-Privilege CMO Dev Bearer Token:**
   - **Preferred (RS256 parity with prod):** Request a `24h` RS256 token from TANTRA Sarathi Dev for `sub="cmo-agent"`, `roles=["cmo-agent", "ecosystem-reader"]`, `scopes=["masterdb:capabilities:read"]`, `aud="masterdb"`.
   - **Temporary Dev RS256 fallback (only with Dev-only RSA keypair):**
     ```powershell
     python scripts/issue_vana_token.py `
       --actor "cmo-agent" `
       --roles "cmo-agent,ecosystem-reader" `
       --scope "masterdb:capabilities:read" `
       --issuer "masterdb" `
       --audience "masterdb" `
       --expiry-minutes 60 `
       --algorithm "RS256" `
       --private-key-path "<PATH_TO_DEV_PRIVATE_KEY_PEM>" `
       --out "<PATH_TO_LOCAL_GITIGNORED_TOKEN_FILE>"
     ```
5. **Start Isolated Dev Instance (After Explicit Owner Approval):**
   - Launch `docker compose -f docker-compose.dev.yml up -d --build` (or `uvicorn main:app --port 8001` with `.env.dev` loaded).
   - Confirm `/health` and `/ready` return `200 OK` and `/mdu/status` shows `"configured": false`.

---

## 8. Security Risks & Mitigations

| Risk | Severity | Mitigation |
|---|---|---|
| **Plaintext Bearer token transmission** (like VM `http://163.128.209.18:30308`) | High | Bind local Dev to `127.0.0.1:8001` only; require TLS/HTTPS reverse proxy for any remote Dev URL. |
| **Accidental writes/calls to live MDU (`parakosha.blackholeinfiverse.com`)** | High | Explicitly clear `MDU_BASE_URL` and `MDU_API_KEY` in `.env.dev`; restrict CMO testing to GET-only endpoints. |
| **Over-privileged Dev token (`bhiv-admin`/`admin`/`operator`)** | High | Assign only `roles=["cmo-agent", "ecosystem-reader"]` and `scopes=["masterdb:capabilities:read"]`; never issue `admin`/`bhiv-admin` to CMO. |
| **Reuse of `tests/identity_fixtures.py` keys in Dev** | Medium | Never load `TEST_RSA_PUBLIC_KEY_PEM` into `.env.dev`; keep `masterdb-test-fixture` restricted to pytest. |
| **Accidental HS256 downgrade in Dev hiding RS256 issues** | Medium | Keep `JWT_ALGORITHM=RS256` and test with RS256 tokens in Dev; keep `AUTH_PASSWORD` distinct from prod. |
| **Secret leakage in shell history, logs, or Git** | High | Keep `.env.dev`, `*.pem`, `*.key` gitignored; pass tokens via environment variables/files, never commit tokens. |
| **Unauthenticated GET endpoints exposing metadata** | Low-Medium | Note that several `/datasets/*/schema`, `/datasets/*/provenance`, `/status/*`, `/report/*`, `/bcaes/*` routes currently lack `Depends(get_identity)` in `main.py`; keep Dev bound to localhost/private network. |

---

## 9. Verification Checklist & Commands for the Five Approved GET-Only Operations

All checks below use **GET-only** HTTP requests (`POST`/`PUT`/`PATCH`/`DELETE` excluded).

### 9.1 Pre-Execution Code & Test Verification (Safe Offline)

```powershell
# 1. Verify Python syntax after applying Section 5 patch
python -m py_compile auth/service.py auth/models.py auth/dependencies.py main.py

# 2. Verify auth, VANA read-only scope, and CMO validation suites
pytest -q tests/test_vana_readonly_auth.py tests/test_authentication_security.py tests/test_cmo_data_validation.py

# 3. Verify git status contains no secrets or unintended prod changes
git status --short
```

### 9.2 Five Approved GET-Only CMO Verification Checklist

Set `$DEV_URL = "http://127.0.0.1:8001"` (or approved HTTPS Dev URL) and `$CMO_TOKEN` from a protected file/env var (never echo it).

| # | Operation | Approved `GET` Endpoint(s) | Auth Check | Expected Result & Notes |
|---|---|---|---|---|
| **0** | **Pre-Flight / Negative Auth** | `GET /health`<br>`GET /ready`<br>`GET /mdu/status`<br>`GET /capabilities` *(no token)* | Public<br>Public<br>Public<br>Unauthenticated | `/health` -> `200`<br>`/ready` -> `200`<br>`/mdu/status` -> `200` (`"configured": false`)<br>`/capabilities` (no header) -> `401 DENY:MISSING_IDENTITY` |
| **1** | **Discovery** | `GET /capabilities?domain=marketing`<br>`GET /capabilities/cap-cmo-marketing-intelligence`<br>`GET /discovery/packages` | Bearer (`masterdb:capabilities:read`) | `200 OK` returning `cap-cmo-marketing-intelligence` (`ds-cmo-marketing-001`). `/discovery/packages` returns `200` (`count: 0` unless packages seeded). |
| **2** | **Schema** | `GET /capabilities/cap-cmo-marketing-intelligence/contract`<br>`GET /datasets/ds-cmo-marketing-001/schema` | Bearer (`masterdb:capabilities:read`)<br>No auth decorator in `main.py` | `/contract` -> `200 OK` with `inputs`, `outputs`, `mdu_contract_ref`.<br>`/schema` -> `200 OK` (`source: "placeholder"` or `"registry-declared"` when MDU unset). |
| **3** | **Provenance** | `GET /datasets/ds-cmo-marketing-001/provenance`<br>`GET /packages/{package_id}/lineage`<br>`GET /provenance/{package_id}` | No auth decorator in `main.py` | **Note:** `ds-cmo-marketing-001` is seeded only in `CapabilityRegistryService`, not `PackageRegistryService`. Expect `404` (`No dataset registered...`) on a fresh Dev instance unless a package is pre-seeded; `200` if seeded. |
| **4** | **Relationships** | `GET /bcaes/relationships/{object_id}`<br>`GET /bcaes/dependencies/{object_id}`<br>`GET /shared/{service_name}/{record_id}/resolve` | No auth decorator in `main.py` | **Note:** CMO objects are not auto-seeded in `bcaes_registry` on startup. Expect `404` on an empty Dev store unless seeded; `200` for an existing registered `object_id`. |
| **5** | **Validation** | `GET /status/ds-cmo-marketing-001`<br>`GET /report/ds-cmo-marketing-001`<br>`GET /tantra/certification/ds-cmo-marketing-001`<br>`GET /bcaes/validate/architecture` | No auth decorator in `main.py` | `/bcaes/validate/architecture` -> `200 OK`.<br>`/status/*`, `/report/*`, `/tantra/certification/*` -> `404` on empty Dev store unless a validation report exists; `200` if seeded. |

```powershell
# Example GET-only verification commands (PowerShell, no secrets printed)
$DEV_URL = "http://127.0.0.1:8001"
$headers = @{ Authorization = "Bearer $env:MASTERDB_DEV_BEARER_TOKEN" }

# Pre-flight + fail-closed check
Invoke-RestMethod -Method Get -Uri "$DEV_URL/health"
Invoke-RestMethod -Method Get -Uri "$DEV_URL/ready"
Invoke-RestMethod -Method Get -Uri "$DEV_URL/mdu/status"
try { Invoke-WebRequest -Method Get -Uri "$DEV_URL/capabilities" } catch { $_.Exception.Response.StatusCode } # Expect 401

# 1. Discovery
Invoke-RestMethod -Method Get -Uri "$DEV_URL/capabilities?domain=marketing" -Headers $headers
Invoke-RestMethod -Method Get -Uri "$DEV_URL/capabilities/cap-cmo-marketing-intelligence" -Headers $headers
Invoke-RestMethod -Method Get -Uri "$DEV_URL/discovery/packages" -Headers $headers

# 2. Schema
Invoke-RestMethod -Method Get -Uri "$DEV_URL/capabilities/cap-cmo-marketing-intelligence/contract" -Headers $headers
Invoke-RestMethod -Method Get -Uri "$DEV_URL/datasets/ds-cmo-marketing-001/schema" -Headers $headers

# 3. Provenance (expects 404 unless package pre-seeded in Dev store)
Invoke-WebRequest -Method Get -Uri "$DEV_URL/datasets/ds-cmo-marketing-001/provenance" -Headers $headers -SkipHttpErrorCheck | Select-Object StatusCode

# 4. Relationships (expects 200 for seeded object_id, 404 if unseeded)
Invoke-RestMethod -Method Get -Uri "$DEV_URL/bcaes/registries" -Headers $headers
Invoke-WebRequest -Method Get -Uri "$DEV_URL/bcaes/validate/architecture" -Headers $headers -SkipHttpErrorCheck | Select-Object StatusCode

# 5. Validation (read-only GETs; expects 404 for unseeded dataset report)
Invoke-WebRequest -Method Get -Uri "$DEV_URL/status/ds-cmo-marketing-001" -Headers $headers -SkipHttpErrorCheck | Select-Object StatusCode
Invoke-WebRequest -Method Get -Uri "$DEV_URL/report/ds-cmo-marketing-001" -Headers $headers -SkipHttpErrorCheck | Select-Object StatusCode
```

---

## 10. Rollback Procedure

Because production configurations are untouched, rollback is isolated strictly to the local/Dev workspace:

1. **Stop & Remove Dev Container/Volumes:**
   ```powershell
   docker compose -f docker-compose.dev.yml down -v
   ```
2. **Revoke Any Issued Dev Token (if Dev instance stays up):**
   - Call `POST /admin/tokens/revoke` with the token's `jti` (using a `bhiv-admin` token) or delete the Dev `.env.dev` secret and rotate `AUTH_JWT_SECRET` / Dev RSA keypair.
3. **Revert Code Patch (if needed):**
   ```powershell
   git checkout -- auth/service.py main.py
   ```
4. **Remove Local Dev Artifacts:**
   - Remove `.env.dev`, `docker-compose.dev.yml`, `.env.dev.example`, and any temporary Dev private key or token files from disk.
5. **Confirm Production Untouched:**
   - Verify `git diff .github/workflows/cicd.yml docker-compose.yml` is empty and no pushes/deploys were triggered.
