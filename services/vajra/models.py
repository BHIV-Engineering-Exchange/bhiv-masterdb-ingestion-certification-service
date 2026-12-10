"""
SQLAlchemy 2.0 ORM models and Pydantic validation schemas for the `vajra`
database/namespace inside BHIV MasterDB.

Tables (schema="vajra" on PostgreSQL; schema-translated on SQLite):
  - users
  - wallets
  - transactions
  - permissions_optout
  - audit_and_provenance
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Dict, List, Optional
import re
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


VAJRA_SCHEMA_NAME = "vajra"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex
    return f"{prefix}_{raw}" if prefix else raw


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class UserStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"


class WalletType(str, Enum):
    STANDARD = "standard"
    MULTISIG = "multisig"


class WalletStatus(str, Enum):
    ACTIVE = "active"
    FROZEN = "frozen"
    REVOKED = "revoked"


class TransactionStatus(str, Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"


class PermissionState(str, Enum):
    GRANT = "GRANT"
    USE = "USE"
    RESTRICT = "RESTRICT"
    REVOKE = "REVOKE"


# ---------------------------------------------------------------------------
# SQLAlchemy ORM Models (vajra namespace)
# ---------------------------------------------------------------------------

class VajraBase(DeclarativeBase):
    metadata = MetaData(schema=VAJRA_SCHEMA_NAME)


class VajraUser(VajraBase):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("usr"))
    username: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    password_salt: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=UserStatus.ACTIVE.value)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class VajraWallet(VajraBase):
    __tablename__ = "wallets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("wal"))
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{VAJRA_SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    wallet_name: Mapped[str] = mapped_column(String(128), nullable=False)
    address: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    wallet_type: Mapped[str] = mapped_column(String(32), nullable=False, default=WalletType.STANDARD.value)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=WalletStatus.ACTIVE.value)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    encrypted_key_meta: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class VajraTransaction(VajraBase):
    __tablename__ = "transactions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tx"))
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{VAJRA_SCHEMA_NAME}.users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    wallet_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(f"{VAJRA_SCHEMA_NAME}.wallets.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    tx_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False, default=TransactionStatus.PENDING.value)
    from_address: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    to_address: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    token_symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[str] = mapped_column(String(64), nullable=False)
    fee: Mapped[str] = mapped_column(String(64), nullable=False, default="0")
    nonce: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    block_height: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    block_hash: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False, default=utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class VajraPermissionOptOut(VajraBase):
    __tablename__ = "permissions_optout"
    __table_args__ = (
        Index("ix_vajra_perm_subject_req_scope", "subject", "requester", "scope"),
        {"schema": VAJRA_SCHEMA_NAME},
    )

    permission_id: Mapped[str] = mapped_column(String(64), primary_key=True, unique=True, default=lambda: new_id("perm"))
    subject: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    requester: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    state: Mapped[str] = mapped_column(String(16), index=True, nullable=False, default=PermissionState.GRANT.value)
    trace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    evidence_ref: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class VajraAuditAndProvenance(VajraBase):
    __tablename__ = "audit_and_provenance"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("aud"))
    trace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    request_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    capability_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    dataset_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    actor: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    record_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False, default=utcnow)


# ---------------------------------------------------------------------------
# Pydantic Validation & Serialization Schemas
# ---------------------------------------------------------------------------

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.\-]{3,64}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SHA256_HEX_RE = re.compile(r"^[a-fA-F0-9]{64}$")


def _validate_non_negative_decimal(value: str, field_name: str) -> str:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid decimal number.") from exc
    if dec < 0:
        raise ValueError(f"{field_name} cannot be negative.")
    return str(value)


class WalletRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(..., min_length=3, max_length=64)
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=8, max_length=256)
    wallet_name: str = Field(default="primary", min_length=1, max_length=128)
    address: Optional[str] = Field(default=None, min_length=6, max_length=128)
    public_key: str = Field(..., min_length=16, max_length=4096)
    wallet_type: WalletType = Field(default=WalletType.STANDARD)
    encrypted_key_meta: Optional[str] = Field(default=None, max_length=8192)

    @field_validator("username")
    @classmethod
    def check_username(cls, v: str) -> str:
        v = v.strip()
        if not _USERNAME_RE.match(v):
            raise ValueError("username must be 3-64 alphanumeric, underscore, dot, or hyphen characters.")
        if v.lower().startswith("sso_"):
            raise ValueError("username prefix 'sso_' is reserved for verified SSO identities.")
        return v

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL_RE.match(v):
            raise ValueError("email must be a valid email address.")
        return v


class WalletLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class WalletSSOLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assertion_token: Optional[str] = Field(default=None, min_length=1, max_length=8192)


class WalletCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(..., min_length=1, max_length=64)
    wallet_name: str = Field(..., min_length=1, max_length=128)
    address: str = Field(..., min_length=6, max_length=128)
    public_key: str = Field(..., min_length=16, max_length=4096)
    wallet_type: WalletType = Field(default=WalletType.STANDARD)
    key_version: int = Field(default=1, ge=1)
    encrypted_key_meta: Optional[str] = Field(default=None, max_length=8192)


class TransactionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(..., min_length=1, max_length=64)
    wallet_id: str = Field(..., min_length=1, max_length=64)
    tx_hash: str = Field(..., min_length=8, max_length=128)
    type: str = Field(..., min_length=1, max_length=64)
    status: TransactionStatus = Field(default=TransactionStatus.PENDING)
    from_address: str = Field(..., min_length=6, max_length=128)
    to_address: str = Field(..., min_length=6, max_length=128)
    token_symbol: str = Field(..., min_length=1, max_length=32)
    amount: str = Field(..., min_length=1, max_length=64)
    fee: str = Field(default="0", min_length=1, max_length=64)
    nonce: int = Field(default=0, ge=0)
    block_height: Optional[int] = Field(default=None, ge=0)
    block_hash: Optional[str] = Field(default=None, max_length=128)

    @field_validator("amount")
    @classmethod
    def check_amount(cls, v: str) -> str:
        return _validate_non_negative_decimal(v, "amount")

    @field_validator("fee")
    @classmethod
    def check_fee(cls, v: str) -> str:
        return _validate_non_negative_decimal(v, "fee")


class TransactionStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: TransactionStatus
    block_height: Optional[int] = Field(default=None, ge=0)
    block_hash: Optional[str] = Field(default=None, max_length=128)


class PermissionOptOutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str = Field(..., min_length=8, max_length=128)
    requester: str = Field(..., min_length=1, max_length=128)
    scope: str = Field(..., min_length=1, max_length=256)
    state: PermissionState = Field(...)
    trace_id: str = Field(..., min_length=1, max_length=128)
    reason: Optional[str] = Field(default=None, max_length=512)
    evidence_ref: str = Field(..., min_length=8, max_length=256)


class AuditProvenanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(..., min_length=1, max_length=128)
    request_id: str = Field(..., min_length=1, max_length=128)
    capability_id: str = Field(..., min_length=1, max_length=128)
    dataset_id: str = Field(..., min_length=1, max_length=128)
    action: str = Field(..., min_length=1, max_length=64)
    actor: str = Field(..., min_length=1, max_length=128)
    content_digest: str = Field(..., min_length=64, max_length=64)
    record_count: int = Field(default=0, ge=0)
    status: str = Field(..., min_length=1, max_length=32)

    @field_validator("content_digest")
    @classmethod
    def check_content_digest(cls, v: str) -> str:
        if not _SHA256_HEX_RE.match(v):
            raise ValueError("content_digest must be a 64-character SHA-256 hex string.")
        return v.lower()


class VajraIntelligenceEventResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: List[Dict[str, Any]]
    next_cursor: Optional[str] = None
