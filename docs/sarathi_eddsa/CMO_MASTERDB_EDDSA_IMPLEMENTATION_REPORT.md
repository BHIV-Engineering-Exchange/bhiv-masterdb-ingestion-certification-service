# CMO–MasterDB Sarathi EdDSA Implementation Report

**Repositories & Draft PRs (`REVIEW ONLY — DO NOT MERGE OR DEPLOY`):**
- **CMO (`BHIV-Engineering-Exchange/bhiv-cmo-agent`):** PR #8 (`feat/cmo-masterdb-sarathi-eddsa`, reviewed baseline head `ab0d2ba264bebcf6677ec09698a59a1544a1f443`; local test-only update tested prior to final docs-only commit)
- **MasterDB (`BHIV-Engineering-Exchange/bhiv-masterdb-ingestion-certification-service`):** PR #35 (`feat/cmo-sarathi-eddsa-integration`, reviewed baseline head `6195f8a864c213e57fc710c0f95eb4d00da4d234`; local test-only update tested prior to final docs-only commit)
- **CMO Safeguard PR:** PR #9 (`chore/cmo-production-environment-safeguard`, head `7c4949c490873708347e0e42a4f7e7797e9a2534`)

---

## 1. CMO Implementation (`bhiv-cmo-agent`)

- **Per-Request Sarathi EdDSA (`src/evidence_rag/api/sarathi_token_provider.py`):**
  - Exported Contract v1.5 helpers (`compute_input_hash`, `compute_decision_hash`, `compute_decision_id`, `build_decision_signing_bytes`, `build_canonical_body_bytes`, `sign_enforce_request`, `build_signed_enforce_request`).
  - Removed `unsigned-local-test` placeholder; missing `decision_private_key`, `signing_private_key`, or `api_key` fails closed before network access.
  - Enforces `https://` for `SARATHI_ENFORCE_URL` / `SARATHI_URL` inside `acquire_token` in production before any credential transmission, and `validate_runtime_configuration` (`config.py`) requires explicit `SARATHI_EVALUATOR_ID`, `SARATHI_ISSUER_ID`, and `SARATHI_DECISION_KEY_ID` env vars in production.
  - Refusal logging reads Sarathi's `error` field first (falling back to `error_code`, `code`, `detail`) and logs `status`, `error_code`, `trace_id`, `execution_id`, `nonce`, and UTC `timestamp` (never tokens or API keys).
  - Outbound `SarathiTokenProvider` runs with `verify_pinned_signature=False` by default in production and relies on MasterDB's authoritative EdDSA verification.
- **Capability Policy & `input_hash` Binding (`src/evidence_rag/api/masterdb_client.py`):**
  - Capability reads (`GET /tantra/capabilities/{id}` and `GET /tantra/capabilities/{id}/contract`, lines `398` & `417`) use confirmed policy `masterdb.read@v1`.
  - Outbound calls (including `PATCH` in `update_remote_workflow`) bind `input_hash` to `method`, `path`, and canonical sorted-key `body_sha256` (`json.dumps(json_body, separators=(",", ":"), sort_keys=True, default=str)`). Sarathi does not recompute `input_hash`.
- **Inbound Single-Pass Auth (`src/evidence_rag/api/routes/masterdb.py`):**
  - `POST /api/v1/masterdb/validate-records` uses `_require_bearer_header` (401 before body validation without consuming `jti`) and `_resolve_identity_with_policy` once with active replay protection.

---

## 2. MasterDB Implementation (`bhiv-masterdb-ingestion-certification-service`)

- **Sarathi EdDSA Verifier (`auth/service.py`):**
  - `EdDSA` (`Ed25519`) only, pinned RFC 7638 `kid` list, `strict_aud: True`, required `exp`/`nbf`/`iat`/`jti`/`sub`/`sarathi:trace_id`/`sarathi:execution_id`, `sarathi:verdict == "ALLOW"`, atomic PostgreSQL replay store, and `decision_sub` logged in `ALLOW:VERIFIED_SARATHI_IDENTITY`.
  - Production mode rejects exact non-production issuer `https://sarathi.nonprod.invalid/authority` and official non-prod throwaway kid `619dc8d117f5b6ceb94dd92594e17cb613e0f2a505bde77b53e0f5ca47c6f47c`.
- **Entitlement & Policy Enforcement (`api/cmo.py`, `api/pravah.py`, `auth/sarathi_registry.py`):**
  - `AUTH_ENTITLED_APPS_<EVALUATOR_ID>` (`services/capability_registry_service.py:160-198`) is the single authoritative `CMO_AGENT` entitlement source.
  - Service identities require explicit `AUTH_ALLOWED_TENANTS_<EVALUATOR_ID>` (`403` if unset).
  - Workflow `request_id` is validated in body and path (`^[A-Za-z0-9._:/-]{1,128}$`). **CMO Proposal ID Compatibility Note for Kavy:** `ProposalEvaluateRequest` (`src/evidence_rag/api/schemas.py:84-85`) and `CampaignPlanCreateRequest` (`src/evidence_rag/api/cmo_ops_schemas.py:27`) in CMO impose no regex restriction on `proposal_id`/`request_id`, so IDs containing whitespace or characters outside `^[A-Za-z0-9._:/-]{1,128}$` are accepted by CMO and would receive `422` if forwarded to MasterDB `/cmo/workflows` (CMO behavior left unchanged pending separate authorization). Similarly, any pre-existing MasterDB record outside `^[A-Za-z0-9._:/-]{1,128}$` would receive `422` on `GET`/`PATCH`.
  - `POST /pravah/events` (`api/pravah.py:79-94`) enforces fail-closed per-caller `allowed_topics` and `allowed_entity_types` (`403` when unset or disallowed), after binding `event.producer` to `identity.actor` (`api/pravah.py:78`).
