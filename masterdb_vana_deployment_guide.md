# MASTERDB VANA Scoped Read-Only Token Access Deployment & Rollout Guide

**Document Identifier:** `DEPLOY-MASTERDB-VANA-001`  
**Date:** 2026-11-18  
**Author:** MASTERDB Platform & Security Engineering  
**Target Environment:** Staging & Production (`http://163.128.209.18:30308`)  

---

## 1. Lifecycle Status Matrix

| Dimension | Implemented | Tested Locally | Deployed | Verified in Production | Pending Approval |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Code Changes (Auth & Scope Dependencies)** | **YES** | **YES** | NO | NO | YES |
| **OpenAPI & Documentation Updates** | **YES** | **YES** | NO | NO | YES |
| **Test Suite Verification (130 Tests Passing)** | **YES** | **YES** | NO | NO | YES |
| **Staging Deployment** | PENDING | PENDING | NO | NO | YES |
| **Production Deployment (`163.128.209.18:30308`)** | PENDING | PENDING | NO | NO | YES |
| **VANA Integration Smoke Test Verification** | PENDING | PENDING | NO | NO | YES |

---

## 2. Pre-Deployment Considerations & Approvals

> [!WARNING]
> Do not deploy directly to production without formal sign-off from Platform Security Lead and CMO/VANA Product Owners.
> The service currently running on `163.128.209.18:30308` is serving live or staging ecosystem traffic.

### Required Approvals:
1. **Security Lead:** Review `masterdb_vana_readonly_auth_audit.md` and `masterdb_vana_readonly_implementation.md`.
2. **Platform Ops Lead:** Verify environment variable mappings and key pair distribution.
3. **VANA Integration Lead:** Confirm service identity name (`vana-service`) and scope name (`masterdb:capabilities:read`).

---

## 3. Environment Variable Configuration

No breaking environment changes are required. Ensure the following variables are present in the target environment:

| Variable | Required in Production | Description | Sample / Default Value |
|---|:---:|---|---|
| `ENVIRONMENT` | Yes | Target runtime environment | `production` |
| `AUTH_JWT_PUBLIC_KEY` | Yes (or `..._PATH`) | Authoritative RS256 RSA public key PEM | `-----BEGIN PUBLIC KEY-----\n...` |
| `AUTH_JWT_PUBLIC_KEY_PATH` | Optional | File path to authoritative RSA public key | `/etc/secrets/jwt_rs256.pub` |
| `AUTH_JWT_AUDIENCE` | No | Additional accepted JWT audiences | `masterdb,tantra-bridge` |
| `AUTH_ISSUER` | No | Additional accepted JWT issuers | `tantra-sarathi,masterdb` |
| `AUTH_REVOCATION_STORE_PATH` | Optional | Persistent path for revoked JWT ledger | `/data/masterdb/revoked_tokens.json` |
| `MASTERDB_STORAGE_DIR` | Yes | Base storage directory for state & persistence | `/data/masterdb` |

---

## 4. Database & Migration Requirements

- **Database Migrations:** **NONE**.
- The capability registry and authentication subsystems use the modular persistence and artifact store architecture.
- Token revocation is backed by in-memory thread-safe sets and optionally persisted to `revoked_tokens.json` in `MASTERDB_STORAGE_DIR`. No relational database schema migrations are necessary.

---

## 5. Step-by-Step Deployment Instructions

### Phase 1: Pre-Deployment Build & Verification
1. Ensure the workspace clean state:
   ```bash
   git status
   ```
2. Execute the verification test suite:
   ```bash
   pytest -W ignore tests/test_vana_readonly_auth.py tests/test_authentication_security.py
   ```
3. Build the container image:
   ```bash
   docker build -t masterdb-ingestion-certification-service:v1.3.1-vana-scoped .
   ```

### Phase 2: Staging Deployment & Probe
1. Deploy image to the staging container cluster.
2. Verify liveness and readiness probes:
   ```bash
   curl -s http://staging-host:8000/health
   curl -s http://staging-host:8000/ready
   ```
3. Execute the automated smoke test script against staging:
   ```bash
   # Unauthenticated must return 401
   curl -i http://staging-host:8000/capabilities
   ```

### Phase 3: Production Rollout (`http://163.128.209.18:30308`)
1. Pull and deploy container image `v1.3.1-vana-scoped` to the production host/pod.
2. Confirm container startup logs:
   - Verify `AuthService` initialized with RS256 public key.
   - Verify readiness checks report `checks: {"bcaes_registry":"ok", "canonical_repository":"ok", "persistence":"ok"}`.
3. Validate unauthenticated request returns `401 Unauthorized`:
   ```bash
   curl -i http://163.128.209.18:30308/capabilities
   # Expected: HTTP 401 Unauthorized
   ```

### Phase 4: Token Provisioning & VANA Verification
1. Generate the production token using `scripts/issue_vana_token.py` (see `masterdb_vana_token_issuance_guide.md`).
2. Securely deliver the token to the VANA service environment via secret manager.
3. Execute authenticated smoke test:
   ```bash
   curl -i \
     -H "Authorization: Bearer <VANA_READ_ONLY_TOKEN>" \
     http://163.128.209.18:30308/capabilities
   # Expected: HTTP 200 OK with capabilities array
   ```

---

## 6. Rollback Instructions

If unexpected errors occur post-deployment:
1. **Container Rollback:**
   Revert the deployed container to the previous stable image tag:
   ```bash
   docker tag masterdb-ingestion-certification-service:v1.3.0-previous current
   docker restart masterdb-service
   ```
2. **Git Commit Revert:**
   If running directly on host, checkout the previous commit:
   ```bash
   git revert --no-edit HEAD
   systemctl restart masterdb
   ```
3. **Data Impact:** Zero data loss or corruption risk, as no database schema changes were made.

---

## 7. VANA Integration Testing Instructions

Share the following test procedure with the VANA integration team:

```bash
# 1. Test unauthenticated request (verifies protection is active)
curl -i http://163.128.209.18:30308/capabilities
# Expected: HTTP 401 Unauthorized

# 2. Test authenticated discovery with provided token
curl -i \
  -H "Authorization: Bearer <VANA_TOKEN>" \
  http://163.128.209.18:30308/capabilities
# Expected: HTTP 200 OK

# 3. Test filtering by domain
curl -i \
  -H "Authorization: Bearer <VANA_TOKEN>" \
  "http://163.128.209.18:30308/capabilities?domain=geospatial"
# Expected: HTTP 200 OK (only geospatial capabilities returned)

# 4. Verify write protection is active (must be blocked)
curl -i -X POST \
  -H "Authorization: Bearer <VANA_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"capability_id": "test", "capability_name": "test", "description": "test", "dataset_id": "test"}' \
  http://163.128.209.18:30308/capabilities
# Expected: HTTP 403 Forbidden
```
