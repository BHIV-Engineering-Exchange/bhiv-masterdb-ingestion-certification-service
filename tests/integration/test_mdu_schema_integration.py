"""
T-GOV-002 — MDU Schema Manifest Integration Tests
5-Tier Verification: Tier 2 (Integration) + Tier 3 (Negative)
Tests: contracts + registry wired together, negative payloads,
       backward compatibility, error boundaries
"""

import pytest
from pydantic import ValidationError

from contracts.schemas import (
    DatasetIngestionContract,
    PackagePromoteContract,
    PackageStatus,
    ValidationResult,
    RegistryHashResponse,
)
from mdu.registry import (
    ContractFreezeGate,
    SCHEMA_REGISTRY,
    SchemaStatus,
    freeze_gate,
)


# ---------------------------------------------------------------------------
# TIER 2A: Contracts + Registry Integration
# ---------------------------------------------------------------------------

def test_dataset_ingestion_contract_validates_against_registry():
    """Pydantic contract and registry freeze gate both accept the same payload."""
    payload_dict = {
        "dataset_id": "ds-integration-001",
        "dataset_path": "/data/ds-001.csv",
        "actor": "aryan",
    }
    # Pydantic contract validates
    contract = DatasetIngestionContract(**payload_dict)
    assert contract.dataset_id == "ds-integration-001"

    # Registry freeze gate validates same payload
    freeze_gate.validate("dataset_ingestion_v1", payload_dict)


def test_package_promote_contract_validates_against_registry():
    payload_dict = {
        "package_id": "pkg-integration-001",
        "to_status": "CERTIFIED",
        "actor": "aryan",
    }
    contract = PackagePromoteContract(**payload_dict)
    assert contract.to_status == PackageStatus.CERTIFIED

    freeze_gate.validate("package_promote_v1", payload_dict)


def test_registry_hash_matches_schema_count():
    """Registry hash response reflects correct schema count."""
    schemas = freeze_gate.list_schemas()
    registry_hash = freeze_gate.compute_registry_hash()

    response = RegistryHashResponse(
        registry_hash=registry_hash,
        schema_count=len(schemas),
    )
    assert response.schema_count == 3
    assert len(response.registry_hash) == 64


def test_validation_result_wraps_freeze_gate_outcome_success():
    payload = {
        "dataset_id": "ds-001",
        "dataset_path": "/data/ds.csv",
        "actor": "aryan",
    }
    try:
        freeze_gate.validate("dataset_ingestion_v1", payload)
        result = ValidationResult(schema_id="dataset_ingestion_v1", valid=True)
    except ValueError as e:
        result = ValidationResult(
            schema_id="dataset_ingestion_v1", valid=False, error=str(e)
        )
    assert result.valid is True
    assert result.error is None


def test_validation_result_wraps_freeze_gate_outcome_failure():
    payload = {"dataset_path": "/data/ds.csv"}  # missing dataset_id and actor
    try:
        freeze_gate.validate("dataset_ingestion_v1", payload)
        result = ValidationResult(schema_id="dataset_ingestion_v1", valid=True)
    except ValueError as e:
        result = ValidationResult(
            schema_id="dataset_ingestion_v1", valid=False, error=str(e)
        )
    assert result.valid is False
    assert result.error is not None


# ---------------------------------------------------------------------------
# TIER 2B: Backward Compatibility
# Legacy payloads with extra unknown fields must still validate
# ---------------------------------------------------------------------------

def test_legacy_payload_with_extra_fields_passes_freeze_gate():
    """
    Backward compatibility: extra fields in payload don't break validation.
    The freeze gate checks only required fields — extra keys are ignored.
    """
    legacy_payload = {
        "dataset_id": "ds-legacy-001",
        "dataset_path": "/data/legacy.csv",
        "actor": "legacy-system",
        "legacy_field": "some_old_value",
        "deprecated_flag": True,
    }
    freeze_gate.validate("dataset_ingestion_v1", legacy_payload)


def test_legacy_payload_missing_optional_field_passes():
    payload = {
        "dataset_id": "ds-legacy-002",
        "dataset_path": "/data/legacy2.csv",
        "actor": "legacy-system",
        # metadata_path intentionally absent
    }
    freeze_gate.validate("dataset_ingestion_v1", payload)


