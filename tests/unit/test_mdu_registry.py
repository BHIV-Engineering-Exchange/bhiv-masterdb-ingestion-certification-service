"""
T-GOV-002 — MDU Schema Manifest Registry Unit Tests
5-Tier Verification: Tier 1 (Unit Tests)
Tests: schema validation, freeze gate, determinism, negative cases
"""

import hashlib
import json
import pytest

from mdu.registry import (
    ContractFreezeGate,
    FieldDefinition,
    SchemaManifestEntry,
    SchemaStatus,
    SCHEMA_REGISTRY,
    freeze_gate,
    get_schema,
)


# ---------------------------------------------------------------------------
# TIER 1A: Schema Registry Structure
# ---------------------------------------------------------------------------

def test_registry_contains_all_three_schemas():
    assert "dataset_ingestion_v1" in SCHEMA_REGISTRY
    assert "package_promote_v1" in SCHEMA_REGISTRY
    assert "schema_manifest_entry_v1" in SCHEMA_REGISTRY


def test_all_schemas_are_frozen():
    for schema_id, entry in SCHEMA_REGISTRY.items():
        assert entry.status == SchemaStatus.FROZEN, (
            f"Schema '{schema_id}' must be FROZEN, got {entry.status}"
        )


def test_all_schemas_are_version_1_0():
    for schema_id, entry in SCHEMA_REGISTRY.items():
        assert entry.version == "1.0", (
            f"Schema '{schema_id}' must be version 1.0, got {entry.version}"
        )


def test_all_schemas_have_descriptions():
    for schema_id, entry in SCHEMA_REGISTRY.items():
        assert entry.description, f"Schema '{schema_id}' must have a description."


# ---------------------------------------------------------------------------
# TIER 1B: Contract Freeze Gate — Valid Payloads
# ---------------------------------------------------------------------------

def test_valid_dataset_ingestion_payload_passes():
    payload = {
        "dataset_id": "ds-001",
        "dataset_path": "/data/ds-001.csv",
        "actor": "aryan",
    }
    freeze_gate.validate("dataset_ingestion_v1", payload)


def test_valid_package_promote_payload_passes():
    payload = {
        "package_id": "pkg-001",
        "to_status": "CERTIFIED",
        "actor": "aryan",
    }
    freeze_gate.validate("package_promote_v1", payload)


def test_optional_fields_not_required():
    payload = {
        "dataset_id": "ds-002",
        "dataset_path": "/data/ds-002.csv",
        "actor": "aryan",
        # metadata_path is optional — omitted here
    }
    freeze_gate.validate("dataset_ingestion_v1", payload)


# ---------------------------------------------------------------------------
# TIER 1C: Negative Tests — Invalid Payloads
# ---------------------------------------------------------------------------

def test_missing_required_field_raises_value_error():
    payload = {
        "dataset_path": "/data/ds-001.csv",
        "actor": "aryan",
        # dataset_id missing
    }
    with pytest.raises(ValueError, match="SCHEMA_VIOLATION"):
        freeze_gate.validate("dataset_ingestion_v1", payload)


def test_missing_actor_raises_value_error():
    payload = {
        "dataset_id": "ds-001",
        "dataset_path": "/data/ds-001.csv",
        # actor missing
    }
    with pytest.raises(ValueError, match="SCHEMA_VIOLATION"):
        freeze_gate.validate("dataset_ingestion_v1", payload)


def test_unknown_schema_raises_key_error():
    with pytest.raises(KeyError):
        freeze_gate.validate("nonexistent_schema_v1", {"foo": "bar"})


def test_deprecated_schema_raises_value_error():
    deprecated_entry = SchemaManifestEntry(
        schema_id="deprecated_test_v1",
        version="1.0",
        status=SchemaStatus.DEPRECATED,
        description="Deprecated test schema.",
        fields={"field_a": FieldDefinition(type="string", required=True)},
    )
    test_gate = ContractFreezeGate(
        registry={"deprecated_test_v1": deprecated_entry}
    )
    with pytest.raises(ValueError, match="DEPRECATED"):
        test_gate.validate("deprecated_test_v1", {"field_a": "value"})


def test_empty_payload_raises_for_required_fields():
    with pytest.raises(ValueError, match="SCHEMA_VIOLATION"):
        freeze_gate.validate("dataset_ingestion_v1", {})


# ---------------------------------------------------------------------------
# TIER 1D: Determinism — SHA-256 Registry Hash
# ---------------------------------------------------------------------------

def test_registry_hash_is_deterministic():
    hash1 = freeze_gate.compute_registry_hash()
    hash2 = freeze_gate.compute_registry_hash()
    assert hash1 == hash2


def test_registry_hash_is_valid_sha256():
    registry_hash = freeze_gate.compute_registry_hash()
    assert len(registry_hash) == 64
    assert all(c in "0123456789abcdef" for c in registry_hash)


def test_schema_entry_hash_is_deterministic():
    entry = SCHEMA_REGISTRY["dataset_ingestion_v1"]
    hash1 = entry.compute_hash()
    hash2 = entry.compute_hash()
    assert hash1 == hash2


def test_50_run_determinism():
    hashes = {freeze_gate.compute_registry_hash() for _ in range(50)}
    assert len(hashes) == 1, "Registry hash must be identical across 50 runs."


# ---------------------------------------------------------------------------
# TIER 1E: Static Registry Integrity
# ---------------------------------------------------------------------------

def test_get_schema_returns_correct_entry():
    entry = get_schema("dataset_ingestion_v1")
    assert entry.schema_id == "dataset_ingestion_v1"
    assert entry.version == "1.0"


def test_list_schemas_returns_all_three():
    schemas = freeze_gate.list_schemas()
    assert len(schemas) == 3
    assert "dataset_ingestion_v1" in schemas
    assert "package_promote_v1" in schemas
    assert "schema_manifest_entry_v1" in schemas


def test_registry_cannot_be_modified_at_runtime():
    original_count = len(SCHEMA_REGISTRY)
    try:
        SCHEMA_REGISTRY["injected_schema"] = SchemaManifestEntry(
            schema_id="injected_schema",
            version="1.0",
            status=SchemaStatus.FROZEN,
            description="Injected — forbidden.",
            fields={},
        )
        # If injection succeeded, force fail
        assert len(SCHEMA_REGISTRY) == original_count, (
            "DYNAMIC INJECTION DETECTED — forbidden pattern violated."
        )
    except (TypeError, AttributeError):
        pass  # Immutable registry — correct behaviour

