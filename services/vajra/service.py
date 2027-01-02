"""
Repository and service layer for the `vajra` namespace inside BHIV MasterDB.

Handles all five entities:
  - users
  - wallets
  - transactions
  - permissions_optout (with fail-closed GRANT/USE/RESTRICT/REVOKE enforcement)
  - audit_and_provenance (with chained SHA-256 entry_hash integrity)

Uses SQLAlchemy 2.0 ORM with parameterized queries (SQL-injection safe) and
cursor-based pagination for read-only VAJRA Intelligence event retrieval.
"""
import base64
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets
import threading
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import and_, desc, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from services.vajra.models import (
    _EMAIL_RE,
    AuditProvenanceRequest,
    PermissionOptOutRequest,
    PermissionState,
    TransactionCreateRequest,
    TransactionStatus,
    TransactionStatusUpdateRequest,
    UserStatus,
    VajraAuditAndProvenance,
    VajraPermissionOptOut,
    VajraTransaction,
    VajraUser,
    VajraWallet,
    WalletCreateRequest,
    WalletLoginRequest,
    WalletRegisterRequest,
    WalletStatus,
    new_id,
    utcnow,
)
from services.startup_config import is_ephemeral_db_url, sanitize_db_url
from services.vajra.schema import configure_vajra_engine, is_production_env, migrate_vajra_schema
from services.vajra.security import (
    compute_audit_entry_hash,
    hash_password,
    validate_evidence_ref,
    validate_no_plaintext_private_key,
    validate_no_raw_pii,
    verify_password,
)


class VajraConflictError(ValueError):
    """Raised on unique constraint conflicts (username, address, tx_hash)."""


class VajraNotFoundError(LookupError):
    """Raised when a requested VAJRA entity does not exist."""


class VajraAuthenticationError(PermissionError):
    """Raised when wallet login credentials are invalid or user is inactive."""


class VajraPermissionDeniedError(PermissionError):
    """Raised when fail-closed permission/opt-out verification denies usage."""


def _encode_cursor(created_at: datetime, row_id: str) -> str:
    payload = json.dumps({"ts": created_at.isoformat(), "id": row_id}).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(cursor: str) -> Tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        data = json.loads(raw)
        ts = datetime.fromisoformat(data["ts"])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts, str(data["id"])
    except Exception as exc:
        raise ValueError("Invalid pagination cursor.") from exc


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


