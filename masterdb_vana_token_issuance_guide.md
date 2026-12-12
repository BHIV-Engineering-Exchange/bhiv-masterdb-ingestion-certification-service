# MASTERDB VANA Scoped Read-Only Token Issuance Guide

**Document Identifier:** `GUIDE-MASTERDB-VANA-TOKEN-001`  
**Audience:** MASTERDB Platform Administrators & Security Operations  
**Target Identity:** `vana-service`  
**Granted Scope:** `masterdb:capabilities:read`  

---

## 1. Lifecycle Status Matrix

| Dimension | Implemented | Tested Locally | Deployed | Verified in Production | Pending Approval |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Token Issuance CLI (`scripts/issue_vana_token.py`)** | **YES** | **YES** | NO | NO | YES |
| **Cryptographic Signing (RS256 & HS256)** | **YES** | **YES** | NO | NO | YES |
| **Token Revocation Workflow (`POST /admin/tokens/revoke`)** | **YES** | **YES** | NO | NO | YES |
| **Production Key Provisioning** | PENDING | PENDING | NO | NO | YES |
| **VANA Secret Handshake Delivery** | PENDING | PENDING | NO | NO | YES |

---

## 2. Core Security Invariants

Administrators generating VANA access credentials must adhere to the following mandatory rules:
1. **Zero Hardcoded Credentials:** Never hardcode secrets, private keys, or tokens in scripts, documentation, or source control.
2. **Never Commit Credentials to Git:** Ensure `.gitignore` continues to block `.env`, `*.pem`, `*.key`, and secret token files.
3. **Log Sanitization:** Application logs must never log raw token strings. Only sanitized previews (e.g. `vana-...` or JTI identifiers) are permitted.
4. **Least-Privilege Enforcement:** VANA tokens must ONLY be granted `masterdb:capabilities:read`. Under no circumstances should `bhiv-admin`, `admin`, `operator`, or write roles be assigned to a VANA catalog reader.
5. **Finite Expiration:** Every token must carry an explicit expiration time (`exp`). The recommended maximum production lifetime is **24 hours (1440 minutes)** for automated rotation or **7 days (10080 minutes)** for manual rotation cycles.
6. **Revocation Ready:** Keep a record of the unique token ID (`jti`) so the token can be revoked immediately if compromised.

---

## 3. Production Token Issuance Procedure (RS256)

In production, MASTERDB requires asymmetric `RS256` tokens signed with the authoritative RSA private key matching the public key configured in `AUTH_JWT_PUBLIC_KEY`.

### Step 1: Ensure Authoritative Key Access
Ensure the RSA 2048-bit (or 4096-bit) private key is securely mounted on the administrator workstation or bastion host (e.g. at `/etc/secrets/masterdb_rs256.key`).

### Step 2: Execute Administrative Issuance Script
```bash
python scripts/issue_vana_token.py \
  --actor "vana-service" \
  --scope "masterdb:capabilities:read" \
  --roles "vana-service" \
  --issuer "masterdb" \
  --audience "masterdb" \
  --expiry-minutes 1440 \
  --private-key-path "/etc/secrets/masterdb_rs256.key" \
  --algorithm "RS256" \
  --out "/tmp/vana_bearer_token.jwt"
```

### Step 3: Inspect Token Metadata
The script will output structured metadata:
```json
{
  "actor": "vana-service",
  "scopes": [
    "masterdb:capabilities:read"
  ],
  "jti": "e4c5b3d2a1f04987ba3456789abcdef0",
  "expires_at": "2026-11-19T12:00:00+00:00",
  "token_type": "Bearer"
}
```
> [!IMPORTANT]
> Save the `jti` in your secure operational ledger. It will be required if emergency revocation is requested.

---

## 4. Non-Production / Staging Token Issuance Procedure (HS256)

For local development or staging environments where symmetric signing is configured:

```powershell
$env:ENVIRONMENT = "development"
$env:AUTH_JWT_SECRET = "your-secure-staging-jwt-secret-key-32chars"

python scripts/issue_vana_token.py `
  --actor "vana-service" `
  --scope "masterdb:capabilities:read" `
  --roles "vana-service" `
  --expiry-minutes 60 `
  --secret $env:AUTH_JWT_SECRET `
  --algorithm "HS256"
```

---

## 5. Token Verification (Pre-Handover Check)

Before handing the token over to the VANA integration team, test it against the target endpoint:

```bash
# Export the token
export VANA_TOKEN=$(cat /tmp/vana_bearer_token.jwt)

# Execute test probe
curl -i \
  -H "Authorization: Bearer $VANA_TOKEN" \
  http://163.128.209.18:30308/capabilities
```

**Expected Response:**
```http
HTTP/1.1 200 OK
Content-Type: application/json

[
  {
    "capability_id": "cap-vana-forest-cover",
    "capability_name": "Forest Cover & Canopy Density Assessment",
    "domain": "geospatial",
    ...
  }
]
```

---

## 6. Token Revocation Workflow

If a token is compromised or access needs to be terminated ahead of expiration:

### Method A: Via Admin REST API
An authorized administrator holding the `bhiv-admin` role can revoke the token via the `/admin/tokens/revoke` endpoint:

```bash
curl -i -X POST \
  -H "Authorization: Bearer <ADMIN_BEARER_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"jti": "e4c5b3d2a1f04987ba3456789abcdef0", "reason": "Scheduled credential rotation"}' \
  http://163.128.209.18:30308/admin/tokens/revoke
```

**Expected Response:**
```http
HTTP/1.1 200 OK
Content-Type: application/json

{
  "status": "revoked",
  "identifier": "e4c5b3d2a1f04987..."
}
```

### Method B: Via Python CLI / Script
On the application server or container:
```python
import main

main.auth_service.revoke_token(
    "e4c5b3d2a1f04987ba3456789abcdef0",
    reason="Compromised credential rotation"
)
```

Immediately after revocation, any request presenting this token will return:
```http
HTTP/1.1 401 Unauthorized
{"detail": "DENY:INVALID_CREDENTIALS: Token has been revoked."}
```
