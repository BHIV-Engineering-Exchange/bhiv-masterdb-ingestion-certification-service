# CMO–MasterDB Sarathi Policy & Caller Proposal

**Proposed Service Evaluator ID:** `bhiv.cmo.agent.prod.v1`  
**Audience:** `masterdb`  
**Issuer:** `https://sarathi.bhiv.internal/authority`  
**Activation Status:** **UNCONFIRMED / DISABLED IN PRODUCTION (`confirmed: False`)** — requires MasterDB owner & Sarathi policy-owner confirmation before production activation.

---

## 1. Proposed Policy Reference Matrix Entries (`auth/sarathi_registry.py`)

| Policy Reference | Operation | Proposed Scope | Write? | `confirmed` Flag | Bound MasterDB Routes |
|---|---|---|---|---|---|
| `masterdb.cmo.workflows.read@v1` | `cmo:workflows:read` | `masterdb:cmo:read` | `False` | `False` | `GET /cmo/workflows`, `GET /cmo/workflows/{request_id}` |
| `masterdb.cmo.workflows.write@v1` | `cmo:workflows:write` | `masterdb:cmo:write` | `True` | `False` | `POST /cmo/workflows`, `PATCH /cmo/workflows/{request_id}` |
| `masterdb.pravah.events.write@v1` | `pravah:events:write` | `masterdb:pravah:write` | `True` | `False` | `POST /pravah/events` (via `require_pravah_event_writer`, no admin/operator role) |
| `masterdb.pravah.ledger.read@v1` | `pravah:ledger:read` | `masterdb:pravah:read` | `False` | `False` | `GET /pravah/ledger`, `GET /pravah/events/{event_id}`, `GET /pravah/state/{entity_id}` |
| `masterdb.capabilities.read@v1` *(existing)* | `capabilities:read` | `masterdb:capabilities:read` | `False` | `False` | `GET /tantra/capabilities/{id}`, `GET /tantra/capabilities/{id}/contract` |
| `masterdb.tantra.access.request@v1` *(existing)* | `tantra:access:request` | `masterdb:capabilities:read` | `True` | `False` | `POST /tantra/access/request` |
| `masterdb.tantra.retrieve@v1` *(existing)* | `tantra:retrieve` | `masterdb:capabilities:read` | `False` | `False` | `POST /tantra/capabilities/{id}/retrieve` |

---

## 2. Proposed Caller Registry Entry (`AUTH_SARATHI_CALLERS_JSON`)

```json
{
  "bhiv.cmo.agent.prod.v1": {
    "evaluator_id": "bhiv.cmo.agent.prod.v1",
    "enabled": true,
    "roles": ["ecosystem-reader"],
    "scopes": ["masterdb:capabilities:read", "masterdb:cmo:read", "masterdb:cmo:write", "masterdb:pravah:write"],
    "entitlements": ["CMO_AGENT", "TANTRA"],
    "allowed_policies": [
      "masterdb.cmo.workflows.read@v1",
      "masterdb.cmo.workflows.write@v1",
      "masterdb.pravah.events.write@v1",
      "masterdb.pravah.ledger.read@v1",
      "masterdb.capabilities.read@v1",
      "masterdb.tantra.access.request@v1",
      "masterdb.tantra.retrieve@v1"
    ],
    "allowed_operations": [
      "cmo:workflows:read",
      "cmo:workflows:write",
      "pravah:events:write",
      "pravah:ledger:read",
      "capabilities:read",
      "tantra:access:request",
      "tantra:retrieve"
    ]
  }
}
```

- **Least-Privilege Guarantee:** `roles` contains only `ecosystem-reader` (zero `admin`, `operator`, or `masterdb_admin` roles).
- **Tenant Mapping:** `AUTH_ALLOWED_TENANTS_BHIV_CMO_AGENT_PROD_V1=<approved-tenant-list>`.
