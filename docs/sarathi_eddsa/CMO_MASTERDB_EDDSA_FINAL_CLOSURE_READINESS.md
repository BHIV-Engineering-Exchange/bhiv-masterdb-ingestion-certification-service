# CMO–MasterDB Sarathi EdDSA Final Closure Readiness

**Status:** `REVIEW ONLY — DO NOT MERGE OR DEPLOY`

---

## 1. Review & Verification Summary

- **CMO PR #8 (`feat/cmo-masterdb-sarathi-eddsa`):** Implements per-request Sarathi EdDSA v1.5 token acquisition, `masterdb.read@v1` capability reads, `input_hash` method/path/body binding (including `PATCH`), HTTPS `SARATHI_ENFORCE_URL` enforcement inside the provider, `error`-first refusal logging, and single-pass `POST /api/v1/masterdb/validate-records` authentication.
- **MasterDB PR #35 (`feat/cmo-sarathi-eddsa-integration`):** Implements Sarathi EdDSA v1.5 verification (requiring `sarathi:trace_id` and `sarathi:execution_id`), single `AUTH_ENTITLED_APPS_<ID>` entitlement enforcement, raw `request_id` validation, fail-closed Pravah topic/entity-type restrictions, and production policy/issuer/key isolation.
- **Local PG16 E2E Note:** Isolated Docker PostgreSQL 16 E2E ran locally against a **local stand-in for Sarathi**; its harness is not committed in either repository and is out of scope for live Sarathi compatibility review.

---

## 2. Ordered Production Cutover Dependencies & Merge Blockers

CMO PR #8 **must not be merged** while its required production caller, write/retrieval policies, MasterDB PR #35 deployment, and `SARATHI_*` configuration are unavailable (otherwise every `save_record` / `record_decision` raises `MasterDBPersistenceError`).

1. **Hemanth's Section A Code-Level Sign-Off** on PR #8 and PR #35.
2. **GitHub `production` Environment Protection (Repo/Org Admin First) & Kavy's Approvals:** Configure `production` environment `required_reviewers`, `prevent_self_review: true`, `can_admins_bypass: false`, and `protected_branches: true` in both repos; merge CMO Safeguard PR #9 before PR #8.
3. **Step 1 Caller Registration — Time-Limited Read-Only Verification Caller (First):**
   - Separate verification caller with its own keys, `aud=masterdb`, `masterdb.read@v1` only, `scopes: ["masterdb:capabilities:read"]`, and an explicit end date (read-only check only; production CMO must not run on it).
4. **Step 2 Caller Registration — Separate Production Caller (Later):**
   - Separate approval, own keys, proof of possession, and **direct authenticated 64-hex comparison** of both public keys and the API-key SHA-256 between the key owner and Hemanth before deployment.
   - Sarathi's token key (`kid: 34c9360e7c217c451550d82a78a2321fbe219e4e8ca7abedbabd64428ec4b164`, `x: -n20blueFa_FLURCtxozlATby0PqafpgQy7b4cR-V8I`) was already delivered and does not change at registration.
5. **Policy Confirmation, Hemanth's Caller Authorization & MasterDB/CMO Cutover:**
   - MasterDB confirms `masterdb.cmo.workflows.read@v1`, `masterdb.cmo.workflows.write@v1`, `masterdb.pravah.events.write@v1`, `masterdb.tantra.access.request@v1`, and `masterdb.tantra.retrieve@v1` (and Kavy decides on `masterdb.pravah.ledger.read@v1` route auth); Hemanth authorizes the production caller (`bhiv.cmo.agent.prod.v1`) for those confirmed policies using the complete caller entry in `CMO_MASTERDB_SARATHI_POLICY_PROPOSAL.md` (`allowed_topics: ["pravah.cmo.events"]`, `allowed_entity_types: ["task", "dataset"]`); deploy MasterDB PR #35 with `AUTH_SARATHI_PINNED_KEYS`, shared PostgreSQL replay store, `AUTH_ENTITLED_APPS_<ID>=CMO_AGENT`, and explicit `AUTH_ALLOWED_TENANTS_<ID>`, then configure `ENVIRONMENT=production` and `SARATHI_*` on CMO.
