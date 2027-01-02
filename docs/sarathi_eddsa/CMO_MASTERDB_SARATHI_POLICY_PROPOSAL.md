# CMO–MasterDB Sarathi Policy Proposal

**Status:** All proposed CMO/Pravah/Tantra policies below remain **`confirmed: False`** (disabled in production).
**Only Confirmed Policy:** `masterdb.read@v1` (operation `masterdb:read`).

---

## 1. Proposed Caller Configuration Examples (NOT Registered / NOT Active)

### A. Time-Limited Verification Caller (First Authorization — Read-Only Check Only)
Registered under its own separate verification evaluator ID, with its own keys, `aud=masterdb`, and an explicit end date (production CMO must **not** run on this caller):

```json
{
  "<verification_evaluator_id>": {
    "enabled": true,
    "allowed_policies": ["masterdb.read@v1"],
    "allowed_operations": ["masterdb:read"],
    "scopes": ["masterdb:capabilities:read"]
  }
}
```

### B. Production Caller (`bhiv.cmo.agent.prod.v1` — Separate Later Registration)
Requires its own approval, own keys, proof of possession, direct 64-hex comparison, MasterDB policy confirmations, and Hemanth's caller authorization. Marked policies other than `masterdb.read@v1` remain **unconfirmed (`confirmed: False`)**:

```json
{
  "bhiv.cmo.agent.prod.v1": {
    "enabled": true,
    "roles": ["ecosystem-reader"],
    "scopes": [
      "masterdb:capabilities:read",
      "masterdb:cmo:read",
      "masterdb:cmo:write",
      "masterdb:pravah:write"
    ],
    "allowed_policies": [
      "masterdb.read@v1",
      "masterdb.tantra.access.request@v1",
      "masterdb.tantra.retrieve@v1",
      "masterdb.cmo.workflows.read@v1",
      "masterdb.cmo.workflows.write@v1",
      "masterdb.pravah.events.write@v1",
      "masterdb.pravah.ledger.read@v1"
    ],
    "allowed_operations": [
      "masterdb:read",
      "tantra:access:request",
      "tantra:retrieve",
      "cmo:workflows:read",
      "cmo:workflows:write",
      "pravah:events:write",
      "pravah:ledger:read"
    ],
    "allowed_topics": ["pravah.cmo.events"],
    "allowed_entity_types": ["task", "dataset"]
  }
}
```

---

## 2. Policy Confirmation & Override Behavior

| Policy Reference | Operation | Status | Bound Routes / Usage |
|---|---|---|---|
| `masterdb.read@v1` | `masterdb:read` | **CONFIRMED (`True`)** | `GET /tantra/capabilities/{id}`, `GET /tantra/capabilities/{id}/contract` |
| `masterdb.tantra.access.request@v1` | `tantra:access:request` | **UNCONFIRMED (`confirmed: False`)** | `POST /tantra/access/request` |
| `masterdb.tantra.retrieve@v1` | `tantra:retrieve` | **UNCONFIRMED (`confirmed: False`)** | `POST /tantra/capabilities/{id}/retrieve` |
| `masterdb.cmo.workflows.read@v1` | `cmo:workflows:read` | **PROPOSED (`confirmed: False`)** | `GET /cmo/workflows`, `GET /cmo/workflows/{request_id}` |
| `masterdb.cmo.workflows.write@v1` | `cmo:workflows:write` | **PROPOSED (`confirmed: False`)** | `POST /cmo/workflows`, `PATCH /cmo/workflows/{request_id}` |
| `masterdb.pravah.events.write@v1` | `pravah:events:write` | **PROPOSED (`confirmed: False`)** | `POST /pravah/events` (`allowed_topics`: `["pravah.cmo.events"]`, `allowed_entity_types`: `["task", "dataset"]`) |
| `masterdb.pravah.ledger.read@v1` | `pravah:ledger:read` | **PROPOSED (`confirmed: False`)** | `GET /pravah/ledger`, `GET /pravah/events/{id}`, `GET /pravah/state/{id}` (routes unauthenticated pending Kavy's decision) |

- `SarathiCallerRegistry.from_env()` (`auth/sarathi_registry.py`) ignores `AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES=true` when `ENVIRONMENT=production`. In non-production environments, setting it enables all **13** unconfirmed policies in `POLICY_OPERATION_MAP`.