def test_all_registered_schemas_have_a_matching_registry_entry():
    """Every schema in SCHEMA_REGISTRY is accessible via freeze_gate."""
    for schema_id in SCHEMA_REGISTRY:
        entry = freeze_gate.get_schema(schema_id)
        assert entry.schema_id == schema_id
        assert entry.status == SchemaStatus.FROZEN


# ---------------------------------------------------------------------------
# TIER 3: Negative Tests — Malformed Payloads & Error Boundaries
# ---------------------------------------------------------------------------

def test_completely_empty_payload_raises():
    with pytest.raises(ValueError, match="SCHEMA_VIOLATION"):
        freeze_gate.validate("dataset_ingestion_v1", {})


def test_none_values_for_required_fields_raises():
    payload = {
        "dataset_id": None,
        "dataset_path": "/data/ds.csv",
        "actor": "aryan",
    }
    # None is present as key but not a valid string value
    # freeze gate checks presence only — Pydantic handles type
    with pytest.raises(ValidationError):
        DatasetIngestionContract(**payload)


def test_wrong_type_for_status_raises_pydantic_error():
    with pytest.raises(ValidationError):
        PackagePromoteContract(
            package_id="pkg-001",
            to_status=99999,  # integer instead of enum
            actor="aryan",
        )


def test_unknown_schema_id_raises_key_error():
    with pytest.raises(KeyError):
        freeze_gate.validate("totally_fake_schema_v9", {"foo": "bar"})


def test_deprecated_schema_blocked_at_gate():
    from mdu.registry import SchemaManifestEntry, FieldDefinition
    deprecated = SchemaManifestEntry(
        schema_id="old_schema_v1",
        version="1.0",
        status=SchemaStatus.DEPRECATED,
        description="Old deprecated schema.",
        fields={"field_a": FieldDefinition(type="string", required=True)},
    )
    test_gate = ContractFreezeGate(registry={"old_schema_v1": deprecated})
    with pytest.raises(ValueError, match="DEPRECATED"):
        test_gate.validate("old_schema_v1", {"field_a": "value"})


def test_malformed_payload_integer_keys_raises():
    with pytest.raises(ValueError, match="SCHEMA_VIOLATION"):
        freeze_gate.validate("package_promote_v1", {1: "pkg", 2: "CERTIFIED"})


def test_inject_schema_into_registry_blocked():
    """Dynamic schema injection must be blocked by MappingProxyType."""
    import types
    assert isinstance(SCHEMA_REGISTRY, types.MappingProxyType), (
        "SCHEMA_REGISTRY must be immutable MappingProxyType"
    )
    with pytest.raises((TypeError, AttributeError)):
        SCHEMA_REGISTRY["injected"] = None


def test_error_message_identifies_missing_field():
    payload = {
        "dataset_path": "/data/ds.csv",
        "actor": "aryan",
        # dataset_id missing
    }
    with pytest.raises(ValueError) as exc_info:
        freeze_gate.validate("dataset_ingestion_v1", payload)
    assert "dataset_id" in str(exc_info.value)


def test_error_message_identifies_schema_id():
    with pytest.raises(ValueError) as exc_info:
        freeze_gate.validate("dataset_ingestion_v1", {})
    assert "dataset_ingestion_v1" in str(exc_info.value)


# ---------------------------------------------------------------------------
# TIER 2C: Custom ContractFreezeGate isolation
# ---------------------------------------------------------------------------

def test_custom_gate_does_not_affect_global_registry():
    """A custom gate with its own registry is isolated from SCHEMA_REGISTRY."""
    from mdu.registry import SchemaManifestEntry, FieldDefinition
    custom_entry = SchemaManifestEntry(
        schema_id="custom_v1",
        version="1.0",
        status=SchemaStatus.FROZEN,
        description="Custom isolated schema.",
        fields={"name": FieldDefinition(type="string", required=True)},
    )
    custom_gate = ContractFreezeGate(registry={"custom_v1": custom_entry})

    # Custom gate can validate custom schema
    custom_gate.validate("custom_v1", {"name": "test"})

    # Global gate does not know about custom schema
    with pytest.raises(KeyError):
        freeze_gate.validate("custom_v1", {"name": "test"})

