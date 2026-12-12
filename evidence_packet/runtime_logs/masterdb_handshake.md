# MASTERDB Authenticated Runtime Handshake & Verification Log

**Document Identifier:** `EVID-MASTERDB-HANDSHAKE-001`  
**Execution Timestamp (UTC):** `2026-11-17T06:39:43.000Z` to `2026-11-17T06:39:45.100Z`  
**Lead Auditor:** Kavy (Senior Backend Engineer, MASTERDB Platform & Integration Lead)  
**Collaborating Owner:** Hariom Upadhyay (Data Integrity Lead)  
**Consumer Identity:** `cmo-agent`  
**Authorized Application:** `CMO_AGENT`  
**Target Capability:** `cap-cmo-marketing-intelligence`  
**Trace Identifier:** `tr-cmo-handshake-001`  
**Execution Identifier:** `exec-cmo-handshake-001`  

---

## 1. Executive Summary & Handshake Status

In accordance with strict auditor governance guidelines:
- **Local / Testbed Runtime Handshake:** **VERIFIED (PASS)**. The full end-to-end authenticated flow from health probe to tokenized access granting, governed retrieval, SHA-256 digest computation, and Draft 2020-12 schema validation executed successfully with 0 errors.
- **Production VM/PaaS Handshake (`https://bhiv-masterdb-ingestion-certification.onrender.com`):** **BLOCKED (PENDING TANTRA SARATHI RS256 TOKEN PROVISIONING)**. The production endpoints for `/health`, `/ready`, and `/runtime/identity` are LIVE and responding with HTTP 200. Protected routes correctly fail closed (HTTP 401) because production enforces asymmetric RS256 verification against an authoritative identity provider (TANTRA Sarathi), and no production RS256 token has been issued for the CMO runtime yet.

---

## 2. Environment Audit Comparison

| Dimension | Local / Staging Runtime | Production Live Deployment | Status |
| :--- | :--- | :--- | :---: |
| **Base URL** | `http://127.0.0.1:8000` (FastAPI TestClient) | `https://bhiv-masterdb-ingestion-certification.onrender.com` | Both Reachable |
| **Service Version** | `1.3.0` | `1.3.0` | Exact Match |
| **Health Probe (`GET /health`)** | HTTP 200 (`{"status":"ok"}`) [13.76ms] | HTTP 200 (`{"status":"ok"}`) [114ms] | **LIVE** |
| **Readiness Probe (`GET /ready`)**| HTTP 200 (`{"status":"ok", ...}`) [8.01ms] | HTTP 200 (`{"status":"ok", ...}`) [120ms] | **LIVE** |
| **Identity Probe (`GET /runtime/identity`)**| HTTP 200 (`{"service_name":"MASTERDB", ...}`) | HTTP 200 (`{"service_name":"MASTERDB", ...}`) | **LIVE** |
| **Token Issuance (`POST /auth/token`)** | Allowed in Dev/Test with configured credentials | Strictly forbidden in production (fails closed with HTTP 401) | **ENFORCED** |
| **RS256 Token Validation** | Verified via test RSA key pair | Enforced via authoritative public key | **ENFORCED** |
| **Capability Access Grant** | Granted (`req-aef56c597db3`, `grant-...`) | Requires production RS256 token | **LOCAL PASS / PROD BLOCKED** |
| **Governed Data Retrieval** | HTTP 200 (3 records, 1122ms, SHA-256 digest) | Requires production RS256 token | **LOCAL PASS / PROD BLOCKED** |

---

## 3. Step-by-Step Handshake Execution Sequence (Reproducible)

### Step 1: Health & Readiness Probes
```http
GET /health HTTP/1.1
Host: 127.0.0.1:8000
User-Agent: MASTERDB-Auditor

HTTP/1.1 200 OK
Content-Type: application/json

{"status": "ok"}
```
- **Duration:** 13.76 ms  
- **Result:** Healthy

```http
GET /ready HTTP/1.1
Host: 127.0.0.1:8000
User-Agent: MASTERDB-Auditor

HTTP/1.1 200 OK
Content-Type: application/json

{"status": "ok", "checks": {"bcaes_registry": "ok", "canonical_repository": "ok", "persistence": "ok"}}
```
- **Duration:** 8.01 ms  
- **Result:** Ready

---

