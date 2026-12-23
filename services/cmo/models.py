"""SQLAlchemy 2.0 ORM and Pydantic models for the `cmo` namespace inside BHIV MasterDB."""
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


CMO_SCHEMA_NAME = "cmo"


class CmoBase(DeclarativeBase):
    pass


class CmoWorkflowRecordORM(CmoBase):
    __tablename__ = "cmo_workflows"
    __table_args__ = (
        UniqueConstraint("tenant_id", "request_id", name="uq_cmo_tenant_request"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_cmo_tenant_idempotency"),
        Index("ix_cmo_tenant_status_created", "tenant_id", "status", "created_at"),
        Index("ix_cmo_tenant_dept", "tenant_id", "department"),
        {"schema": CMO_SCHEMA_NAME},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    department: Mapped[str] = mapped_column(String(128), nullable=False, default="Marketing")
    trace_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    record_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)


class CmoWorkflowAuditORM(CmoBase):
    __tablename__ = "cmo_workflow_audit"
    __table_args__ = (
        Index("ix_cmo_audit_tenant_req", "tenant_id", "request_id", "id"),
        {"schema": CMO_SCHEMA_NAME},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=lambda: datetime.now(timezone.utc).isoformat(),
    )


class WorkflowStatus(str, Enum):
    INVALID_REQUEST = "INVALID_REQUEST"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    CONFLICT_DETECTED = "CONFLICT_DETECTED"
    RECOMMENDATION_READY = "RECOMMENDATION_READY"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    GENERATION_FAILED = "GENERATION_FAILED"
    INDEX_UNAVAILABLE = "INDEX_UNAVAILABLE"


class WorkflowRequestSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1)
    proposal_text: str = Field(..., min_length=1)
    department: str = Field(default="Marketing", min_length=1)
    requested_budget: Optional[float] = None
    submitted_by: str = Field(default="analyst", min_length=1)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: Dict[str, Any] = Field(default_factory=dict)


class CharOffsetSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: int = Field(..., ge=0)
    end: int = Field(..., ge=1)
    basis: str = Field(default="chunk", pattern="^(chunk|document)$")


class CitationSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(..., min_length=1)
    chunk_id: str = Field(..., min_length=1)
    quote: Optional[str] = None
    char_offset: Optional[CharOffsetSchema] = None
    is_valid: bool = True
    validation_reason: Optional[str] = None


class ChunkSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: str = Field(..., min_length=1)
    document_id: str = Field(..., min_length=1)
    chunk_index: int
    text: str
    char_start: int = 0
    char_end: int = 0
    token_count: int = 0
    category: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class RetrievedChunkSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk: ChunkSchema
    score: float
    rank: int
    raw_similarity: float


class ConflictItemSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str
    chunk_id: str
    statement: str


class ConflictEvidenceSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str
    description: str
    conflicting_sources: List[str]
    conflicting_chunks: List[str]
    items: List[ConflictItemSchema] = Field(default_factory=list)


class VerifiedFactSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: str
    citation: CitationSchema
    source_document_id: str
    source_chunk_id: str


class RecommendationReportSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    verified_facts: List[VerifiedFactSchema] = Field(default_factory=list)
    inferences: List[str] = Field(default_factory=list)
    assumptions: List[str] = Field(default_factory=list)
    unknowns: List[str] = Field(default_factory=list)
    risk_assessment: str
    recommended_action: str


class ApprovalDecisionSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., min_length=1)
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    reviewer: str = Field(..., min_length=1)
    decision_notes: str
    decided_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class WorkflowRecordSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., min_length=1, max_length=128)
    status: WorkflowStatus
    trace_id: Optional[str] = None
    request: WorkflowRequestSchema
    evidence_set: List[RetrievedChunkSchema] = Field(default_factory=list)
    citations: List[CitationSchema] = Field(default_factory=list)
    conflict: Optional[ConflictEvidenceSchema] = None
    recommendation: Optional[RecommendationReportSchema] = None
    approval: Optional[ApprovalDecisionSchema] = None
    history: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: str = Field(..., min_length=1)
    updated_at: str = Field(..., min_length=1)


class WorkflowCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record: WorkflowRecordSchema


class WorkflowUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: WorkflowStatus
    approval: Optional[ApprovalDecisionSchema] = None
    history: Optional[List[Dict[str, Any]]] = None
    updated_at: str = Field(..., min_length=1)


class WorkflowRecordEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    version: int = Field(..., ge=1)
    record: WorkflowRecordSchema


class WorkflowListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: List[WorkflowRecordEnvelope]
    count: int
    next_cursor: Optional[str] = None
