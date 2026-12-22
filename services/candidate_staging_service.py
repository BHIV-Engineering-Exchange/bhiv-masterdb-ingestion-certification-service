"""
Metadata-only Candidate Staging Service.

Allows authorized Platform Owners / operators to stage candidate dataset metadata
while external storage is still being finalized (`storage_status = PENDING`).

Security & Governance Invariants:
- Staged candidates always start and remain in non-canonical, non-discoverable
  staging state (`canonical=False`, `discoverable=False`,
  `authorization_status=PENDING_AUTHORIZATION`).
- Staging never triggers canonical registration, certification, publication, or
  production database writes.
- Every staging registration emits a cryptographic audit record and structured
  audit log bound to the verified token actor identity.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
import hashlib
import json
import logging
import math
import re
import threading
from typing import Any, Dict, List, Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from services.artifact_store import ArtifactStore, _validate_safe_segment
from services.crypto_audit_emitter import CryptoAuditEmitter
from utils.trace import generate_trace_id, normalize_trace_id

logger = logging.getLogger("masterdb")
audit_logger = logging.getLogger("masterdb.audit")

_SAFE_CANDIDATE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,127}$")
_SHA256_HEX_RE = re.compile(r"^[a-fA-F0-9]{64}$")


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")
    return value.strip()


def _validate_identifier(value: str, label: str) -> str:
    cleaned = _validate_safe_segment(value, label=label)
    if not _SAFE_CANDIDATE_ID_RE.match(cleaned):
        raise ValueError(
            f"Invalid {label}: must be 2-128 chars of [A-Za-z0-9._-] starting with an alphanumeric character."
        )
    return cleaned


class CandidateStageAlreadyExistsError(ValueError):
    """Raised when a duplicate candidate ID or metadata fingerprint is submitted."""


class CandidateStageNotFoundError(KeyError):
    """Raised when a requested staged candidate does not exist."""


class CandidateStageValidationError(ValueError):
    """Raised when a staged candidate record fails structural or integrity validation."""


class StorageStatus(str, Enum):
    PENDING = "PENDING"
    PROVISIONING = "PROVISIONING"
    FINALIZED = "FINALIZED"


class AuthorizationStatus(str, Enum):
    PENDING_AUTHORIZATION = "PENDING_AUTHORIZATION"


class VerificationStatus(str, Enum):
    MATCHED = "MATCHED"
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    NOT_CHECKED = "NOT_CHECKED"
    MISMATCH = "MISMATCH"


class LicenceVerificationStatus(str, Enum):
    UNVERIFIED = "UNVERIFIED"
    VERIFIED = "VERIFIED"


class StagedFileManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(..., min_length=1, max_length=255)
    format: Optional[str] = Field(default=None, max_length=64)
    encoding: Optional[str] = Field(default=None, max_length=64)
    sha256: str = Field(..., min_length=64, max_length=64)
    row_count: int = Field(..., ge=0)
    columns: Optional[int] = Field(default=None, ge=1)
    size_bytes: Optional[int] = Field(default=None, ge=0)

    @field_validator("filename")
    @classmethod
    def _clean_filename(cls, v: str) -> str:
        cleaned = _strip_non_empty(v, "filename")
        if ".." in cleaned or "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
            raise ValueError("filename contains unsafe path characters.")
        return cleaned

    @field_validator("format", "encoding")
    @classmethod
    def _clean_optional_text(cls, v: Optional[str], info: Any) -> Optional[str]:
        if v is None:
            return None
        return _strip_non_empty(v, info.field_name)

    @field_validator("sha256")
    @classmethod
    def _validate_sha256(cls, v: str) -> str:
        cleaned = _strip_non_empty(v, "sha256").lower()
        if not _SHA256_HEX_RE.match(cleaned):
            raise ValueError("sha256 must be a 64-character hex digest.")
        return cleaned


class StationMetadata(BaseModel):
    """Spatial monitoring station / site provenance metadata."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=256)
    river: Optional[str] = Field(default=None, max_length=256)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    crs: Optional[str] = Field(default=None, max_length=128)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        return _strip_non_empty(v, "station.name")

    @field_validator("river", "crs")
    @classmethod
    def _clean_optional(cls, v: Optional[str], info: Any) -> Optional[str]:
        if v is None:
            return None
        return _strip_non_empty(v, f"station.{info.field_name}")

    @field_validator("latitude", "longitude")
    @classmethod
    def _validate_finite(cls, v: float, info: Any) -> float:
        if not math.isfinite(v):
            raise ValueError(f"station.{info.field_name} must be a finite number.")
        return float(v)


class SourceProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_owner: str = Field(..., min_length=2, max_length=256)
    source_system: str = Field(..., min_length=2, max_length=256)
    source_reference: Optional[str] = Field(default=None, max_length=1024)
    attribution: Optional[str] = Field(default=None, max_length=512)
    received_via: Optional[str] = Field(default=None, max_length=256)
    sender_reference: Optional[str] = Field(default=None, max_length=256)

    @field_validator("source_owner", "source_system")
    @classmethod
    def _clean_required(cls, v: str, info: Any) -> str:
        return _strip_non_empty(v, info.field_name)

    @field_validator("attribution", "received_via", "sender_reference", "source_reference")
    @classmethod
    def _clean_optional(cls, v: Optional[str], info: Any) -> Optional[str]:
        if v is None:
            return None
        return _strip_non_empty(v, f"provenance.{info.field_name}")


class LicenceMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identifier: str = Field(..., min_length=1, max_length=128)
    recorded_by: str = Field(..., min_length=1, max_length=128)
    verification_status: LicenceVerificationStatus = Field(default=LicenceVerificationStatus.UNVERIFIED)
    evidence_ref: Optional[str] = Field(default=None, max_length=512)
    notes: Optional[str] = Field(default=None, max_length=1024)

    @field_validator("identifier", "recorded_by")
    @classmethod
    def _clean_required(cls, v: str, info: Any) -> str:
        return _strip_non_empty(v, info.field_name)

    @model_validator(mode="after")
    def _enforce_evidence_for_verified(self) -> "LicenceMetadata":
        if self.verification_status == LicenceVerificationStatus.VERIFIED:
            if not self.evidence_ref or not self.evidence_ref.strip():
                raise ValueError("Licence cannot be marked VERIFIED without evidence_ref.")
        return self


class TemporalMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation_start: date
    observation_end: date
    received_date: date

    @model_validator(mode="after")
    def _validate_period(self) -> "TemporalMetadata":
        if self.observation_start > self.observation_end:
            raise ValueError("observation_start must not be after observation_end.")
        return self


class StorageReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: StorageStatus = Field(default=StorageStatus.PENDING)
    provider: Optional[str] = Field(default=None, max_length=128)
    location: Optional[str] = Field(default=None, max_length=1024)
    notes: Optional[str] = Field(default=None, max_length=1024)

    @model_validator(mode="after")
    def _validate_storage_state(self) -> "StorageReference":
        if self.location is not None:
            stripped = self.location.strip()
            if self.status == StorageStatus.PENDING and stripped.upper() == "PENDING":
                self.location = None
            elif self.status == StorageStatus.PENDING and stripped:
                raise ValueError("storage_reference.location must be omitted or null while storage status is PENDING.")
            else:
                self.location = stripped or None
        if self.status == StorageStatus.FINALIZED and not self.location:
            raise ValueError("storage_reference.location is required when storage status is FINALIZED.")
        return self


