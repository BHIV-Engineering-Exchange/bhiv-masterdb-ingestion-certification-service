# ADR-T-GOV-002: MDU Schema Manifest & Contract Freeze Gate

**Task ID:** T-GOV-002  
**Author:** Aryan Sawant  
**Date:** 2026-11-28  
**Status:** ACCEPTED  

---

## Context

The Master Data Unit (MDU) previously had no enforced schema registry. Schemas could be injected dynamically at runtime, creating non-deterministic validation behaviour, security gaps, and no audit trail for schema changes. This ADR formalises the architectural decision to introduce a Static Schema Registry and Contract Freeze Gate.

## Decision

1. **Static Schema Registry** — All schemas are declared at module load time in `mdu/registry.py`. No schema may be added, removed, or modified at runtime. The registry is wrapped in `types.MappingProxyType` to enforce immutability.

2. **Contract Freeze Gate** — All inbound and outbound payloads must be validated against a registered, FROZEN schema before processing. DEPRECATED schemas are rejected at the gate.

3. **Forbidden Pattern** — `dynamic_schema_injection` is strictly prohibited. No API endpoint, background task, or test fixture may mutate the registry at runtime.

4. **Schema Versioning** — All schemas are pinned at `v1.0`. Major version bumps require a new ADR.

5. **Deterministic Hashing** — The registry exposes a `compute_registry_hash()` method returning a SHA-256 hash of the entire registry state, used for 50-run determinism verification.

## Schemas Registered (v1.0)

| Schema ID | Description |
|---|---|
| `dataset_ingestion_v1` | Inbound payload for dataset ingestion into MDU pipeline |
| `package_promote_v1` | Contract for promoting a package through MDU state machine |
| `schema_manifest_entry_v1` | Self-describing entry for each schema in the registry |

## Consequences

- Zero dynamic schema injection risk
- All payloads validated against frozen contracts before processing
- Registry hash is deterministic across 50+ consecutive runs
- Extending schemas requires a code change and ADR update — intentional friction to prevent schema drift

## Files

- `schema_manifest.json` — JSON representation of all registered schemas
- `mdu/registry.py` — Python static registry and ContractFreezeGate
- `contracts/schemas.py` — Pydantic interface contracts for all MDU payloads
- `tests/unit/test_mdu_registry.py` — 19-test unit verification suite

