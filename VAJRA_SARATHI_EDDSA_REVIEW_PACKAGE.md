# VAJRA–Sarathi v1.5 EdDSA Review Package & Operational Guide

**Repository:** `BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`  
**Branch:** `feat/vajra-sarathi-eddsa-auth` (branched from `origin/main` @ `2065d70`)  
**Status:** Implementation Complete — Ready for Code Review & Staging Verification (Live Sarathi integration gated on Hemanth's v1.5 deployment & official pinned keys)

---

## 1. Governance Security Remediation Report (Expedited Hotfix Ready)

### Vulnerabilities Resolved
1. **Untrusted Header Trust Removed (`governance/security/middleware.py`):** Eliminated trust in `X-Role`, `X-User-Role`, raw `Authorization` header substring matching, and unauthenticated default role assignment.
2. **Cryptographically Verified Identity Required (`governance/security/middleware.py`):** `require_role(allowed_roles)` now depends on `auth.dependencies.get_identity` (`AuthIdentity`), verifying JWT signatures (EdDSA / RS256, or HS256 in non-prod) and checking explicit role membership.
3. **`MASTERDB_ADMIN` Bypass Fixed:** `UserRole.MASTERDB_ADMIN` is only satisfied when a cryptographically verified `AuthIdentity` carries `masterdb_admin`, `admin`, or `bhiv-admin`.
4. **All 16+ Governance Routes Secured (`api/governance.py`, `api/governance_review.py`):** Added/verified `Depends(require_role([...]))` on all state-changing, evaluation, convergence, semantic validation, replay/token verification, concurrency transition, Parikshak sync, and FIN/VANA integration endpoints.
5. **Regression Coverage (`tests/governance/`):** Updated governance conftest and integration/unit tests to verify unauthenticated `401`, insufficient-role `403`, and spoofed `X-Role` / `X-User-Role` rejection.

---

## 2. Sarathi v1.5 EdDSA (Ed25519) Authentication & Replay Protection

### Implemented Controls (`auth/service.py`, `security/public_key.py`, `security/middleware.py`, `auth/dependencies.py`)
- **Ed25519 Signature Verification:** Uses `Ed25519PublicKey` from pinned RFC 7638 `kid -> x` mappings (`parse_pinned_ed25519_keys`). No runtime JWKS fetching.
- **Strict Issuer-Specific Algorithm Selection:** `https://sarathi.bhiv.internal/authority` (configurable via `AUTH_SARATHI_ISSUER`) strictly requires `EdDSA` and rejects `RS256`, `HS256`, `HS384`, and `alg=none`. Existing `RS256` integrations (`tantra-sarathi`, `masterdb`, `masterdb-production`) remain operational during migration.
- **Mandatory Sarathi v1.5 Claims:** Validates `iss`, `aud="masterdb"`, `sub` (decision ID), `jti`, `iat`, `nbf == iat`, `exp` (max 60s lifetime: `0 < exp - iat <= 60`), `5s` clock leeway, `sarathi:verdict == "ALLOW"`, `sarathi:evaluator_id`, `sarathi:policy_reference`, `sarathi:trace_id`, and `sarathi:execution_id`.
- **Single-Consumption Across Middleware & Route Dependencies:** `SecurityMiddleware` (`security/middleware.py`) caches the decoded `AuthIdentity` on `request.state._decoded_identity`, and `auth.dependencies.get_identity` reuses it so a token is never consumed twice within a single HTTP request.

### Database-Backed Persistent Replay Protection (`auth/sarathi_replay.py`)
- **Tables:**
  - `sarathi_consumed_tokens` (`jti` PK, `evaluator_id`, `expires_at`, `consumed_at`) — atomic insert-if-absent before any protected side effect.
  - `sarathi_write_decisions` (`decision_sub_lower` PK, `jti`, `evaluator_id`, `consumed_at`) — permanently rejects repeated lowercase decision `sub` for write policies even with a new `jti`.
- **Fail-Closed:** If replay storage is unavailable (`SarathiReplayStorageError`), authentication fails closed (`401`).
- **Database Migration & Cleanup:**
  - `ensure_sarathi_replay_schema(engine)` runs idempotently on `SarathiReplayStore` initialization (`CREATE TABLE IF NOT EXISTS` semantics via SQLAlchemy `MetaData.create_all`) against `MASTERDB_DATABASE_URL` (PostgreSQL in Prod/Staging, SQLite in dev/test).
  - Expired `jti` entries (`expires_at < now`, where `expires_at = exp + 5s leeway`) can be purged via `SarathiReplayStore.purge_expired_jtis()` without deleting `sarathi_write_decisions`.

---

## 3. Caller Authorization Registry & Policy Reference Matrix (`auth/sarathi_registry.py`)

Authorization is keyed by `sarathi:evaluator_id` (never by token `roles` or untrusted headers):
- Supports `enabled`, `roles`, `scopes`, `entitlements`, `allowed_policies`, and `allowed_operations`.
- Unknown or disabled callers, missing `sarathi:policy_reference`, or unauthorized policies/operations fail closed.
- **Unconfirmed Policy Fail-Closed Gating:** `SarathiCallerRegistry` enforces `allow_unconfirmed_policies=False` by default, rejecting any policy in `POLICY_OPERATION_MAP` with `"confirmed": False` until Hemanth confirms it. Only `masterdb.read@v1` is currently confirmed (`"confirmed": True`).

### Policy Reference Matrix
| Policy Reference | Mapped Operation | Write (`decision_sub_lower` replay) | Confirmation Status |
| --- | --- | --- | --- |
| `masterdb.read@v1` | `masterdb:read` | No | **Confirmed** |
| `masterdb.vajra.read@v1` | `vajra:read` | No | Awaiting Hemanth confirmation |
| `masterdb.vajra.write@v1` | `vajra:write` | Yes | Awaiting Hemanth confirmation |
| `masterdb.vajra.audit.read@v1` | `vajra:audit:read` | No | Awaiting Hemanth confirmation |
| `masterdb.vajra.audit.write@v1` | `vajra:audit:write` | Yes | Awaiting Hemanth confirmation |
| `masterdb.vajra.permissions.read@v1` | `vajra:permissions:read` | No | Awaiting Hemanth confirmation |
| `masterdb.vajra.permissions.write@v1` | `vajra:permissions:write` | Yes | Awaiting Hemanth confirmation |
| `masterdb.tantra.read@v1` | `tantra:read` | No | Awaiting Hemanth confirmation |
| `masterdb.capabilities.read@v1` | `capabilities:read` | No | Awaiting Hemanth confirmation |

---

## 4. VAJRA User Identity Separation (`api/vajra.py`)

- Service identities (`AuthIdentity.is_service_identity == True`) are **never** matched against `vajra.users.username` via `decision_sub`.
- User-owned VAJRA endpoints (`/vajra/users/{user_id}`, `/vajra/wallets`, `/vajra/users/{user_id}/wallets`, `/vajra/transactions`, `/vajra/transactions/{tx_id}`) require either an admin/operator role OR an independently verified `X-Pravesh-Token` (`_resolve_verified_pravesh_username` via `HttpPraveshSSOAdapter.verify_sso_assertion` + `sync_sso_user`); otherwise they fail closed with `403 DENY:USER_IDENTITY_REQUIRED`.

---

## 5. Configuration, Caller Registration, Deployment & Rollback

### Authentication Configuration (`.env.example`, `.env.dev.example`, `services/startup_config.py`)
```env
JWT_ALGORITHM=RS256,EdDSA
AUTH_SARATHI_ENABLED=true
AUTH_SARATHI_ISSUER=https://sarathi.bhiv.internal/authority
AUTH_SARATHI_AUDIENCE=masterdb
AUTH_SARATHI_PINNED_KEYS_PATH=/run/secrets/sarathi-ed25519-pinned-keys.json
AUTH_SARATHI_CALLERS_PATH=/run/secrets/sarathi-callers.json
```
- **Pinned-Key Rotation:** Add both the old and new `{"<64_hex_kid>": "<base64url_x>"}` entries to `AUTH_SARATHI_PINNED_KEYS` / `AUTH_SARATHI_PINNED_KEYS_PATH`, reload/restart, and remove the retired `kid` after Sarathi completes rotation.
- **Never** use sample/non-prod keys in production. Do **not** modify Alay's production `.env` without approval.

### Caller Registration Guide
Add each authorized Sarathi caller to `AUTH_SARATHI_CALLERS_JSON` (or `AUTH_SARATHI_CALLERS_PATH`):
```json
{
  "bhiv.example.caller.v1": {
    "enabled": true,
    "roles": ["ecosystem-reader"],
    "scopes": ["masterdb:capabilities:read"],
    "entitlements": ["TANTRA"],
    "allowed_policies": ["masterdb.vajra.read@v1"],
    "allowed_operations": ["vajra:read"]
  }
}
```
To disable a caller immediately without removing the entry, set `"enabled": false`.

### Staged Deployment & Rollback
1. **Stage 1 (Dual-Stack Migration):** Deploy with `JWT_ALGORITHM=RS256,EdDSA` and `AUTH_SARATHI_ENABLED=true` once Hemanth supplies official pinned keys and registered caller details.
2. **Stage 2 (Sarathi-Only):** After RS256 clients migrate, set `JWT_ALGORITHM=EdDSA` and remove legacy `AUTH_JWT_PUBLIC_KEY*` / `AUTH_ISSUER=tantra-sarathi`.
3. **Rollback:** Set `AUTH_SARATHI_ENABLED=false` and `JWT_ALGORITHM=RS256` (keeping `sarathi_consumed_tokens` / `sarathi_write_decisions` tables intact — additive schema is backward-compatible).

---

## 6. Verification & Secret Scan

- **Full Pytest Suite (no exclusions):** **1,148 passed, 1 skipped** (`tests/test_production_verify_auth.py` skips when `.env.dev` is absent), **0 failed**, 6 warnings (`536.96s`).
- **`tests/test_sarathi_eddsa_v15_security.py`:** **12 passed, 0 failed** (`5.91s`) — covers all offline Sarathi v1.5 checks, official decision & signed-request test vectors, non-`/production/*` single-consume, pinned-key thumbprint validation, algorithm gating, RS256 coexistence, concurrent/multi-instance/restart SQLite replay, write `sub` replay, fail-closed replay storage, token revocation, VAJRA user/Pravesh SSO separation, and single-consumption in `SecurityMiddleware`.
- **Shared PostgreSQL Replay Note:** No local PostgreSQL instance is running on `127.0.0.1:5432` or `5433`, so shared PostgreSQL multi-instance replay remains to be verified in Staging/Dev against `MASTERDB_DATABASE_URL` (SQLite tests are not treated as proof of production PostgreSQL concurrency).
- **`flake8 --max-line-length=120`** on `auth/sarathi_registry.py`, `auth/sarathi_replay.py`, `tests/test_sarathi_eddsa_v15_security.py`, `auth/models.py`, `security/middleware.py`: **exited `0`**.
- **`python -m compileall -q auth api governance security services tests main.py`:** exited `0`.
- **`git diff --check`:** exited `0`.
- **Secret scan:** 0 matches across modified/added files.
