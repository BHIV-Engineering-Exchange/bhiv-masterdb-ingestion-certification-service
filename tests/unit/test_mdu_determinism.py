"""
T-GOV-002 — 50-Run Determinism Benchmark
5-Tier Verification: Tier 4 (Regression) + Determinism Proof
Verifies identical SHA-256 state hashes across 50 consecutive runs.
"""

import hashlib
import json
import time

import pytest

from contracts.schemas import (
    DatasetIngestionContract,
    PackagePromoteContract,
    PackageStatus,
    SchemaVersion,
)
from mdu.registry import (
    SCHEMA_REGISTRY,
    ContractFreezeGate,
    SchemaStatus,
    freeze_gate,
)


# ---------------------------------------------------------------------------
# TIER 4A: 50-Run Registry Hash Determinism
# ---------------------------------------------------------------------------

def test_50_run_registry_hash_determinism():
    """
    Core determinism requirement from T-GOV-002.
    50 consecutive runs must produce identical SHA-256 state hashes.
    """
    hashes = [freeze_gate.compute_registry_hash() for _ in range(50)]
    assert len(set(hashes)) == 1, (
        f"Non-deterministic hash detected across 50 runs. "
        f"Unique hashes: {set(hashes)}"
    )


def test_50_run_schema_entry_hash_determinism():
    """Each schema entry hash must be identical across 50 runs."""
    for schema_id in SCHEMA_REGISTRY:
        entry = SCHEMA_REGISTRY[schema_id]
        hashes = [entry.compute_hash() for _ in range(50)]
        assert len(set(hashes)) == 1, (
            f"Schema '{schema_id}' produced non-deterministic hash."
        )


def test_registry_hash_does_not_change_between_calls():
    hash_a = freeze_gate.compute_registry_hash()
    hash_b = freeze_gate.compute_registry_hash()
    hash_c = freeze_gate.compute_registry_hash()
    assert hash_a == hash_b == hash_c


def test_registry_hash_is_pure_sha256():
    registry_hash = freeze_gate.compute_registry_hash()
    assert len(registry_hash) == 64
    int(registry_hash, 16)  # Must parse as hex — raises ValueError if not


def test_determinism_across_independent_gate_instances():
    """Two independently created ContractFreezeGate instances produce same hash."""
    gate_a = ContractFreezeGate()
    gate_b = ContractFreezeGate()
    assert gate_a.compute_registry_hash() == gate_b.compute_registry_hash()


def test_50_run_contract_serialization_determinism():
    """
    Pydantic contract serialisation must be deterministic across 50 runs.
    """
    contract = DatasetIngestionContract(
        dataset_id="ds-determinism-001",
        dataset_path="/data/determinism.csv",
        actor="aryan",
    )
    dumps = [
        json.dumps(contract.model_dump(), sort_keys=True)
        for _ in range(50)
    ]
    assert len(set(dumps)) == 1, "Contract serialisation is non-deterministic."


def test_50_run_promote_contract_serialization_determinism():
    contract = PackagePromoteContract(
        package_id="pkg-det-001",
        to_status=PackageStatus.CERTIFIED,
        actor="aryan",
        reason="Determinism test",
    )
    dumps = [
        json.dumps(contract.model_dump(), sort_keys=True)
        for _ in range(50)
    ]
    assert len(set(dumps)) == 1


# ---------------------------------------------------------------------------
# TIER 4B: Regression — Schema State Stability
# ---------------------------------------------------------------------------

def test_schema_count_regression():
    """Registry must always have exactly 3 schemas — regression guard."""
    assert len(SCHEMA_REGISTRY) == 3


def test_schema_ids_regression():
    """Schema IDs must match the declared set exactly."""
    expected = {
        "dataset_ingestion_v1",
        "package_promote_v1",
        "schema_manifest_entry_v1",
    }
    assert set(SCHEMA_REGISTRY.keys()) == expected


def test_all_schemas_frozen_regression():
    for schema_id, entry in SCHEMA_REGISTRY.items():
        assert entry.status == SchemaStatus.FROZEN, (
            f"Regression: schema '{schema_id}' is no longer FROZEN."
        )


def test_all_schemas_version_regression():
    for schema_id, entry in SCHEMA_REGISTRY.items():
        assert entry.version == "1.0", (
            f"Regression: schema '{schema_id}' version changed from 1.0."
        )


def test_dataset_ingestion_required_fields_regression():
    entry = SCHEMA_REGISTRY["dataset_ingestion_v1"]
    assert entry.fields["dataset_id"].required is True
    assert entry.fields["dataset_path"].required is True
    assert entry.fields["actor"].required is True
    assert entry.fields["metadata_path"].required is False


def test_package_promote_required_fields_regression():
    entry = SCHEMA_REGISTRY["package_promote_v1"]
    assert entry.fields["package_id"].required is True
    assert entry.fields["to_status"].required is True
    assert entry.fields["actor"].required is True
    assert entry.fields["reason"].required is False


def test_freeze_gate_validate_regression_dataset_ingestion():
    """Regression: valid dataset ingestion payload must always pass."""
    freeze_gate.validate("dataset_ingestion_v1", {
        "dataset_id": "ds-regression-001",
        "dataset_path": "/data/regression.csv",
        "actor": "aryan",
    })


def test_freeze_gate_validate_regression_package_promote():
    """Regression: valid package promote payload must always pass."""
    freeze_gate.validate("package_promote_v1", {
        "package_id": "pkg-regression-001",
        "to_status": "CERTIFIED",
        "actor": "aryan",
    })


def test_registry_immutable_regression():
    """Regression: SCHEMA_REGISTRY must remain immutable."""
    import types
    assert isinstance(SCHEMA_REGISTRY, types.MappingProxyType)


# ---------------------------------------------------------------------------
# TIER 4C: Performance Benchmark
# ---------------------------------------------------------------------------

def test_registry_hash_performance():
    """compute_registry_hash() must complete 50 runs in under 1 second."""
    start = time.perf_counter()
    for _ in range(50):
        freeze_gate.compute_registry_hash()
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0, (
        f"Registry hash too slow: {elapsed:.3f}s for 50 runs."
    )


def test_freeze_gate_validate_performance():
    """validate() must complete 100 calls in under 1 second."""
    payload = {
        "dataset_id": "ds-perf-001",
        "dataset_path": "/data/perf.csv",
        "actor": "aryan",
    }
    start = time.perf_counter()
    for _ in range(100):
        freeze_gate.validate("dataset_ingestion_v1", payload)
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0, (
        f"Freeze gate validation too slow: {elapsed:.3f}s for 100 calls."
    )

