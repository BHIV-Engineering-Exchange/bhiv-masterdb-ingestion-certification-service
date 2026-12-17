"""Database-backed atomic replay protection for Sarathi v1.5 capability tokens."""
from __future__ import annotations

import os
import threading
import time
from typing import Optional

from sqlalchemy import Column, Float, MetaData, String, Table, create_engine, delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from services.vajra.schema import resolve_vajra_database_url


class SarathiReplayError(Exception):
    """Raised when a Sarathi token jti or write decision sub is replayed."""


class SarathiReplayStorageError(RuntimeError):
    """Raised when persistent replay storage is unavailable (fail closed)."""


_METADATA = MetaData()

SARATHI_CONSUMED_TOKENS = Table(
    "sarathi_consumed_tokens",
    _METADATA,
    Column("jti", String(255), primary_key=True),
    Column("evaluator_id", String(255), nullable=False),
    Column("expires_at", Float, nullable=False),
    Column("consumed_at", Float, nullable=False),
)

SARATHI_WRITE_DECISIONS = Table(
    "sarathi_write_decisions",
    _METADATA,
    Column("decision_sub_lower", String(255), primary_key=True),
    Column("jti", String(255), nullable=False),
    Column("evaluator_id", String(255), nullable=False),
    Column("consumed_at", Float, nullable=False),
)


def ensure_sarathi_replay_schema(engine: Engine) -> None:
    """Idempotently create Sarathi replay protection tables."""
    try:
        _METADATA.create_all(engine)
    except SQLAlchemyError as exc:
        raise SarathiReplayStorageError(f"Unable to initialize Sarathi replay schema: {exc}") from exc