class VajraRepositoryService:
    """Centralized data-access and business-logic service for `vajra` tables."""

    def __init__(self, database_url: str = "sqlite:///:memory:") -> None:
        if is_production_env() and is_ephemeral_db_url(database_url):
            raise RuntimeError(
                f"VAJRA repository cannot use ephemeral database '{sanitize_db_url(database_url)}' in production mode."
            )
        self.database_url = database_url
        self._engine = configure_vajra_engine(database_url)
        migrate_vajra_schema(self._engine)
        self._audit_lock = threading.Lock()

    def ping(self) -> bool:
        with self._engine.connect() as conn:
            conn.execute(select(1))
        return True

    # ------------------------------------------------------------------
    # Users & Wallet Registration / Login
    # ------------------------------------------------------------------

    def register_wallet_user(self, req: WalletRegisterRequest) -> Dict[str, Any]:
        validate_no_plaintext_private_key(req.public_key, req.encrypted_key_meta)
        pw_hash, pw_salt = hash_password(req.password)
        now = utcnow()
        user_id = new_id("usr")
        wallet_id = new_id("wal")
        address = (
            req.address.strip()
            if req.address
            else f"vajra1{hashlib.sha256(req.public_key.encode('utf-8')).hexdigest()[:38]}"
        )

        user = VajraUser(
            id=user_id,
            username=req.username,
            email=req.email,
            password_hash=pw_hash,
            password_salt=pw_salt,
            status=UserStatus.ACTIVE.value,
            created_at=now,
            updated_at=now,
            last_login_at=None,
        )
        wallet = VajraWallet(
            id=wallet_id,
            user_id=user_id,
            wallet_name=req.wallet_name,
            address=address,
            public_key=req.public_key,
            wallet_type=req.wallet_type.value,
            status=WalletStatus.ACTIVE.value,
            key_version=1,
            encrypted_key_meta=req.encrypted_key_meta,
            created_at=now,
            updated_at=now,
        )
        with Session(self._engine) as session:
            session.add(user)
            session.add(wallet)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise VajraConflictError(
                    "Username or wallet address already exists."
                ) from exc
            return {
                "user": self._user_to_dict(user),
                "wallet": self._wallet_to_dict(wallet),
            }

    def authenticate_wallet_user(self, req: WalletLoginRequest) -> Dict[str, Any]:
        with Session(self._engine) as session:
            user = session.execute(
                select(VajraUser).where(VajraUser.username == req.username.strip())
            ).scalar_one_or_none()
            if user is None or not verify_password(req.password, user.password_hash, user.password_salt):
                raise VajraAuthenticationError("Invalid username or password.")
            if user.status != UserStatus.ACTIVE.value:
                raise VajraAuthenticationError(f"User account is {user.status}.")
            now = utcnow()
            user.last_login_at = now
            user.updated_at = now
            session.commit()
            wallets = session.execute(
                select(VajraWallet).where(VajraWallet.user_id == user.id)
            ).scalars().all()
            return {
                "user": self._user_to_dict(user),
                "wallets": [self._wallet_to_dict(w) for w in wallets],
            }

    def get_user(self, user_id: str) -> Dict[str, Any]:
        with Session(self._engine) as session:
            user = session.get(VajraUser, user_id)
            if user is None:
                raise VajraNotFoundError(f"User '{user_id}' not found.")
            return self._user_to_dict(user)

    def get_user_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        with Session(self._engine) as session:
            user = session.execute(
                select(VajraUser).where(VajraUser.username == username.strip())
            ).scalar_one_or_none()
            return self._user_to_dict(user) if user is not None else None

    @staticmethod
    def _derive_sso_username(provider: str, provider_subject: str) -> str:
        digest = hashlib.sha256(f"{provider}:{provider_subject}".encode("utf-8")).hexdigest()[:12]
        cleaned = re.sub(r"[^a-zA-Z0-9_.\-]", "_", provider_subject).strip("._-")[:32]
        return f"sso_{cleaned}_{digest}" if cleaned else f"sso_{digest}"

    def sync_sso_user(self, claims: Dict[str, Any]) -> Dict[str, Any]:
        """Find or provision a `vajra.users` account strictly by immutable Pravesh `user_id`."""
        user_id_claim = str(claims.get("user_id") or "").strip()
        email_claim = str(claims.get("email") or "").strip().lower()
        if not user_id_claim:
            raise VajraAuthenticationError("Pravesh SSO payload is missing immutable user_id.")

        derived_username = self._derive_sso_username("pravesh", user_id_claim)
        now = utcnow()
        with Session(self._engine) as session:
            user = session.execute(
                select(VajraUser).where(VajraUser.username == derived_username)
            ).scalar_one_or_none()

            if user is not None:
                if user.status != UserStatus.ACTIVE.value:
                    raise VajraAuthenticationError(f"User account is {user.status}.")
                if email_claim and _EMAIL_RE.match(email_claim):
                    user.email = email_claim
                user.last_login_at = now
                user.updated_at = now
                session.commit()
            else:
                pw_hash, pw_salt = hash_password(secrets.token_urlsafe(32))
                user = VajraUser(
                    id=new_id("usr"),
                    username=derived_username,
                    email=email_claim or f"{derived_username}@sso.vajra.local",
                    password_hash=pw_hash,
                    password_salt=pw_salt,
                    status=UserStatus.ACTIVE.value,
                    created_at=now,
                    updated_at=now,
                    last_login_at=now,
                )
                session.add(user)
                try:
                    session.commit()
                except IntegrityError as exc:
                    session.rollback()
                    raise VajraConflictError("SSO user provisioning conflict.") from exc

            wallets = session.execute(
                select(VajraWallet).where(VajraWallet.user_id == user.id)
            ).scalars().all()
            return {
                "user": self._user_to_dict(user),
                "wallets": [self._wallet_to_dict(w) for w in wallets],
            }

    def list_users(self, limit: int = 50) -> List[Dict[str, Any]]:
        with Session(self._engine) as session:
            rows = session.execute(
                select(VajraUser).order_by(desc(VajraUser.created_at)).limit(limit)
            ).scalars().all()
            return [self._user_to_dict(u) for u in rows]

    # ------------------------------------------------------------------
    # Wallets
    # ------------------------------------------------------------------

    def create_wallet(self, req: WalletCreateRequest) -> Dict[str, Any]:
        validate_no_plaintext_private_key(req.public_key, req.encrypted_key_meta)
        now = utcnow()
        with Session(self._engine) as session:
            user = session.get(VajraUser, req.user_id)
            if user is None:
                raise VajraNotFoundError(f"User '{req.user_id}' not found.")
            wallet = VajraWallet(
                id=new_id("wal"),
                user_id=req.user_id,
                wallet_name=req.wallet_name,
                address=req.address.strip(),
                public_key=req.public_key,
                wallet_type=req.wallet_type.value,
                status=WalletStatus.ACTIVE.value,
                key_version=req.key_version,
                encrypted_key_meta=req.encrypted_key_meta,
                created_at=now,
                updated_at=now,
            )
            session.add(wallet)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise VajraConflictError("Wallet address already exists.") from exc
            return self._wallet_to_dict(wallet)

    def get_wallet(self, wallet_id: str) -> Dict[str, Any]:
        with Session(self._engine) as session:
            wallet = session.get(VajraWallet, wallet_id)
            if wallet is None:
                raise VajraNotFoundError(f"Wallet '{wallet_id}' not found.")
            return self._wallet_to_dict(wallet)

    def list_wallets_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        with Session(self._engine) as session:
            rows = session.execute(
                select(VajraWallet).where(VajraWallet.user_id == user_id).order_by(desc(VajraWallet.created_at))
            ).scalars().all()
            return [self._wallet_to_dict(w) for w in rows]

    # ------------------------------------------------------------------
    # Transactions
    # ------------------------------------------------------------------

    def create_transaction(self, req: TransactionCreateRequest) -> Dict[str, Any]:
        now = utcnow()
        completed_at = now if req.status == TransactionStatus.COMPLETED else None
        with Session(self._engine) as session:
            if session.get(VajraUser, req.user_id) is None:
                raise VajraNotFoundError(f"User '{req.user_id}' not found.")
            wallet = session.get(VajraWallet, req.wallet_id)
            if wallet is None:
                raise VajraNotFoundError(f"Wallet '{req.wallet_id}' not found.")
            if wallet.user_id != req.user_id:
                raise VajraPermissionDeniedError("Wallet does not belong to the specified user.")
            tx = VajraTransaction(
                id=new_id("tx"),
                user_id=req.user_id,
                wallet_id=req.wallet_id,
                tx_hash=req.tx_hash.strip(),
                type=req.type.strip(),
                status=req.status.value,
                from_address=req.from_address.strip(),
                to_address=req.to_address.strip(),
                token_symbol=req.token_symbol.strip().upper(),
                amount=req.amount,
                fee=req.fee,
                nonce=req.nonce,
                block_height=req.block_height,
                block_hash=req.block_hash,
                created_at=now,
                completed_at=completed_at,
            )
            session.add(tx)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise VajraConflictError("Transaction hash already exists.") from exc
            return self._tx_to_dict(tx)

    def update_transaction_status(self, tx_id: str, req: TransactionStatusUpdateRequest) -> Dict[str, Any]:
        with Session(self._engine) as session:
            tx = session.get(VajraTransaction, tx_id)
            if tx is None:
                raise VajraNotFoundError(f"Transaction '{tx_id}' not found.")
            tx.status = req.status.value
            if req.block_height is not None:
                tx.block_height = req.block_height
            if req.block_hash is not None:
                tx.block_hash = req.block_hash
            if req.status in (TransactionStatus.COMPLETED, TransactionStatus.FAILED):
                tx.completed_at = utcnow()
            session.commit()
            return self._tx_to_dict(tx)

    def get_transaction(self, tx_id: str) -> Dict[str, Any]:
        with Session(self._engine) as session:
            tx = session.get(VajraTransaction, tx_id)
            if tx is None:
                raise VajraNotFoundError(f"Transaction '{tx_id}' not found.")
            return self._tx_to_dict(tx)

    def list_transactions(
        self,
        wallet_id: Optional[str] = None,
        user_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        with Session(self._engine) as session:
            stmt = select(VajraTransaction)
            if wallet_id:
                stmt = stmt.where(VajraTransaction.wallet_id == wallet_id)
            if user_id:
                stmt = stmt.where(VajraTransaction.user_id == user_id)
            if status:
                stmt = stmt.where(VajraTransaction.status == status)
            stmt = stmt.order_by(desc(VajraTransaction.created_at)).limit(limit)
            rows = session.execute(stmt).scalars().all()
            return [self._tx_to_dict(t) for t in rows]

    # ------------------------------------------------------------------
    # Permissions / Opt-Out (Fail-Closed)
    # ------------------------------------------------------------------

    def upsert_permission(self, req: PermissionOptOutRequest, permission_id: Optional[str] = None) -> Dict[str, Any]:
        validate_no_raw_pii(req.subject, req.reason)
        validate_evidence_ref(req.evidence_ref)
        now = utcnow()
        pid = permission_id or new_id("perm")
        with Session(self._engine) as session:
            existing = session.execute(
                select(VajraPermissionOptOut).where(
                    and_(
                        VajraPermissionOptOut.subject == req.subject,
                        VajraPermissionOptOut.requester == req.requester,
                        VajraPermissionOptOut.scope == req.scope,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                existing.state = req.state.value
                existing.trace_id = req.trace_id
                existing.reason = req.reason
                existing.evidence_ref = req.evidence_ref
                existing.updated_at = now
                session.commit()
                return self._perm_to_dict(existing)

            record = VajraPermissionOptOut(
                permission_id=pid,
                subject=req.subject,
                requester=req.requester,
                scope=req.scope,
                state=req.state.value,
                trace_id=req.trace_id,
                reason=req.reason,
                evidence_ref=req.evidence_ref,
                created_at=now,
                updated_at=now,
            )
            session.add(record)
            session.commit()
            return self._perm_to_dict(record)

    def get_permission_status(self, subject: str, requester: str, scope: str) -> Dict[str, Any]:
        """Fail-closed permission lookup."""
        with Session(self._engine) as session:
            record = session.execute(
                select(VajraPermissionOptOut).where(
                    and_(
                        VajraPermissionOptOut.subject == subject,
                        VajraPermissionOptOut.requester == requester,
                        VajraPermissionOptOut.scope == scope,
                    )
                )
            ).scalar_one_or_none()
            if record is None:
                return {
                    "allowed": False,
                    "state": "DENY_NOT_FOUND",
                    "subject": subject,
                    "requester": requester,
                    "scope": scope,
                    "reason": "No matching permission record found (fail-closed).",
                }
            allowed = record.state in (PermissionState.GRANT.value, PermissionState.USE.value)
            data = self._perm_to_dict(record)
            data["allowed"] = allowed
            return data

    def verify_permission_or_raise(self, subject: str, requester: str, scope: str) -> Dict[str, Any]:
        status_info = self.get_permission_status(subject=subject, requester=requester, scope=scope)
        if not status_info["allowed"]:
            raise VajraPermissionDeniedError(
                f"Access denied for subject='{subject}', requester='{requester}', scope='{scope}' "
                f"(state={status_info['state']})."
            )
        return status_info

    def list_permissions(
        self,
        subject: Optional[str] = None,
        requester: Optional[str] = None,
        state: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        with Session(self._engine) as session:
            stmt = select(VajraPermissionOptOut)
            if subject:
                stmt = stmt.where(VajraPermissionOptOut.subject == subject)
            if requester:
                stmt = stmt.where(VajraPermissionOptOut.requester == requester)
            if state:
                stmt = stmt.where(VajraPermissionOptOut.state == state)
            stmt = stmt.order_by(desc(VajraPermissionOptOut.updated_at)).limit(limit)
            rows = session.execute(stmt).scalars().all()
            return [self._perm_to_dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Audit & Provenance (SHA-256 Chained)
    # ------------------------------------------------------------------

    def record_audit_provenance(self, req: AuditProvenanceRequest) -> Dict[str, Any]:
        with self._audit_lock:
            now = utcnow()
            created_iso = now.isoformat()
            with Session(self._engine) as session:
                last_entry = session.execute(
                    select(VajraAuditAndProvenance).order_by(
                        desc(VajraAuditAndProvenance.created_at),
                        desc(VajraAuditAndProvenance.id),
                    ).limit(1)
                ).scalar_one_or_none()
                prev_hash = last_entry.entry_hash if last_entry is not None else ("0" * 64)
                entry_hash = compute_audit_entry_hash(
                    previous_hash=prev_hash,
                    trace_id=req.trace_id,
                    request_id=req.request_id,
                    capability_id=req.capability_id,
                    dataset_id=req.dataset_id,
                    action=req.action,
                    actor=req.actor,
                    content_digest=req.content_digest,
                    record_count=req.record_count,
                    status=req.status,
                    created_at_iso=created_iso,
                )
                row = VajraAuditAndProvenance(
                    id=new_id("aud"),
                    trace_id=req.trace_id,
                    request_id=req.request_id,
                    capability_id=req.capability_id,
                    dataset_id=req.dataset_id,
                    action=req.action,
                    actor=req.actor,
                    content_digest=req.content_digest,
                    entry_hash=entry_hash,
                    record_count=req.record_count,
                    status=req.status,
                    created_at=now,
                )
                session.add(row)
                session.commit()
                return self._audit_to_dict(row)

    def list_audit_provenance(
        self, trace_id: Optional[str] = None, actor: Optional[str] = None, limit: int = 50
    ) -> List[Dict[str, Any]]:
        with Session(self._engine) as session:
            stmt = select(VajraAuditAndProvenance)
            if trace_id:
                stmt = stmt.where(VajraAuditAndProvenance.trace_id == trace_id)
            if actor:
                stmt = stmt.where(VajraAuditAndProvenance.actor == actor)
            stmt = stmt.order_by(desc(VajraAuditAndProvenance.created_at), desc(VajraAuditAndProvenance.id)).limit(limit)
            rows = session.execute(stmt).scalars().all()
            return [self._audit_to_dict(r) for r in rows]

    def verify_audit_chain(self) -> Dict[str, Any]:
        """Verify the chained SHA-256 entry_hash integrity of all audit_and_provenance rows."""
        with Session(self._engine) as session:
            rows = session.execute(
                select(VajraAuditAndProvenance).order_by(
                    VajraAuditAndProvenance.created_at.asc(),
                    VajraAuditAndProvenance.id.asc(),
                )
            ).scalars().all()
            prev_hash = "0" * 64
            for idx, row in enumerate(rows):
                expected = compute_audit_entry_hash(
                    previous_hash=prev_hash,
                    trace_id=row.trace_id,
                    request_id=row.request_id,
                    capability_id=row.capability_id,
                    dataset_id=row.dataset_id,
                    action=row.action,
                    actor=row.actor,
                    content_digest=row.content_digest,
                    record_count=row.record_count,
                    status=row.status,
                    created_at_iso=_iso(row.created_at) or "",
                )
                if row.entry_hash != expected:
                    return {
                        "valid": False,
                        "checked_count": idx + 1,
                        "broken_at_id": row.id,
                        "expected_entry_hash": expected,
                        "actual_entry_hash": row.entry_hash,
                    }
                prev_hash = row.entry_hash
            return {
                "valid": True,
                "checked_count": len(rows),
                "head_hash": prev_hash,
            }

    # ------------------------------------------------------------------
    # VAJRA Intelligence Read-Only Event Retrieval (Cursor Pagination)
    # ------------------------------------------------------------------

    def get_intelligence_events(
        self,
        cursor: Optional[str] = None,
        limit: int = 20,
        trace_id: Optional[str] = None,
        action: Optional[str] = None,
        allowed_actors: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Read-only cursor-paginated event retrieval from audit_and_provenance."""
        limit = max(1, min(limit, 100))
        with Session(self._engine) as session:
            stmt = select(VajraAuditAndProvenance)
            if trace_id:
                stmt = stmt.where(VajraAuditAndProvenance.trace_id == trace_id)
            if action:
                stmt = stmt.where(VajraAuditAndProvenance.action == action)
            if allowed_actors is not None:
                clean_actors = [a for a in allowed_actors if a]
                if not clean_actors:
                    return {"events": [], "next_cursor": None}
                stmt = stmt.where(VajraAuditAndProvenance.actor.in_(clean_actors))
            if cursor:
                cursor_ts, cursor_id = _decode_cursor(cursor)
                stmt = stmt.where(
                    or_(
                        VajraAuditAndProvenance.created_at < cursor_ts,
                        and_(
                            VajraAuditAndProvenance.created_at == cursor_ts,
                            VajraAuditAndProvenance.id < cursor_id,
                        ),
                    )
                )
            stmt = stmt.order_by(
                desc(VajraAuditAndProvenance.created_at),
                desc(VajraAuditAndProvenance.id),
            ).limit(limit + 1)

            rows = list(session.execute(stmt).scalars().all())
            has_more = len(rows) > limit
            page_rows = rows[:limit]
            next_cursor = (
                _encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
                if has_more and page_rows
                else None
            )
            return {
                "events": [self._audit_to_event_dict(r) for r in page_rows],
                "next_cursor": next_cursor,
            }

    # ------------------------------------------------------------------
    # Serializers (never expose password_hash or password_salt)
    # ------------------------------------------------------------------

    @staticmethod
    def _user_to_dict(u: VajraUser) -> Dict[str, Any]:
        return {
            "id": u.id,
            "username": u.username,
            "email": u.email,
            "status": u.status,
            "created_at": _iso(u.created_at),
            "updated_at": _iso(u.updated_at),
            "last_login_at": _iso(u.last_login_at),
        }

    @staticmethod
    def _wallet_to_dict(w: VajraWallet) -> Dict[str, Any]:
        return {
            "id": w.id,
            "user_id": w.user_id,
            "wallet_name": w.wallet_name,
            "address": w.address,
            "public_key": w.public_key,
            "wallet_type": w.wallet_type,
            "status": w.status,
            "key_version": w.key_version,
            "encrypted_key_meta": w.encrypted_key_meta,
            "created_at": _iso(w.created_at),
            "updated_at": _iso(w.updated_at),
        }

    @staticmethod
    def _tx_to_dict(t: VajraTransaction) -> Dict[str, Any]:
        return {
            "id": t.id,
            "user_id": t.user_id,
            "wallet_id": t.wallet_id,
            "tx_hash": t.tx_hash,
            "type": t.type,
            "status": t.status,
            "from_address": t.from_address,
            "to_address": t.to_address,
            "token_symbol": t.token_symbol,
            "amount": t.amount,
            "fee": t.fee,
            "nonce": t.nonce,
            "block_height": t.block_height,
            "block_hash": t.block_hash,
            "created_at": _iso(t.created_at),
            "completed_at": _iso(t.completed_at),
        }

    @staticmethod
    def _perm_to_dict(p: VajraPermissionOptOut) -> Dict[str, Any]:
        return {
            "permission_id": p.permission_id,
            "subject": p.subject,
            "requester": p.requester,
            "scope": p.scope,
            "state": p.state,
            "trace_id": p.trace_id,
            "reason": p.reason,
            "evidence_ref": p.evidence_ref,
            "created_at": _iso(p.created_at),
            "updated_at": _iso(p.updated_at),
        }

    @staticmethod
    def _audit_to_dict(a: VajraAuditAndProvenance) -> Dict[str, Any]:
        return {
            "id": a.id,
            "trace_id": a.trace_id,
            "request_id": a.request_id,
            "capability_id": a.capability_id,
            "dataset_id": a.dataset_id,
            "action": a.action,
            "actor": a.actor,
            "content_digest": a.content_digest,
            "entry_hash": a.entry_hash,
            "record_count": a.record_count,
            "status": a.status,
            "created_at": _iso(a.created_at),
        }

    @staticmethod
    def _audit_to_event_dict(a: VajraAuditAndProvenance) -> Dict[str, Any]:
        return {
            "event_id": a.id,
            "trace_id": a.trace_id,
            "request_id": a.request_id,
            "capability_id": a.capability_id,
            "dataset_id": a.dataset_id,
            "action": a.action,
            "actor": a.actor,
            "content_digest": a.content_digest,
            "entry_hash": a.entry_hash,
            "record_count": a.record_count,
            "status": a.status,
            "created_at": _iso(a.created_at),
        }
