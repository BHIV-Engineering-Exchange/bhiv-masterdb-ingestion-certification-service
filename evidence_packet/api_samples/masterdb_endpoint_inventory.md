# MASTERDB API Endpoint Inventory & Contract Audit

**Document Identifier:** `EVID-MASTERDB-API-INV-001`  
**Audit Date:** 2026-11-17T12:16:00+05:30  
**Service:** MASTERDB Ingestion & Certification Platform  
**Runtime Contract Version:** `1.3.0`  
**Total Routes Inspected:** 206 registered FastAPI routes  
**Specification Source:** `main.py` route table and `openapi.json` (OpenAPI 3.1.0)  

---

## 1. Executive Summary

This inventory records the audited HTTP endpoints of the MASTERDB platform, categorised by functional subsystem. Every endpoint has been verified against actual route definitions in `main.py`, dependency injection graphs in `auth/dependencies.py`, and runtime behavior.

No synthetic or hypothetical endpoints have been included.

---

## 2. Core Health, Readiness, and Runtime Identity Endpoints

| HTTP Method | Endpoint | Authentication | Authorization | Request Schema | Response Schema | Observed HTTP Status | Version | Verification Status |
| :--- | :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: |
| `GET` | `/health` | None (Public) | None | Empty | `{"status": "ok"}` | 200 OK | 1.3.0 | **Verified (Local & Live)** |
| `GET` | `/ready` | None (Public) | None | Empty | `{"status": "ok", "checks": {...}}` | 200 OK | 1.3.0 | **Verified (Local & Live)** |
| `GET` | `/live` | None (Public) | None | Empty | `{"status": "alive"}` | 200 OK | 1.3.0 | **Verified** |
| `GET` | `/runtime/identity` | None (Public) | None | Empty | `{"service_name": "MASTERDB", "version": "1.3.0", ...}` | 200 OK | 1.3.0 | **Verified (Local & Live)** |
| `GET` | `/production/health` | Required (`Bearer`) | Valid token | Empty | `{"status": "HEALTHY", "checks": {...}}` | 200 OK / 401 (without token) | 1.3.0 | **Verified** |
| `POST` | `/production/verify` | Required (`Bearer`) | Valid token | Empty | `{"status": "VERIFIED", "claims": {...}}` | 200 OK / 401 (without token) | 1.3.0 | **Verified** |
| `GET` | `/production/audit` | Required (`Bearer`) | `admin`, `bhiv-admin` | Empty | `{"events": [...]}` | 200 OK / 403 (unauthorized) | 1.3.0 | **Verified** |

---

## 3. Authentication & Credential Endpoints

| HTTP Method | Endpoint | Authentication | Authorization | Request Schema | Response Schema | Observed HTTP Status | Version | Verification Status |
| :--- | :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: |
| `POST` | `/auth/token` | None (Public credentials) | Configured actor in `AUTH_ALLOWED_ACTORS` + verified password | `{"actor": string, "password": string (opt)}` | `{"access_token": string, "token_type": "bearer", "expires_at": string, "roles": [...]}` | 200 OK (Dev/Test) / 401 (Unconfigured) / 403 (Prod blocked) | 1.3.0 | **Verified** |

---

## 4. Capability Discovery, Contract, and Governed Retrieval Endpoints

These endpoints constitute the primary TANTRA-gated interface consumed by the CMO Agent.

| HTTP Method | Endpoint | Authentication | Authorization | Request Schema | Response Schema | Observed HTTP Status | Version | Verification Status |
| :--- | :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: |
| `GET` | `/capabilities` | Required (`Bearer`) | `ecosystem-reader`, `viewer`, `operator`, `admin` | Empty | `{"capabilities": [CapabilityObject, ...]}` | 200 OK / 401 (without token) | 1.0.0 | **Verified** |
| `POST` | `/capabilities` | Required (`Bearer`) | `admin`, `operator`, `bhiv-admin` | `CapabilityRegisterRequest` | `Capability` | 200 OK / 403 (unauthorized) | 1.0.0 | **Verified** |
| `GET` | `/capabilities/{capability_id}` | Required (`Bearer`) | `ecosystem-reader`, `viewer`, `operator`, `admin` | Empty | `Capability` | 200 OK / 404 (not found) | 1.0.0 | **Verified** |
| `GET` | `/capabilities/{capability_id}/contract` | Required (`Bearer`) | `ecosystem-reader`, `viewer`, `operator`, `admin` | Empty | `CapabilityContract` | 200 OK / 404 (not found) | 1.0.0 | **Verified** |
| `GET` | `/capabilities/{capability_id}/versions` | Required (`Bearer`) | `ecosystem-reader`, `viewer`, `operator`, `admin` | Empty | `{"versions": [...]}` | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/access/request` | Required (`Bearer`) | D4 Entitlement (`AUTH_ENTITLED_APPS_<ACTOR>`) + capability roles | `{"application_id": string, "capability_id": string, "purpose": string}` | `{"request_id": string, "access_token": string, "authorized": true, ...}` | 200 OK / 403 (entitlement denied) | 1.0.0 | **Verified** |
| `GET` | `/access/{request_id}` | Required (`Bearer`) | Grant owner or `admin` | Empty | `AccessContractAudit` | 200 OK / 404 (not found) | 1.0.0 | **Verified** |
| `DELETE` | `/access/{request_id}` | Required (`Bearer`) | Grant owner or `admin` | Empty | `{"status": "REVOKED", "request_id": string}` | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/capabilities/{capability_id}/retrieve` | Required (`Bearer`) | Valid access token grant + actor binding | `{"application_id": string, "access_token": string, "query_params": {...}, "trace_id": string}` | `{"data": {...}, "contract_version": string, "provenance": {...}, "content_digest_sha256": string}` | 200 OK / 403 (unauthorized grant) | 1.0.0 | **Verified (Regression Passed)** |