class StructuralValidationRecord(BaseModel):
    """Records structural/manifest integrity checks separately from data-quality checks."""

    model_config = ConfigDict(extra="forbid")

    status: VerificationStatus = Field(default=VerificationStatus.MATCHED)
    sha256_status: VerificationStatus = Field(default=VerificationStatus.MATCHED)
    row_count_status: VerificationStatus = Field(default=VerificationStatus.MATCHED)
    file_count: int = Field(..., ge=1)
    declared_row_count: int = Field(..., ge=0)
    file_format: str = Field(..., min_length=1, max_length=64)
    reference_source: str = Field(..., min_length=1, max_length=256)
    files: List[StagedFileManifest] = Field(default_factory=list)
    notes: Optional[str] = Field(default=None, max_length=1024)

    @field_validator("file_format", "reference_source")
    @classmethod
    def _clean_required(cls, v: str, info: Any) -> str:
        return _strip_non_empty(v, info.field_name)

    @model_validator(mode="after")
    def _validate_manifest_consistency(self) -> "StructuralValidationRecord":
        if self.files:
            seen_names = set()
            for f in self.files:
                lowered = f.filename.lower()
                if lowered in seen_names:
                    raise ValueError(f"Duplicate filename in structural_validation.files: '{f.filename}'.")
                seen_names.add(lowered)
            if len(self.files) != self.file_count:
                raise ValueError("structural_validation.files length must match file_count when files are enumerated.")
            total_file_rows = sum(f.row_count for f in self.files)
            if total_file_rows != self.declared_row_count:
                raise ValueError(
                    f"Sum of per-file row_count values ({total_file_rows}) must equal declared_row_count ({self.declared_row_count})."
                )
        return self


class DataQualityValidationRecord(BaseModel):
    """Explicitly separates domain data-quality verification from structural file checks."""

    model_config = ConfigDict(extra="forbid")

    status: VerificationStatus = Field(default=VerificationStatus.NOT_CHECKED)
    values_checked: bool = False
    calibrated: bool = False
    notes: Optional[str] = Field(default=None, max_length=1024)

    @model_validator(mode="after")
    def _validate_quality_consistency(self) -> "DataQualityValidationRecord":
        if self.status in (VerificationStatus.VERIFIED, VerificationStatus.MATCHED) and not self.values_checked:
            raise ValueError("data_quality_validation cannot be VERIFIED/MATCHED when values_checked is False.")
        return self


class CandidateStageAuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: str
    actor: str
    timestamp: str
    trace_id: str
    detail: str


class CandidateStageRequest(BaseModel):
    """Strict metadata-only staging payload; rejects canonical/discoverable overrides via extra='forbid'."""

    model_config = ConfigDict(extra="forbid")

    candidate_id: Optional[str] = None
    dataset_id: Optional[str] = None
    name: str = Field(..., min_length=2, max_length=256)
    description: str = Field(..., min_length=2, max_length=2000)
    provenance: SourceProvenance
    station: Optional[StationMetadata] = None
    licence: LicenceMetadata
    temporal_coverage: TemporalMetadata
    storage_reference: StorageReference = Field(default_factory=StorageReference)
    structural_validation: StructuralValidationRecord
    data_quality_validation: DataQualityValidationRecord = Field(default_factory=DataQualityValidationRecord)
    trace_id: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", "description")
    @classmethod
    def _clean_text(cls, v: str, info: Any) -> str:
        return _strip_non_empty(v, info.field_name)

    @field_validator("candidate_id")
    @classmethod
    def _validate_candidate_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _validate_identifier(v, "candidate_id")

    @field_validator("dataset_id")
    @classmethod
    def _validate_dataset_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _validate_identifier(v, "dataset_id")

    @model_validator(mode="after")
    def _enforce_staging_requirements(self) -> "CandidateStageRequest":
        if self.storage_reference.status != StorageStatus.PENDING:
            raise ValueError("Metadata-only candidate staging requires storage_reference.status == 'PENDING'.")
        if not self.structural_validation.files:
            raise ValueError("structural_validation.files must include at least one file manifest entry.")
        return self


class StagedCandidateRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    dataset_id: Optional[str] = None
    name: str
    description: str
    canonical: Literal[False] = False
    discoverable: Literal[False] = False
    storage_status: Literal[StorageStatus.PENDING] = StorageStatus.PENDING
    authorization_status: AuthorizationStatus = AuthorizationStatus.PENDING_AUTHORIZATION
    publication_status: Literal["STAGED_METADATA_ONLY"] = "STAGED_METADATA_ONLY"
    certification_eligible: Literal[False] = False
    production_writes_performed: Literal[False] = False
    provenance: SourceProvenance
    station: Optional[StationMetadata] = None
    licence: LicenceMetadata
    temporal_coverage: TemporalMetadata
    storage_reference: StorageReference
    structural_validation: StructuralValidationRecord
    data_quality_validation: DataQualityValidationRecord
    dedup_fingerprint: str
    record_sha256: str
    submitted_by: str
    submitted_roles: List[str] = Field(default_factory=list)
    trace_id: str
    created_at: str
    updated_at: str
    audit_history: List[CandidateStageAuditEvent] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class StagedCandidateListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int
    canonical: Literal[False] = False
    discoverable: Literal[False] = False
    candidates: List[StagedCandidateRecord] = Field(default_factory=list)


