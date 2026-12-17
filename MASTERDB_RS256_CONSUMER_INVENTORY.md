# MasterDB RS256 Consumer Inventory (Milestone M2)

**Date:** 2026-12-17  
**Scope:** Audit of accessible repositories in `C:\Users\Microsoft\.gemini\antigravity\scratch` and MasterDB documentation/code for RS256 (`tantra-sarathi`, `masterdb`, `ecosystem-reader`, `/auth/token`) consumers.

---

## 1. Audited & Identified Consumers

| Consumer / Repository | Evidence Location | Issuance & Reuse Behavior | Roles / Identity | Target Endpoints & Operations | Affected by Single-Use RS256 JTI Replay? | Migration Owner & Requirement |
|---|---|---|---|---|---|---|
| **CMO Agent (`bhiv-cmo-agent-v111`, `bhiv-cmo-agent`, `bhiv-cmo-agent-hariom-remediation`)** | `src/evidence_rag/api/masterdb_client.py` (`MasterDBPersistenceAdapter`) | Requests short-lived token from `POST /auth/token` and **caches `self._cached_service_token`** (`line 154`) OR reuses static `api_settings.masterdb_bearer_token` (`line 173`) across outbound HTTP calls | Application/service actor (`cap-cmo-marketing-intelligence`); also targets privileged `POST /pravah/...` routes (`require_admin_operator`) | Capability access, Pravah sync (`POST /pravah/pravah/events`, `/pravah/pipeline/execute`), dataset reads/writes | **YES (CRITICAL):** Reusing `_cached_service_token` or static bearer token across 2+ requests triggers `401 DENY:REPLAY`; privileged `POST /pravah/*` calls will also be blocked for RS256 privileged roles in production | **CMO Agent Owner / Hariom:** Eliminate `_cached_service_token`/static token reuse, audit `POST /pravah/*` dependencies, and migrate to per-request Sarathi EdDSA tokens |
| **MasterDB In-Repo Integration Contract** | `tests/test_vajra_tantra_rs256_integration.py`, `auth/service.py` | Per-request RS256 (`iss=tantra-sarathi`, `aud=masterdb`, `sub=tantra-sarathi-reader`, unique `jti`, `exp`) | `ecosystem-reader` + `AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER=TANTRA` | `GET /tantra/capabilities`, capability access reads | **No** when unique `jti` per request; **Yes** if caller caches JWTs | **MasterDB / Kavy:** Keep RS256 dual-stack (`JWT_ALGORITHM=RS256,EdDSA`) until M1–M6 complete |
| **TANTRA Core** | Hemanth audit findings (`REPLY_TO_HARIOM_FINAL_SIGNOFF_24d3ee5.md`); **production-version confirmation pending from Ranjit** | Uses `tantra-sarathi` RS256 contract; must confirm token reuse vs per-request minting on live production version | `tantra-sarathi-reader` / `ecosystem-reader` | `GET /tantra/capabilities`, `POST /tantra/access/request` | **Potentially YES** if production version caches RS256 JWTs | **Ranjit / Kavy / TANTRA Core Owner:** Confirm production version, verify no JWT caching, and register Sarathi EdDSA caller (`aud=masterdb`) |
| **TANTRA Execution** | Hemanth audit findings (`REPLY_TO_HARIOM_FINAL_SIGNOFF_24d3ee5.md`); **production-version confirmation pending from Ranjit** | Consumes capability/dataset tokens; production version pending confirmation | Expected `ecosystem-reader` or execution caller | Capability retrieval / read operations | **Potentially YES** if caching JWTs | **Ranjit / Kavy / TANTRA Execution Owner:** Confirm production version, register Sarathi EdDSA caller & migrate off RS256 |
| **Python MasterDB Helper** | Hemanth audit findings (`REPLY_TO_HARIOM_FINAL_SIGNOFF_24d3ee5.md`); **production-version confirmation pending from Ranjit** | Shared Python client helper; production version and token caching behavior pending confirmation | Service/consumer caller | MasterDB API calls | **Potentially YES** if caching JWTs | **Ranjit / Consumer Repo Owner:** Confirm production version, eliminate token caching, & migrate to Sarathi v1.5 client |
| **VAJRA Core / Relay-Chain (`bhiv-VAJRA_Blockchain`)** | Audited `bhiv-VAJRA_Blockchain` (`*.py`, `*.rs`, `*.ts`) | **0** direct MasterDB / `tantra-sarathi` HTTP client references found in `bhiv-VAJRA_Blockchain` | End-user Pravesh SSO (`X-Pravesh-Token`) + VAJRA JWTs | `/vajra/*`, `/wallet/api/*` | **External VAJRA callers** (if any) must be confirmed by VAJRA owner | **VAJRA Owner:** Confirm no off-repo relay-chain script caches RS256 JWTs |

---

## 2. Summary of Actionable Findings

1. **Confirmed Token-Reuse Consumer (`bhiv-cmo-agent-v111`):** `MasterDBPersistenceAdapter` caches `self._cached_service_token` and supports static `masterdb_bearer_token`; both patterns break under single-use JTI replay protection and must migrate to per-request Sarathi EdDSA tokens before Stage 2 RS256 retirement.
2. **External Repository Visibility Gap:** TANTRA Core, TANTRA Execution, and any external Python MasterDB helper repositories are not present in this local workspace and require owner-led audit under Milestone M2 before M7 retirement.