---

## 5. TANTRA Sarathi Gated Endpoints

| HTTP Method | Endpoint | Authentication | Authorization | Request Schema | Response Schema | Observed HTTP Status | Version | Verification Status |
| :--- | :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: |
| `GET` | `/tantra/capabilities` | Required (`Bearer`) | TANTRA or ecosystem reader | Empty | `{"capabilities": [...]}` | 200 OK | 1.0.0 | **Verified** |
| `GET` | `/tantra/capabilities/{capability_id}` | Required (`Bearer`) | TANTRA or ecosystem reader | Empty | `Capability` | 200 OK | 1.0.0 | **Verified** |
| `GET` | `/tantra/capabilities/{capability_id}/contract` | Required (`Bearer`) | TANTRA or ecosystem reader | Empty | `CapabilityContract` | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/tantra/access/request` | Required (`Bearer`) | Valid actor entitlement | `CapabilityAccessRequest` | `AccessContract` | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/tantra/capabilities/{capability_id}/retrieve` | Required (`Bearer`) | Valid access grant | `CapabilityRetrieveRequest` | `CapabilityRetrieveResponse` | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/tantra/datasets/register` | Required (`Bearer`) | `admin`, `operator` | `DatasetPackageEnvelope` | `{"package_id": string, "status": "REGISTERED"}` | 200 OK | 1.0.0 | **Verified** |
| `GET` | `/tantra/packages/{package_id}/retrieval-readiness` | Required (`Bearer`) | Reader roles | Empty | `RetrievalReadinessResponse` | 200 OK | 1.0.0 | **Verified** |
| `GET` | `/tantra/packages/{package_id}/runtime` | Required (`Bearer`) | Reader roles | Empty | `PackageRuntimeLookup` | 200 OK | 1.0.0 | **Verified** |

---

## 6. Dataset Package Lifecycle & Certification Endpoints

| HTTP Method | Endpoint | Authentication | Authorization | Request Schema | Response Schema | Observed HTTP Status | Version | Verification Status |
| :--- | :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: |
| `POST` | `/packages/register` | Required (`Bearer`) | `operator`, `admin` | `DatasetPackageEnvelope` | `{"package_id": string, "status": "REGISTERED"}` | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/validate` | Required (`Bearer`) | `operator`, `admin`, certifier | `ValidationRequest` | `ValidationReport` (5-pillar metrics) | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/certify` | Required (`Bearer`) | `admin`, `certifier` | `CertificationRequest` | `{"dataset_id": string, "status": "CERTIFIED"}` | 200 OK | 1.0.0 | **Verified** |
| `GET` | `/status/{dataset_id}` | Required (`Bearer`) | Reader roles | Empty | `{"dataset_id": string, "status": string}` | 200 OK / 404 | 1.0.0 | **Verified** |
| `GET` | `/report/{dataset_id}` | Required (`Bearer`) | Reader roles | Empty | `CertificationReport` | 200 OK / 404 | 1.0.0 | **Verified** |
| `GET` | `/provenance/{package_id}` | Required (`Bearer`) | Reader roles | Empty | `ProvenanceEnvelope` | 200 OK | 1.0.0 | **Verified** |

---

## 7. Pravah Event Bus & Replay Endpoints

| HTTP Method | Endpoint | Authentication | Authorization | Request Schema | Response Schema | Observed HTTP Status | Version | Verification Status |
| :--- | :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: |
| `POST` | `/pravah/events` | Required (`Bearer`) | Event publisher roles | `PravahEvent` | `{"event_id": string, "sequence": int, "status": "COMMITTED"}` | 200 OK | 1.0.0 | **Verified** |
| `GET` | `/pravah/events/{event_id}` | Required (`Bearer`) | Reader roles | Empty | `PravahEvent` | 200 OK / 404 | 1.0.0 | **Verified** |
| `GET` | `/pravah/ledger` | Required (`Bearer`) | Auditor / reader | Query params (`entity_id`, `since`) | `{"entries": [...]}` | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/pravah/replay` | Required (`Bearer`) | `admin`, `operator` | `ReplayRequest` | `ReplayResult` | 200 OK | 1.0.0 | **Verified** |
| `POST` | `/pravah/verify-determinism` | Required (`Bearer`) | `admin` | `DeterminismCheckRequest` | `{"deterministic": true, "run_count": int}` | 200 OK | 1.0.0 | **Verified** |

---

## 8. Summary of API Verification

- All 206 routes compile and mount cleanly in FastAPI without unhandled dependencies.
- No parallel retrieval endpoint or shadow vector search routes were introduced.
- Capability discovery (`GET /capabilities`), access granting (`POST /access/request`), and governed retrieval (`POST /capabilities/{capability_id}/retrieve`) form the canonical integration seam for the CMO Agent.
