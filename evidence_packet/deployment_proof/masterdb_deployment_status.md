# MASTERDB Production Deployment Status & Runtime Evidence

**Document Identifier:** `EVID-MASTERDB-DEPLOY-001`  
**Audit Date:** 2026-11-17T12:18:30+05:30  
**Production Host:** Render (PaaS)  
**Production URL:** `https://bhiv-masterdb-ingestion-certification.onrender.com`  
**Contract Version Deployed:** `1.3.0`  
**Auditor:** Kavy (Senior Backend Engineer, MASTERDB Platform & Integration Lead)  

---

## 1. Live Endpoint Probes (Actual Network Verification)

Direct HTTPS probes were executed against the live production deployment.

### 1.1. Health Endpoint (`GET /health`)
- **URL:** `https://bhiv-masterdb-ingestion-certification.onrender.com/health`  
- **Observed Status:** `HTTP 200 OK`  
- **Response Payload:**
  ```json
  {"status": "ok"}
  ```
- **Finding:** Service container is actively running and serving HTTP traffic.

### 1.2. Readiness Probe (`GET /ready`)
- **URL:** `https://bhiv-masterdb-ingestion-certification.onrender.com/ready`  
- **Observed Status:** `HTTP 200 OK`  
- **Response Payload:**
  ```json
  {
    "status": "ok",
    "checks": {
      "bcaes_registry": "ok",
      "canonical_repository": "ok"
    }
  }
  ```
- **Finding:** Internal BCAES registry and canonical repository subsystem checks report healthy.

### 1.3. Runtime Identity Probe (`GET /runtime/identity`)
- **URL:** `https://bhiv-masterdb-ingestion-certification.onrender.com/runtime/identity`  
- **Observed Status:** `HTTP 200 OK`  
- **Response Payload:**
  ```json
  {
    "service_name": "MASTERDB",
    "version": "1.3.0",
    "constitutional_role": "Knowledge Layer participant",
    "capabilities": [
      "dataset-validation-certification",
      "knowledge-package-lifecycle",
      "knowledge-object-provenance",
      "data-stream-orchestration",
      "replay-engine"
    ]
  }
  ```
- **Finding:** Confirms canonical service identity and version `1.3.0` deployed in production.

### 1.4. Protected Capabilities Discovery (`GET /capabilities`)
- **URL:** `https://bhiv-masterdb-ingestion-certification.onrender.com/capabilities`  
- **Observed Status:** `HTTP 401 Unauthorized`  
- **Response Payload:**
  ```json
  {
    "error": {
      "type": "http_error",
      "message": "DENY:MISSING_IDENTITY",
      "path": "/capabilities"
    }
  }
  ```
- **Finding:** Authenticated route properly fails closed when called without a valid Bearer token.

### 1.5. Production Token Minting Probe (`POST /auth/token`)
- **URL:** `https://bhiv-masterdb-ingestion-certification.onrender.com/auth/token`  
- **Observed Status:** `HTTP 401 Unauthorized`  
- **Response Payload:**
  ```json
  {
    "error": {
      "type": "http_error",
      "message": "AUTH_ALLOWED_ACTORS must be configured for local token issuance.",
      "path": "/auth/token"
    }
  }
  ```
- **Finding:** Confirms production safety guard: token issuance is disabled on the production container.

---

## 2. Production Deployment Environment Analysis

| Configuration Dimension | Observed Setting / Status | Audit Finding |
| :--- | :--- | :--- |
| **Hosting Platform** | Render Web Service | Live container responding to public HTTPS requests |
| **Database Persistence** | Ephemeral / SQLite in-memory fallback | `MASTERDB_DATABASE_URL` is unconfigured in production environment variables. Service relies on local container storage, which is ephemeral across restarts on default Render plans. |
| **Authentication Keys** | `AUTH_JWT_SECRET` set; `AUTH_JWT_PUBLIC_KEY` configured | Asymmetric RS256 verification is active. Unauthenticated requests are rejected. |
| **MDU Parakosha Bridge** | `https://parakosha.blackholeinfiverse.com` | Reachable (HTTP 200 on `/health`). |

---

## 3. Production Deployment Verdict

- **MASTERDB Public Deployment Status:** **VERIFIED LIVE (Readiness/Health)**
- **MASTERDB CMO Runtime Integration Status:** **BLOCKED (Requires TANTRA Sarathi RS256 token issuance & Render environment variable update `AUTH_ENTITLED_APPS_CMO_AGENT=CMO_AGENT`)**
