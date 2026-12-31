# CMO–MasterDB Sarathi EdDSA Implementation Report

**Repositories & Draft PRs (`REVIEW ONLY — DO NOT MERGE OR DEPLOY`):**
- **CMO (`BHIV-Engineering-Exchange/bhiv-cmo-agent`):** PR #8 (`feat/cmo-masterdb-sarathi-eddsa`)
- **MasterDB (`BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`):** PR #35 (`feat/cmo-sarathi-eddsa-integration`)
- **CMO Safeguard PR:** PR #9 (`chore/cmo-production-environment-safeguard`)

---

## 1. CMO Implementation (`bhiv-cmo-agent`)

- **Per-Request Sarathi EdDSA (`sarathi_token_provider.py`):**
  - Exported Contract v1.5 helpers (`compute_input_hash`, `compute_decision_hash`, `compute_decision_id`, `build_decision_signing_bytes`, `build_canonical_body_bytes`, `sign_enforce_request`, `build_signed_enforce_request`).
  - Removed `unsigned-local-test` placeholder; missing `decision_private_key`, `signing_private_key`, or `api_key` fails closed before network access.
  - Added sanitized Sarathi refusal logging (`status`, `error_code`, `trace_id`, `execution_id`, `nonce`, UTC `timestamp` — never logging tokens or API keys).
  - Production configuration (`config.py`) requires `https://` for `SARATHI_ENFORCE_URL` / `SARATHI_URL` and explicit `SARATHI_EVALUATOR_ID`, `SARATHI_ISSUER_ID`, and `SARATHI_DECISION_KEY_ID`.
  - Outbound `SarathiTokenProvider` runs with `verify_pinned_signature=False` by default in production and relies on MasterDB's authoritative EdDSA signature verification.
- **Capability Policy & `input_hash` Binding (`masterdb_client.py`):**
  - Capability reads (`GET /tantra/capabilities/{id}` and `GET /tantra/capabilities/{id}/contract`, lines `394` & `413`) use confirmed policy `masterdb.read@v1`.
  - Outbound calls bind `input_hash` to the actual HTTP `method`, `path`, and `body_sha256`.
- **Inbound Single-Pass Auth (`routes/masterdb.py`):**
  - Removed duplicate `Depends(resolve_tantra_identity)` from `POST /api/v1/masterdb/validate-records` so `_resolve_identity_with_policy` authenticates the inbound token once with active `jti` replay protection.

---

## 2. MasterDB Implementation (`bhiv-masterdb-ingestion-certification-service`)

- **Sarathi EdDSA Verifier (`auth/service.py`):**
  - `EdDSA` (`Ed25519`) only, pinned RFC 7638 `kid` list, `strict_aud: True`, required `exp`/`nbf`/`iat`/`jti`/`sub`/`sarathi:trace_id`/`sarathi:execution_id`, `sarathi:verdict == "ALLOW"`, atomic PostgreSQL replay store, and `decision_sub` logged in `ALLOW:VERIFIED_SARATHI_IDENTITY`.
  - Production mode rejects non-production issuer `https://sarathi.nonprod.invalid/authority` and known throwaway non-prod `kid`s.
- **Entitlement & Policy Enforcement (`api/cmo.py`, `api/pravah.py`, `auth/sarathi_registry.py`):**
  - `AUTH_ENTITLED_APPS_<EVALUATOR_ID>` (`capability_registry_service.py:160-198`) is the single authoritative `CMO_AGENT` entitlement source.
  - Service identities require explicit `AUTH_ALLOWED_TENANTS_<EVALUATOR_ID>` (`403` if unset).
  - Workflow `request_id` is validated in both body and path (`^[A-Za-z0-9._:/-]{1,128}$`).
  - `POST /pravah/events` (`api/pravah.py:78`) enforces fail-closed per-caller `allowed_topics` and `allowed_entity_types`.