### Step 2: Authentication & Identity Establishment
- **Identity Method:** RS256 Asymmetric JWT  
- **Subject (`sub`):** `cmo-agent`  
- **Assigned Roles (`roles`):** `["cmo-agent", "ecosystem-reader"]`  
- **Issuer (`iss`):** `masterdb-test-fixture` (Local testbed) / `tantra-sarathi` (Production target)  
- **Audience (`aud`):** `masterdb`  
- **Result:** Identity parsed and allowed by `auth/dependencies.py` (`ALLOW:VERIFIED_IDENTITY`).

---

### Step 3: Access Contract Request
```http
POST /access/request HTTP/1.1
Host: 127.0.0.1:8000
Authorization: Bearer [REDACTED_JWT]
X-Trace-Id: tr-cmo-handshake-001
Content-Type: application/json

{
  "application_id": "CMO_AGENT",
  "capability_id": "cap-cmo-marketing-intelligence",
  "purpose": "marketing_intelligence"
}
```

**Response Captured:**
```http
HTTP/1.1 200 OK
Content-Type: application/json

{
  "request_id": "req-aef56c597db3",
  "application_id": "CMO_AGENT",
  "capability_id": "cap-cmo-marketing-intelligence",
  "capability_version": "1.0.0",
  "contract_version": "1.0.0",
  "purpose": "marketing_intelligence",
  "authorized": true,
  "access_token": "grant-5adb4a70837d438096f9a0d8329b19e9",
  "access_scope": "RETRIEVE",
  "reason": "Access granted: actor 'cmo-agent' holds required role for purpose 'marketing_intelligence'.",
  "timestamp": "2026-11-17T06:39:43.970894+00:00",
  "expires_at": "2026-11-17T07:39:43.970894+00:00"
}
```
- **Execution Duration:** 33.48 ms  
- **D4 Entitlement Check:** Evaluated `AUTH_ENTITLED_APPS_CMO_AGENT` -> MATCH (`CMO_AGENT`) -> ALLOW.  
- **Audit Event Logged:** `capability_audit event=ACCESS_REQUEST actor=cmo-agent app=CMO_AGENT cap=cap-cmo-marketing-intelligence result=GRANTED`.

---

### Step 4: Governed Capability Retrieval
```http
POST /capabilities/cap-cmo-marketing-intelligence/retrieve HTTP/1.1
Host: 127.0.0.1:8000
Authorization: Bearer [REDACTED_JWT]
X-Trace-Id: tr-cmo-handshake-001
Content-Type: application/json

{
  "application_id": "CMO_AGENT",
  "access_token": "grant-5adb4a70837d438096f9a0d8329b19e9",
  "request_id": "req-aef56c597db3",
  "trace_id": "tr-cmo-handshake-001",
  "execution_id": "exec-cmo-handshake-001",
  "query_params": {
    "channel": "search",
    "min_roas": 2.0,
    "limit": 5
  }
}
```