class SarathiReplayStore:
    """Persistent, atomic insert-if-absent replay protection store."""

    def __init__(self, database_url: Optional[str] = None) -> None:
        resolved_url = database_url or resolve_vajra_database_url(
            database_url=os.environ.get("MASTERDB_DATABASE_URL"),
            storage_dir=os.environ.get("MASTERDB_STORAGE_DIR"),
        )
        self.database_url = resolved_url
        connect_args = {}
        if resolved_url.startswith("sqlite"):
            connect_args = {"check_same_thread": False, "timeout": 30}
            if resolved_url.startswith("sqlite:///"):
                db_file = resolved_url[len("sqlite:///"):]
                if db_file and db_file != ":memory:":
                    os.makedirs(os.path.dirname(os.path.abspath(db_file)), exist_ok=True)
        try:
            self._engine = create_engine(resolved_url, future=True, connect_args=connect_args)
            ensure_sarathi_replay_schema(self._engine)
        except SarathiReplayStorageError:
            raise
        except Exception as exc:
            raise SarathiReplayStorageError(f"Replay store initialization failed: {exc}") from exc

    def consume_token(
        self,
        jti: str,
        decision_sub: str,
        evaluator_id: str,
        expires_at: float,
        is_write: bool = False,
        now: Optional[float] = None,
    ) -> None:
        """Atomically record jti (and lowercase decision_sub for writes) before any side effect."""
        if not jti or not str(jti).strip():
            raise SarathiReplayError("Missing jti for replay protection.")
        if not decision_sub or not str(decision_sub).strip():
            raise SarathiReplayError("Missing decision sub for replay protection.")
        if not evaluator_id or not str(evaluator_id).strip():
            raise SarathiReplayError("Missing evaluator_id for replay protection.")

        now_ts = time.time() if now is None else float(now)
        norm_jti = str(jti).strip()
        norm_sub_lower = str(decision_sub).strip().lower()
        norm_eval = str(evaluator_id).strip()

        try:
            with self._engine.begin() as conn:
                try:
                    conn.execute(
                        SARATHI_CONSUMED_TOKENS.insert().values(
                            jti=norm_jti,
                            evaluator_id=norm_eval,
                            expires_at=float(expires_at),
                            consumed_at=now_ts,
                        )
                    )
                except IntegrityError as exc:
                    raise SarathiReplayError("Token jti replay detected.") from exc

                if is_write:
                    try:
                        conn.execute(
                            SARATHI_WRITE_DECISIONS.insert().values(
                                decision_sub_lower=norm_sub_lower,
                                jti=norm_jti,
                                evaluator_id=norm_eval,
                                consumed_at=now_ts,
                            )
                        )
                    except IntegrityError as exc:
                        raise SarathiReplayError("Write decision sub replay detected.") from exc
        except SarathiReplayError:
            raise
        except SQLAlchemyError as exc:
            raise SarathiReplayStorageError(f"Replay store unavailable: {exc}") from exc

    def record_write_decision(
        self,
        decision_sub: str,
        jti: str,
        evaluator_id: str,
        now: Optional[float] = None,
    ) -> None:
        """Atomically record lowercase decision_sub for write routes, rejecting replays."""
        if not decision_sub or not str(decision_sub).strip():
            raise SarathiReplayError("Missing decision sub for write replay protection.")
        if not jti or not str(jti).strip():
            raise SarathiReplayError("Missing jti for write replay protection.")
        if not evaluator_id or not str(evaluator_id).strip():
            raise SarathiReplayError("Missing evaluator_id for write replay protection.")

        now_ts = time.time() if now is None else float(now)
        norm_sub_lower = str(decision_sub).strip().lower()
        try:
            with self._engine.begin() as conn:
                try:
                    conn.execute(
                        SARATHI_WRITE_DECISIONS.insert().values(
                            decision_sub_lower=norm_sub_lower,
                            jti=str(jti).strip(),
                            evaluator_id=str(evaluator_id).strip(),
                            consumed_at=now_ts,
                        )
                    )
                except IntegrityError as exc:
                    raise SarathiReplayError("Write decision sub replay detected.") from exc
        except SarathiReplayError:
            raise
        except SQLAlchemyError as exc:
            raise SarathiReplayStorageError(f"Replay store unavailable: {exc}") from exc

    def is_write_decision_consumed(self, decision_sub: str) -> bool:
        """Return True if the lowercase decision_sub has already been recorded for a write."""
        if not decision_sub or not str(decision_sub).strip():
            return False
        norm_sub_lower = str(decision_sub).strip().lower()
        with self._engine.connect() as conn:
            row = conn.execute(
                select(SARATHI_WRITE_DECISIONS.c.decision_sub_lower).where(
                    SARATHI_WRITE_DECISIONS.c.decision_sub_lower == norm_sub_lower
                )
            ).first()
            return row is not None

    def is_jti_consumed(self, jti: str) -> bool:
        try:
            with self._engine.connect() as conn:
                row = conn.execute(
                    select(SARATHI_CONSUMED_TOKENS.c.jti).where(SARATHI_CONSUMED_TOKENS.c.jti == jti.strip())
                ).first()
                return row is not None
        except SQLAlchemyError as exc:
            raise SarathiReplayStorageError(f"Replay store query failed: {exc}") from exc

    def purge_expired_jtis(self, now: Optional[float] = None) -> int:
        """Delete expired jti records (expires_at < now). Write decision records are retained."""
        cutoff = time.time() if now is None else float(now)
        try:
            with self._engine.begin() as conn:
                res = conn.execute(
                    delete(SARATHI_CONSUMED_TOKENS).where(SARATHI_CONSUMED_TOKENS.c.expires_at < cutoff)
                )
                return int(res.rowcount or 0)
        except SQLAlchemyError as exc:
            raise SarathiReplayStorageError(f"Replay store cleanup failed: {exc}") from exc


_STORE_LOCK = threading.Lock()
_DEFAULT_REPLAY_STORE: Optional[SarathiReplayStore] = None
_DEFAULT_REPLAY_URL: Optional[str] = None


def get_sarathi_replay_store() -> SarathiReplayStore:
    """Return process-wide SarathiReplayStore, rebinding if env database URL changed."""
    global _DEFAULT_REPLAY_STORE, _DEFAULT_REPLAY_URL
    target_url = resolve_vajra_database_url(
        database_url=os.environ.get("MASTERDB_DATABASE_URL"),
        storage_dir=os.environ.get("MASTERDB_STORAGE_DIR"),
    )
    with _STORE_LOCK:
        if _DEFAULT_REPLAY_STORE is None or _DEFAULT_REPLAY_URL != target_url:
            _DEFAULT_REPLAY_STORE = SarathiReplayStore(database_url=target_url)
            _DEFAULT_REPLAY_URL = target_url
        return _DEFAULT_REPLAY_STORE