class CandidateStagingService:
    """Isolated metadata-only staging store; never promotes or writes to canonical/production stores."""

    def __init__(
        self,
        store_dir: str = "candidate_staging_store",
        store: Optional[Any] = None,
        audit_emitter: Optional[CryptoAuditEmitter] = None,
    ) -> None:
        self.store = store or ArtifactStore(reports_dir=store_dir)
        self.audit_emitter = audit_emitter or CryptoAuditEmitter()
        self._lock = threading.Lock()

    @staticmethod
    def _compute_dedup_fingerprint(request: CandidateStageRequest) -> str:
        canonical_key = {
            "name": " ".join(request.name.lower().split()),
            "source_owner": " ".join(request.provenance.source_owner.lower().split()),
            "source_system": " ".join(request.provenance.source_system.lower().split()),
            "observation_start": request.temporal_coverage.observation_start.isoformat(),
            "observation_end": request.temporal_coverage.observation_end.isoformat(),
        }
        encoded = json.dumps(canonical_key, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _compute_record_sha256(payload_without_hash: Dict[str, Any]) -> str:
        encoded = json.dumps(payload_without_hash, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def stage_candidate(
        self,
        request: CandidateStageRequest,
        actor: str,
        actor_roles: Optional[List[str]] = None,
    ) -> StagedCandidateRecord:
        clean_actor = _strip_non_empty(actor, "actor")
        if self.store is None or self.audit_emitter is None:
            raise RuntimeError("CandidateStagingService is missing required store or audit_emitter.")

        candidate_id = request.candidate_id or f"cand-{uuid.uuid4().hex[:12]}"
        candidate_id = _validate_identifier(candidate_id, "candidate_id")
        dedup_fp = self._compute_dedup_fingerprint(request)
        trace_id = normalize_trace_id(request.trace_id) if request.trace_id else generate_trace_id()
        now = _utcnow()

        with self._lock:
            existing_by_id = self.store.load(candidate_id)
            if existing_by_id is not None:
                raise CandidateStageAlreadyExistsError(
                    f"Candidate '{candidate_id}' is already staged; refusing duplicate or overwrite."
                )

            for raw in self.store.list_all():
                if raw.get("dedup_fingerprint") == dedup_fp:
                    raise CandidateStageAlreadyExistsError(
                        f"A matching candidate ('{raw.get('candidate_id')}') is already staged for this "
                        f"dataset name, source owner/system, and observation period."
                    )
                if request.dataset_id and raw.get("dataset_id") and raw.get("dataset_id").lower() == request.dataset_id.lower():
                    raise CandidateStageAlreadyExistsError(
                        f"A staged candidate already exists for dataset_id '{request.dataset_id}' "
                        f"(candidate_id='{raw.get('candidate_id')}')."
                    )

            audit_event = CandidateStageAuditEvent(
                event="CANDIDATE_STAGED_METADATA_ONLY",
                actor=clean_actor,
                timestamp=now,
                trace_id=trace_id,
                detail=(
                    f"Staged metadata-only candidate with storage_status={request.storage_reference.status.value}, "
                    f"canonical=False, discoverable=False, authorization_status=PENDING_AUTHORIZATION."
                ),
            )

            base_payload: Dict[str, Any] = {
                "candidate_id": candidate_id,
                "dataset_id": request.dataset_id,
                "name": request.name,
                "description": request.description,
                "canonical": False,
                "discoverable": False,
                "storage_status": StorageStatus.PENDING.value,
                "authorization_status": AuthorizationStatus.PENDING_AUTHORIZATION.value,
                "publication_status": "STAGED_METADATA_ONLY",
                "certification_eligible": False,
                "production_writes_performed": False,
                "provenance": request.provenance.model_dump(mode="json"),
                "station": request.station.model_dump(mode="json") if request.station is not None else None,
                "licence": request.licence.model_dump(mode="json"),
                "temporal_coverage": request.temporal_coverage.model_dump(mode="json"),
                "storage_reference": request.storage_reference.model_dump(mode="json"),
                "structural_validation": request.structural_validation.model_dump(mode="json"),
                "data_quality_validation": request.data_quality_validation.model_dump(mode="json"),
                "dedup_fingerprint": dedup_fp,
                "submitted_by": clean_actor,
                "submitted_roles": sorted({r.strip() for r in (actor_roles or []) if isinstance(r, str) and r.strip()}),
                "trace_id": trace_id,
                "created_at": now,
                "updated_at": now,
                "audit_history": [audit_event.model_dump(mode="json")],
                "metadata": request.metadata,
            }
            base_payload["record_sha256"] = self._compute_record_sha256(base_payload)

            record = StagedCandidateRecord(**base_payload)
            serialized = record.model_dump(mode="json")

            created = self.store.create_if_absent(candidate_id, serialized)
            if not created:
                raise CandidateStageAlreadyExistsError(
                    f"Candidate '{candidate_id}' is already staged; refusing duplicate or overwrite."
                )

        # Emit cryptographic and structured audit records after durable staging write.
        self.audit_emitter.emit(
            event_type="CANDIDATE_STAGED",
            actor=clean_actor,
            payload={
                "candidate_id": record.candidate_id,
                "dataset_id": record.dataset_id,
                "storage_status": record.storage_status.value,
                "authorization_status": record.authorization_status.value,
                "canonical": record.canonical,
                "discoverable": record.discoverable,
                "record_sha256": record.record_sha256,
                "trace_id": record.trace_id,
            },
        )
        audit_logger.info(
            "candidate.stage actor=%s candidate_id=%s storage_status=%s canonical=%s discoverable=%s trace_id=%s",
            clean_actor,
            record.candidate_id,
            record.storage_status.value,
            record.canonical,
            record.discoverable,
            record.trace_id,
        )
        logger.info(
            "candidate_staged candidate_id=%s actor=%s storage_status=%s authorization_status=%s",
            record.candidate_id,
            clean_actor,
            record.storage_status.value,
            record.authorization_status.value,
        )
        return record

    def _validate_loaded_record(self, raw: Dict[str, Any]) -> StagedCandidateRecord:
        record = StagedCandidateRecord(**raw)
        if (
            record.canonical is not False
            or record.discoverable is not False
            or record.storage_status != StorageStatus.PENDING
            or record.authorization_status != AuthorizationStatus.PENDING_AUTHORIZATION
        ):
            raise CandidateStageValidationError(
                f"Staged candidate '{record.candidate_id}' violates staging state invariants."
            )
        without_hash = {k: v for k, v in raw.items() if k != "record_sha256"}
        expected_hash = self._compute_record_sha256(without_hash)
        if record.record_sha256 != expected_hash:
            raise CandidateStageValidationError(
                f"Staged candidate '{record.candidate_id}' failed integrity check (record_sha256 mismatch)."
            )
        return record

    def get_candidate(self, candidate_id: str) -> StagedCandidateRecord:
        clean_id = _validate_identifier(candidate_id, "candidate_id")
        raw = self.store.load(clean_id)
        if raw is None:
            raise CandidateStageNotFoundError(f"Staged candidate '{clean_id}' not found.")
        return self._validate_loaded_record(raw)

    def list_candidates(
        self,
        storage_status: Optional[StorageStatus] = None,
        authorization_status: Optional[AuthorizationStatus] = None,
    ) -> StagedCandidateListResponse:
        records: List[StagedCandidateRecord] = []
        for raw in self.store.list_all():
            rec = self._validate_loaded_record(raw)
            if storage_status and rec.storage_status != storage_status:
                continue
            if authorization_status and rec.authorization_status != authorization_status:
                continue
            records.append(rec)
        records.sort(key=lambda r: (r.created_at, r.candidate_id))
        return StagedCandidateListResponse(count=len(records), candidates=records)
