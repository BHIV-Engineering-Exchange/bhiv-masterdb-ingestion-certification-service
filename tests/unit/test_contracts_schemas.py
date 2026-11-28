"""
T-GOV-002 — Pydantic Interface Contracts Unit Tests
5-Tier Verification: Tier 1 (Unit Tests) — contracts/schemas.py
"""

import pytest
from pydantic import ValidationError

from contracts.schemas import (
    DatasetIngestionContract,
    PackagePromoteContract,
    PackageStatus,
    RegistryHashResponse,
    SchemaManifestEntryContract,
    SchemaVersion,
    ValidationResult,
)


# ---------------------------------------------------------------------------
# DatasetIngestionContract
# ---------------------------------------------------------------------------

def test_dataset_ingestion_valid():
    c = DatasetIngestionContract(
        dataset_id="ds-001",
        dataset_path="/data/ds-001.csv",
        actor="aryan",
    )
    assert c.dataset_id == "ds-001"
    assert c.schema_version == SchemaVersion.V1
    assert c.metadata_path is None


def test_dataset_ingestion_with_optional_field():
    c = DatasetIngestionContract(
        dataset_id="ds-002",
        dataset_path="/data/ds-002.csv",
        metadata_path="/meta/ds-002.json",
        actor="aryan",
    )
    assert c.metadata_path == "/meta/ds-002.json"


def test_dataset_ingestion_missing_dataset_id_fails():
    with pytest.raises(ValidationError):
        DatasetIngestionContract(dataset_path="/data/x.csv", actor="aryan")


def test_dataset_ingestion_missing_actor_fails():
    with pytest.raises(ValidationError):
        DatasetIngestionContract(dataset_id="ds-001", dataset_path="/data/x.csv")


def test_dataset_ingestion_blank_actor_fails():
    with pytest.raises(ValidationError):
        DatasetIngestionContract(
            dataset_id="ds-001",
            dataset_path="/data/x.csv",
            actor="   ",
        )


def test_dataset_ingestion_blank_dataset_id_fails():
    with pytest.raises(ValidationError):
        DatasetIngestionContract(
            dataset_id="   ",
            dataset_path="/data/x.csv",
            actor="aryan",
        )


# ---------------------------------------------------------------------------
# PackagePromoteContract
# ---------------------------------------------------------------------------

def test_package_promote_valid():
    c = PackagePromoteContract(
        package_id="pkg-001",
        to_status=PackageStatus.CERTIFIED,
        actor="aryan",
    )
    assert c.to_status == PackageStatus.CERTIFIED
    assert c.reason is None


def test_package_promote_with_reason():
    c = PackagePromoteContract(
        package_id="pkg-001",
        to_status=PackageStatus.DEPRECATED,
        actor="aryan",
        reason="Superseded by pkg-002",
    )
    assert c.reason == "Superseded by pkg-002"


def test_package_promote_invalid_status_fails():
    with pytest.raises(ValidationError):
        PackagePromoteContract(
            package_id="pkg-001",
            to_status="INVALID_STATUS",
            actor="aryan",
        )


def test_package_promote_missing_package_id_fails():
    with pytest.raises(ValidationError):
        PackagePromoteContract(to_status=PackageStatus.CERTIFIED, actor="aryan")


def test_package_promote_blank_package_id_fails():
    with pytest.raises(ValidationError):
        PackagePromoteContract(
            package_id="   ",
            to_status=PackageStatus.CERTIFIED,
            actor="aryan",
        )


def test_all_package_statuses_valid():
    for status in PackageStatus:
        c = PackagePromoteContract(
            package_id="pkg-001",
            to_status=status,
            actor="aryan",
        )
        assert c.to_status == status


# ---------------------------------------------------------------------------
# SchemaManifestEntryContract
# ---------------------------------------------------------------------------

def test_schema_manifest_entry_valid():
    c = SchemaManifestEntryContract(
        schema_id="dataset_ingestion_v1",
        description="Inbound payload for dataset ingestion.",
    )
    assert c.schema_id == "dataset_ingestion_v1"
    assert c.version == "1.0"
    assert c.status == "FROZEN"


def test_schema_manifest_entry_missing_schema_id_fails():
    with pytest.raises(ValidationError):
        SchemaManifestEntryContract(description="Some schema.")


def test_schema_manifest_entry_missing_description_fails():
    with pytest.raises(ValidationError):
        SchemaManifestEntryContract(schema_id="test_v1")


# ---------------------------------------------------------------------------
# Response Contracts
# ---------------------------------------------------------------------------

def test_validation_result_valid():
    r = ValidationResult(schema_id="dataset_ingestion_v1", valid=True)
    assert r.valid is True
    assert r.error is None


def test_validation_result_with_error():
    r = ValidationResult(
        schema_id="dataset_ingestion_v1",
        valid=False,
        error="SCHEMA_VIOLATION: missing actor",
    )
    assert r.valid is False
    assert "actor" in r.error


def test_registry_hash_response_valid():
    r = RegistryHashResponse(
        registry_hash="a" * 64,
        schema_count=3,
    )
    assert r.schema_count == 3
    assert r.version == "1.0"


def test_schema_version_enum():
    assert SchemaVersion.V1 == "1.0"