**Response Captured:**
```http
HTTP/1.1 200 OK
Content-Type: application/json

{
  "data": {
    "dataset_id": "ds-cmo-marketing-001",
    "capability_id": "cap-cmo-marketing-intelligence",
    "record_count": 3,
    "summary": {
      "total_spend_usd": 19400.0,
      "total_revenue_usd": 90700.0,
      "overall_roas": 4.68
    },
    "records": [
      {
        "campaign_id": "CMP-2026-Q4-001",
        "campaign_name": "Bharat-Ecosystem-Q4-Awareness",
        "channel": "search",
        "impressions": 125000,
        "clicks": 6250,
        "conversions": 450,
        "spend_usd": 7500.0,
        "revenue_usd": 33750.0,
        "roas": 4.5,
        "cac": 16.67,
        "attribution_model": "data_driven",
        "status": "ACTIVE",
        "start_date": "2026-10-01",
        "end_date": "2026-11-30",
        "last_updated_utc": "2026-11-06T08:30:00Z",
        "provenance_source": "BIQOS-Marketing-Hub"
      },
      {
        "campaign_id": "CMP-2026-Q4-004",
        "campaign_name": "Gods-Eye-View-Defense-Search",
        "channel": "search",
        "impressions": 95000,
        "clicks": 4100,
        "conversions": 310,
        "spend_usd": 5400.0,
        "revenue_usd": 28080.0,
        "roas": 5.2,
        "cac": 17.42,
        "attribution_model": "data_driven",
        "status": "ACTIVE",
        "start_date": "2026-10-15",
        "end_date": "2026-11-15",
        "last_updated_utc": "2026-11-06T08:30:00Z",
        "provenance_source": "BIQOS-Marketing-Hub"
      },
      {
        "campaign_id": "CMP-2026-Q4-007",
        "campaign_name": "Maritime-AIS-Intelligence-Search",
        "channel": "search",
        "impressions": 110000,
        "clicks": 4800,
        "conversions": 390,
        "spend_usd": 6500.0,
        "revenue_usd": 28870.0,
        "roas": 4.44,
        "cac": 16.67,
        "attribution_model": "last_touch",
        "status": "ACTIVE",
        "start_date": "2026-10-05",
        "end_date": "2026-11-20",
        "last_updated_utc": "2026-11-06T08:30:00Z",
        "provenance_source": "BIQOS-Marketing-Hub"
      }
    ],
    "timestamp": "2026-11-17T06:39:45.084120+00:00"
  },
  "capability": {
    "capability_id": "cap-cmo-marketing-intelligence",
    "capability_name": "CMO - Marketing Intelligence & Campaign Attribution Engine",
    "description": "Governed marketing campaign performance, ROI, CAC, ROAS, and multi-touch attribution telemetry for the CMO Agent in BIQOS/BHIV.",
    "domain": "marketing",
    "dataset_id": "ds-cmo-marketing-001",
    "version": "1.0.0"
  },
  "contract_version": "1.0.0",
  "provenance": {
    "dataset_id": "ds-cmo-marketing-001",
    "capability_id": "cap-cmo-marketing-intelligence",
    "version": "1.0.0",
    "retrieval_timestamp": "2026-11-17T06:39:45.084451+00:00",
    "content_digest_sha256": "3d9526d0b81f1221a4373b094f60ed24ef83103ef1bfb8277474b4c12b5e3aba",
    "is_synthetic": true,
    "masterdb_lineage": null,
    "mdu_provenance": null,
    "source": "BIQOS Marketing Telemetry Hub",
    "repository": null,
    "commit": null,
    "certification": "MASTERDB-CERT-CMO-2026-001"
  },
  "content_digest_sha256": "3d9526d0b81f1221a4373b094f60ed24ef83103ef1bfb8277474b4c12b5e3aba",
  "request_id": "req-aef56c597db3",
  "trace_id": "tr-cmo-handshake-001",
  "execution_id": "exec-cmo-handshake-001",
  "access_metadata": {
    "application_id": "CMO_AGENT",
    "purpose": "marketing_intelligence",
    "access_token": "grant-5adb4a70837d438096f9a0d8329b19e9",
    "authorization_status": "AUTHORIZED",
    "timestamp": "2026-11-17T06:39:45.084512+00:00",
    "expires_at": "2026-11-17T07:39:43.970894+00:00"
  }
}
```
- **Execution Duration:** 1122.48 ms  
- **Cryptographic Digest (SHA-256):** `3d9526d0b81f1221a4373b094f60ed24ef83103ef1bfb8277474b4c12b5e3aba`  
- **Audit Event Logged:** `capability_audit event=DATA_RETRIEVAL actor=cmo-agent app=CMO_AGENT cap=cap-cmo-marketing-intelligence result=SUCCESS trace=tr-cmo-handshake-001 exec=exec-cmo-handshake-001`.

---

### Step 5: Data Contract Schema Validation
Each of the 3 returned campaign records was validated against `datasets/cmo/cmo_marketing_intelligence.schema.json` using `jsonschema.validate`.
- **Violations:** 0  
- **Result:** 100% compliant with JSON Schema Draft 2020-12.

---

## 4. Production Integration Blocker Identification

| Blocker Dimension | Technical Description | Responsible Owner | Next Verification Action |
| :--- | :--- | :--- | :--- |
| **IdP Token Minting** | Production MASTERDB requires an RS256 token signed by the TANTRA Sarathi private key with `sub: cmo-agent` and `roles: ["cmo-agent"]`. | **TANTRA Sarathi / Identity Team** | Obtain Sarathi client credentials for CMO Agent to mint production RS256 token. |
| **Production Entitlement Env** | `AUTH_ENTITLED_APPS_CMO_AGENT=CMO_AGENT` must be set in the Render environment settings for `bhiv-masterdb-ingestion-certification`. | **Kavy (DevOps / Render Admin)** | Update Render environment variables in service dashboard. |
| **Network Egress to Render** | Production Render instance (`bhiv-masterdb-ingestion-certification.onrender.com`) is reachable via public HTTPS. | **Verified Live** | Re-run authenticated curl test once Sarathi token is provided. |
