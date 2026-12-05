"""
T-GOV-002 — MDU Pydantic Interface Contracts
Strict inbound/outbound payload contracts for all MDU operations.
All schemas are v1.0 and validated against the static registry.

Forbidden pattern: dynamic_schema_injection
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class PackageStatus(str, Enum):
    REGISTERED = "REGISTERED"
    VALIDATED = "VALIDATED"
    CERTIFIED = "CERTIFIED"
    RETRIEVAL_READY = "RETRIEVAL_READY"
    DEPRECATED = "DEPRECATED"
    ARCHIVED = "ARCHIVED"


class SchemaVersion(str, Enum):
    V1 = "1.0"


# ---------------------------------------------------------------------------
# Contract 1: Dataset Ingestion
# Maps to schema_id: dataset_ingestion_v1
# ---------------------------------------------------------------------------

class DatasetIngestionContract(BaseModel):
    """
    Inbound payload contract for dataset ingestion into MDU pipeline.
    Schema: dataset_ingestion_v1 (v1.0, FROZEN)
    """
    schema_version: SchemaVersion = Field(default=SchemaVersion.V1)
    dataset_id: str = Field(..., min_length=1)
    dataset_path: str = Field(..., min_length=1)
    metadata_path: Optional[str] = Field(default=None)
    actor: str = Field(..., min_length=1)

    @field_validator("dataset_id", "actor")
    @classmethod
    def must_not_be_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Field must not be blank.")
        return v


# ---------------------------------------------------------------------------
# Contract 2: Package Promote
# Maps to schema_id: package_promote_v1
# ---------------------------------------------------------------------------

class PackagePromoteContract(BaseModel):
    """
    Contract for promoting a package through MDU state machine.
    Schema: package_promote_v1 (v1.0, FROZEN)
    """
    schema_version: SchemaVersion = Field(default=SchemaVersion.V1)
    package_id: str = Field(..., min_length=1)
    to_status: PackageStatus
    actor: str = Field(..., min_length=1)
    reason: Optional[str] = Field(default=None)

    @field_validator("package_id", "actor")
    @classmethod
    def must_not_be_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Field must not be blank.")
        return v


# ---------------------------------------------------------------------------
# Contract 3: Schema Manifest Entry
# Maps to schema_id: schema_manifest_entry_v1
# ---------------------------------------------------------------------------

class SchemaManifestEntryContract(BaseModel):
    """
    Self-describing contract for each schema registered in MDU registry.
    Schema: schema_manifest_entry_v1 (v1.0, FROZEN)
    """
    schema_version: SchemaVersion = Field(default=SchemaVersion.V1)
    schema_id: str = Field(..., min_length=1)
    version: str = Field(default="1.0")
    status: str = Field(default="FROZEN")
    description: str = Field(..., min_length=1)
    fields: dict = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Response Contracts
# ---------------------------------------------------------------------------

class ValidationResult(BaseModel):
    """Standard validation response from ContractFreezeGate."""
    schema_id: str
    valid: bool
    error: Optional[str] = None


class RegistryHashResponse(BaseModel):
    """Response carrying the deterministic registry SHA-256 hash."""
    registry_hash: str
    schema_count: int
    version: str = "1.0"

