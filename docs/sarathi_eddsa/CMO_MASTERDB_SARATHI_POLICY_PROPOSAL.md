# CMO–MasterDB Sarathi Policy Proposal

**Status:** All four proposed policies remain **`confirmed: False`** (disabled in production).  
**Only Confirmed Policy:** `masterdb.read@v1` (operation `masterdb:read`).

---

## 1. Proposed Caller Entry (`bhiv.cmo.agent.prod.v1`)

| Policy Reference | Operation | Status | Bound Routes / Usage |
|---|---|---|---|
| `masterdb.read@v1` | `masterdb:read` | **CONFIRMED (`True`)** | `GET /tantra/capabilities/{id}`, `GET /tantra/capabilities/{id}/contract` |
| `masterdb.cmo.workflows.read@v1` | `cmo:workflows:read` | **PROPOSED (`confirmed: False`)** | `GET /cmo/workflows`, `GET /cmo/workflows/{request_id}` |
| `masterdb.cmo.workflows.write@v1` | `cmo:workflows:write` | **PROPOSED (`confirmed: False`)** | `POST /cmo/workflows`, `PATCH /cmo/workflows/{request_id}` |
| `masterdb.pravah.events.write@v1` | `pravah:events:write` | **PROPOSED (`confirmed: False`)** | `POST /pravah/events` |
| `masterdb.pravah.ledger.read@v1` | `pravah:ledger:read` | **PROPOSED (`confirmed: False`)** | `GET /pravah/ledger`, `GET /pravah/events/{id}`, `GET /pravah/state/{id}` |

---

## 2. Production Disable & Override Behavior

- `SarathiCallerRegistry.from_env()` (`auth/sarathi_registry.py`) ignores `AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES=true` whenever `ENVIRONMENT=production` (verified by `test_a5_production_from_env_ignores_allow_unconfirmed_and_accepts_masterdb_read`).
- In **non-production** environments, setting `AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES=true` enables all **13** unconfirmed policies in `POLICY_OPERATION_MAP`, not only the four listed above.
- **Pravah Event Write (`masterdb.pravah.events.write@v1`):** `api/pravah.py` enforces fail-closed per-caller `allowed_topics` and `allowed_entity_types` (`403` when unconfigured or outside allowlist), and binds `event.producer` to `identity.actor`.
- **Pravah Ledger Read (`masterdb.pravah.ledger.read@v1`):** Routes currently remain unauthenticated for backward compatibility pending Kavy's explicit authorization decision; policy remains `confirmed: False`.
- **CMO Workflows Read/Write:** Enforces single authoritative `AUTH_ENTITLED_APPS_<EVALUATOR_ID>=CMO_AGENT`, explicit `AUTH_ALLOWED_TENANTS_<EVALUATOR_ID>` for service identities (`403` if unset), `^[A-Za-z0-9._:/-]{1,128}$` `request_id` validation, `Idempotency-Key`, `If-Match` OCC, and case-insensitive single-use `sub` replay protection.
