# Repository Baseline: MASTERDB Platform & Integration Audit

**Document Identifier:** `EVID-MASTERDB-REPO-BASELINE-001`  
**Audit Date:** 2026-11-17T12:15:00+05:30  
**Lead Auditor:** Kavy (Senior Backend Engineer, MASTERDB Platform & Integration Lead)  
**Governing Assignment:** BHIV / BHQ CMO Agent Corrected EOD Assignment (6 November 2026) / Technical Execution Assignment v2 (10 November 2026)  
**Product Owner:** Pratik Bhuvad  
**Delivery Control:** Nupur (PMC)  

---

## 1. Primary Repository Identification

| Parameter | Observed Technical Value |
| :--- | :--- |
| **Repository Name** | `masterdb-ingestion-certification-service` |
| **Workspace Root** | `C:\Users\desktop\Desktop\masterdb-ingestion-certification-service` |
| **Remote URL (`origin`)** | `https://github.com/Kavychangela/masterdb-ingestion-certification-service.git` |
| **Current Branch** | `main` |
| **Head Commit Hash** | `284ef75e81ab13573238da79b6fbe1cd974ad8bf` |
| **Commit Message** | `bcaes registry changes` (Author: Kavychangela, Date: 2026-11-17 11:07:02 +0530) |
| **Working Tree State** | Clean at audit initiation; 2 targeted integration fixes applied during audit |
| **Upstream Status** | Up to date with `origin/main` |
| **Local Available Branches**| `main` (active), `kavy-changela` |

---

## 2. CMO Agent Repository & Workspace Relationship

| Workspace Dimension | Observation & Audit Finding | Status |
| :--- | :--- | :---: |
| **CMO Agent Repository Clone** | No isolated standalone Git clone named `cmo-agent` was found on the local filesystem. Controlled assignment specifications (`BHIV_CMO_Technical_Execution_Assignment_v2_10Nov2026.pdf` and `CMO_Agent_Corrected_EOD_Task_2026-11-06.pdf`) confirm that CMO Agent operates as a domain capability inside the Shared CXO Suite / BIQOS architecture. | **VERIFIED** |
| **CMO Data & Contract Fixtures** | Complete CMO Marketing Intelligence data fixtures, JSON schemas, metadata manifests, and validation engines are canonically housed directly inside this repository under `datasets/cmo/` and `services/cmo_data_validation_service.py`. | **VERIFIED** |
| **Capability Store Binding** | Governed capability descriptor `cap-cmo-marketing-intelligence.json` is registered in `capability_store/` and served via `CapabilityRegistryService`. | **VERIFIED** |
| **Parallel Retrieval Stores** | Inspected repository for unauthorized parallel stores. No shadow vector DB or duplicate retrieval store created. All CMO retrieval flows route through the canonical `CapabilityRegistryService` and `DatasetRetrievalService`. | **VERIFIED (COMPLIANT)** |

---

## 3. Project Architecture & Subsystems

MASTERDB functions as the central governed data and certification platform (Layer 5/6 Knowledge Layer participant in BIQOS/BHIV).

```
masterdb-ingestion-certification-service/
├── api/                           # Domain API routes & Pravah integration
│   ├── pravah.py                  # Pravah event bus endpoints & replay hooks
│   └── production.py              # Production health & verification endpoints
├── auth/                          # Authentication & security subsystem
│   ├── dependencies.py            # FastAPI security dependencies (get_identity, require_admin_operator)
│   ├── models.py                  # AuthIdentity, role constants, permission models
│   └── service.py                 # AuthService: RS256/HS256 JWT decoding, claim verification, audit logging
├── bcaes_registry/                # BCAES Architectural Convergence & Registry Store
│   ├── migration.py               # Data migration scripts
│   └── store.py                   # Persistent registry store
├── capability_store/              # Governed ecosystem capability definitions
│   ├── cap-cmo-marketing-intelligence.json # CMO Agent marketing intelligence contract
│   ├── access_grants/             # Disk-backed access token grants
│   └── versions/                  # Capability version history
├── datasets/                      # Canonical dataset stores & schemas
│   ├── cmo/                       # CMO Marketing Intelligence dataset package
│   │   ├── cmo_marketing_intelligence.schema.json # JSON Schema (Draft 2020-12)
│   │   ├── cmo_marketing_sample_valid.json        # Clean synthetic campaign telemetry
│   │   ├── cmo_marketing_sample_valid.csv         # Tabular export
│   │   ├── cmo_metadata.json                      # Dataset provenance & SLA metadata
│   │   └── fixtures/                              # Five-pillar defect test fixtures
├── evidence_packet/               # Verification artifacts, audit reports, and test logs
├── services/                      # Platform business logic services
│   ├── capability_registry_service.py # Capability registration, discovery, access & retrieval
│   ├── cmo_data_validation_service.py # Five-pillar validation engine (Hariom Upadhyay)
│   ├── crypto_audit_emitter.py    # SHA-256 tamper-evident audit logging
│   ├── dataset_retrieval_service.py   # Dataset retrieval & readiness gate
│   ├── package_registry_service.py    # Package lifecycle governance
│   └── tantra_interface_service.py    # TANTRA runtime interface bridge
├── tests/                         # Pytest test suite (960 collected tests)
│   ├── test_authentication_security.py # JWT, RBAC, algorithm rejection tests
│   ├── test_capability_retrieval.py   # Governed data retrieval tests
│   ├── test_cmo_data_validation.py    # CMO five-pillar validation & HTTP retrieval tests
│   └── conftest.py                    # Session fixtures & security mock boundaries
├── main.py                        # FastAPI entry point (206 routes registered)
└── openapi.json                   # Machine-readable OpenAPI 3.1.0 contract
```

---

## 4. Backend Entry Point & Runtime Configuration

- **Entry Point:** `main.py` defines `app = FastAPI(title="MASTERDB Ingestion & Certification Service", version="1.3.0")`.
- **Server Execution:** `uvicorn main.py:app --host 0.0.0.0 --port 8000`.
- **Environment Configuration:** Loaded from `.env` and system environment variables.
  - `AUTH_JWT_SECRET`: Configured in local `.env` (32-byte hex secret).
  - `ENVIRONMENT`: Set to `production` or `test`/`development`. In production mode, local token issuance is disabled, and asymmetric RS256 token verification is strictly enforced.
  - `MDU_BASE_URL`: `https://parakosha.blackholeinfiverse.com` (Verified live, HTTP 200).
  - `MASTERDB_STORAGE_DIR`: `/tmp/masterdb`.
  - `RATE_LIMIT_MAX_REQUESTS`: 120 requests per 60 seconds.

---

## 5. Audit Inspection Findings Summary

1. **Bug Identified & Remediated:** In `services/capability_registry_service.py` (line 1639), `Path` was invoked without `from pathlib import Path` being imported, causing runtime `NameError` during CMO capability retrieval. This was fixed and verified.
2. **Entitlement Gate Confirmed:** D4 Entitlement check in `CapabilityRegistryService` enforces that actor `cmo-agent` must be explicitly authorized to represent application `CMO_AGENT` via `AUTH_ENTITLED_APPS_CMO_AGENT` or service injection.
3. **Regression Test Added:** Added `test_cmo_capability_http_retrieval_endpoint_regression` to `tests/test_cmo_data_validation.py` to ensure HTTP retrieval through FastAPI TestClient remains permanently protected and tested.
