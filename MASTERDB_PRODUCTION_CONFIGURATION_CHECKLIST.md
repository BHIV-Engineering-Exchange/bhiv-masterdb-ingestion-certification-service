# MasterDB Production Configuration Checklist (Sanitized)

**Date:** 2026-12-17  
**Note:** Never commit or expose raw keys, JWTs, API keys, or `.env` values.

| Setting | Required Production Value / Constraint | Verification / Status |
|---|---|---|
| `ENVIRONMENT` / `MASTERDB_ENV` | `production` | Validated in `deploy-production.yml` pre-flight check |
| `JWT_ALGORITHM` | `RS256,EdDSA` (Stage 1 dual-stack until all RS256 consumers migrate; `EdDSA` only after M1–M7) | Preserves RS256 backward compatibility for non-privileged `ecosystem-reader` |
| `AUTH_JWT_SECRET` | Non-empty high-entropy secret (never default/ephemeral) | Validated non-empty at startup & pre-flight |
| `AUTH_ISSUER` | `tantra-sarathi` (for legacy RS256 compatibility) | Validated non-empty |
| `AUTH_JWT_AUDIENCE` | `masterdb` (or comma-separated approved audiences) | Validated non-empty |
| `AUTH_JWT_PUBLIC_KEY` / `_PATH` | Authoritative `>=2048`-bit RSA public key for `tantra-sarathi` | Required when `RS256` is enabled in `JWT_ALGORITHM` |
| `AUTH_SARATHI_ENABLED` | `true` | Enables Sarathi v1.5 EdDSA verification |
| `AUTH_SARATHI_ISSUER` | `https://sarathi.bhiv.internal/authority` | Verified in live Sarathi staging E2E |
| `AUTH_SARATHI_AUDIENCE` | `masterdb` | Verified in live Sarathi staging E2E |
| `AUTH_SARATHI_PINNED_KEYS` / `_PATH` | Official Sarathi Ed25519 `kid -> base64url(x)` map | Required when `EdDSA` is enabled in `JWT_ALGORITHM` |
| `AUTH_SARATHI_CALLERS_JSON` / `_PATH` | **Production callers ONLY** (do **NOT** include staging test caller `bhiv.masterdb.e2e_client.test.v1`). **Every caller entry MUST explicitly specify BOTH `allowed_policies` and `allowed_operations`** (omitting `allowed_operations` fails closed with `403 DENY:SARATHI_POLICY_DENIED`). | Staging test caller remains excluded from production; both fields required per caller |
| `MASTERDB_DATABASE_URL` | Shared PostgreSQL (`postgresql://...`), **no SQLite/in-memory fallback** | Enforced by `resolve_vajra_database_url()` & replay store |
| `POLICY_OPERATION_MAP` | Only `masterdb.read@v1` is `confirmed: True`; all other 8 policies `confirmed: False` | Verified fail-closed in `auth/sarathi_registry.py` |
| Host NTP Synchronization | `chrony` / `systemd-timesyncd` active (`<1s` skew against Sarathi UTC) | **Action for Alay:** Provide production VM `timedatectl` / `chronyc tracking` evidence before cutover |
