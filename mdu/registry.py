"""
T-GOV-002 — MDU Schema Manifest Registry (Static Schema Registry)
Task: Advanced Schema Manifest & Contract Freeze Gate Hardening

Static, versioned registry of all MDU schema contracts.
No dynamic schema injection permitted at runtime.
All schemas declared at startup and frozen at v1.0.

Forbidden pattern: dynamic_schema_injection
Architectural standard: Static schema registry
"""

from __future__ import annotations

import hashlib
import json
import types
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class SchemaStatus(str, Enum):
    DRAFT = "DRAFT"
    FROZEN = "FROZEN"
    DEPRECATED = "DEPRECATED"


class FieldDefinition(BaseModel):
    type: str
    required: bool = True


class SchemaManifestEntry(BaseModel):
    schema_id: str
    version: str = Field(default="1.0")
    status: SchemaStatus = Field(default=SchemaStatus.FROZEN)
    description: str
    fields: dict[str, FieldDefinition]

    def compute_hash(self) -> str:
        canonical = json.dumps(self.model_dump(), sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()


_SCHEMA_REGISTRY_DATA: dict[str, SchemaManifestEntry] = {
    "dataset_ingestion_v1": SchemaManifestEntry(
        schema_id="dataset_ingestion_v1",
        version="1.0",
        status=SchemaStatus.FROZEN,
        description="Inbound payload contract for dataset ingestion into MDU pipeline.",
        fields={
            "dataset_id": FieldDefinition(type="string", required=True),
            "dataset_path": FieldDefinition(type="string", required=True),
            "metadata_path": FieldDefinition(type="string", required=False),
            "actor": FieldDefinition(type="string", required=True),
        },
    ),
    "package_promote_v1": SchemaManifestEntry(
        schema_id="package_promote_v1",
        version="1.0",
        status=SchemaStatus.FROZEN,
        description="Contract for promoting a package through MDU state machine.",
        fields={
            "package_id": FieldDefinition(type="string", required=True),
            "to_status": FieldDefinition(type="string", required=True),
            "actor": FieldDefinition(type="string", required=True),
            "reason": FieldDefinition(type="string", required=False),
        },
    ),
    "schema_manifest_entry_v1": SchemaManifestEntry(
        schema_id="schema_manifest_entry_v1",
        version="1.0",
        status=SchemaStatus.FROZEN,
        description="Self-describing entry for each schema registered in MDU registry.",
        fields={
            "schema_id": FieldDefinition(type="string", required=True),
            "version": FieldDefinition(type="string", required=True),
            "status": FieldDefinition(type="string", required=True),
            "description": FieldDefinition(type="string", required=True),
            "fields": FieldDefinition(type="object", required=True),
        },
    ),
}

SCHEMA_REGISTRY = types.MappingProxyType(_SCHEMA_REGISTRY_DATA)


class ContractFreezeGate:
    def __init__(self, registry: dict[str, SchemaManifestEntry] = SCHEMA_REGISTRY) -> None:
        self._registry = registry

    def get_schema(self, schema_id: str) -> SchemaManifestEntry:
        if schema_id not in self._registry:
            raise KeyError(f"Schema '{schema_id}' not found in static registry.")
        return self._registry[schema_id]

    def validate(self, schema_id: str, payload: dict[str, Any]) -> None:
        schema = self.get_schema(schema_id)
        if schema.status == SchemaStatus.DEPRECATED:
            raise ValueError(f"Schema '{schema_id}' is DEPRECATED and no longer accepted.")
        for field_name, field_def in schema.fields.items():
            if field_def.required and field_name not in payload:
                raise ValueError(
                    f"SCHEMA_VIOLATION: Required field '{field_name}' "
                    f"missing in payload for schema '{schema_id}'."
                )

    def list_schemas(self) -> list[str]:
        return list(self._registry.keys())

    def compute_registry_hash(self) -> str:
        combined = json.dumps(
            {k: v.model_dump() for k, v in sorted(self._registry.items())},
            sort_keys=True,
        )
        return hashlib.sha256(combined.encode()).hexdigest()


freeze_gate = ContractFreezeGate()


def get_schema(schema_id: str) -> SchemaManifestEntry:
    return freeze_gate.get_schema(schema_id)
