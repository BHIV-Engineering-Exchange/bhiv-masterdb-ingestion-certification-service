"""Shared SQLAlchemy Engine & Connection Pool Manager for MASTERDB.

Consolidates engine creation across SqlArtifactStore, VajraRepositoryService,
CmoWorkflowService, and SarathiReplayStore so all services targeting the same
MASTERDB_DATABASE_URL share a single bounded, pre-pinged connection pool per
worker process instead of creating 20+ independent unpooled engines.

Design & safety invariants:
- Persistent URLs (PostgreSQL, file-backed SQLite) are cached canonically by
  exact database URL and reused across all stores in the process.
- Ephemeral/in-memory URLs (`sqlite:///:memory:`, `mode=memory`) are NEVER
  cached, preserving strict isolation between tests.
- `schema_translate_map` (used for SQLite schema mapping in `vajra` and `cmo`)
  is applied via `engine.execution_options(...)`, which shares the underlying
  SQLAlchemy connection pool with the base engine.
- Pool parameters are configurable via environment variables with safe defaults
  tuned for PostgreSQL 16 (default `max_connections=100`).
- Zero credentials or raw DSNs are ever returned from summary helpers.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from sqlalchemy import MetaData, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

from services.startup_config import is_ephemeral_db_url, sanitize_db_url

logger = logging.getLogger("masterdb.db_engine")

_LOCK = threading.RLock()
_SHARED_ENGINES: Dict[str, Engine] = {}
_INITIALIZED_METADATA: set[Tuple[str, str]] = set()


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        logger.warning("Invalid integer for %s; using default %d.", name, default)
        return default


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    if not database_url.startswith("sqlite:///"):
        return
    db_file = database_url[len("sqlite:///"):]
    if "?" in db_file:
        db_file = db_file.split("?", 1)[0]
    if db_file and db_file != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(db_file)), exist_ok=True)


def _create_configured_engine(database_url: str) -> Engine:
    is_sqlite = database_url.strip().lower().startswith("sqlite")
    if is_sqlite:
        _ensure_sqlite_parent_dir(database_url)
        connect_args: Dict[str, Any] = {"check_same_thread": False, "timeout": 30}
        if is_ephemeral_db_url(database_url):
            return create_engine(
                database_url,
                future=True,
                connect_args=connect_args,
                poolclass=StaticPool,
            )
        return create_engine(
            database_url,
            future=True,
            connect_args=connect_args,
            pool_pre_ping=True,
        )

    pool_size = _env_int("MASTERDB_DB_POOL_SIZE", 5, minimum=1)
    max_overflow = _env_int("MASTERDB_DB_MAX_OVERFLOW", 10, minimum=0)
    pool_timeout = _env_int("MASTERDB_DB_POOL_TIMEOUT_SECONDS", 30, minimum=1)
    pool_recycle = _env_int("MASTERDB_DB_POOL_RECYCLE_SECONDS", 1800, minimum=60)
    connect_timeout = _env_int("MASTERDB_DB_CONNECT_TIMEOUT_SECONDS", 10, minimum=1)

    return create_engine(
        database_url,
        future=True,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_recycle=pool_recycle,
        connect_args={"connect_timeout": connect_timeout},
    )


def get_shared_engine(
    database_url: str,
    *,
    schema_translate_map: Optional[Dict[Optional[str], Optional[str]]] = None,
) -> Engine:
    """Return a shared, pooled SQLAlchemy Engine for `database_url`.

    Ephemeral/in-memory URLs are never cached so isolated test instances never
    share state. When `schema_translate_map` is provided, an `execution_options`
    view sharing the exact same underlying pool is returned.
    """
    normalized_url = str(database_url).strip()
    if is_ephemeral_db_url(normalized_url):
        engine = _create_configured_engine(normalized_url)
        if schema_translate_map:
            return engine.execution_options(schema_translate_map=schema_translate_map)
        return engine

    with _LOCK:
        base_engine = _SHARED_ENGINES.get(normalized_url)
        if base_engine is None:
            base_engine = _create_configured_engine(normalized_url)
            _SHARED_ENGINES[normalized_url] = base_engine
            logger.info(
                "Initialized shared SQLAlchemy engine (dialect=%s, target=%s).",
                base_engine.dialect.name,
                _safe_target_label(normalized_url),
            )

    if schema_translate_map:
        return base_engine.execution_options(schema_translate_map=schema_translate_map)
    return base_engine


def run_create_all_once(engine: Engine, metadata: MetaData, schema_key: str) -> None:
    """Execute `metadata.create_all(engine)` once per cached URL + schema_key.

    For uncached ephemeral engines, always executes `create_all`.
    """
    url_str = engine.url.render_as_string(hide_password=False)
    if is_ephemeral_db_url(url_str):
        metadata.create_all(engine)
        return

    cache_key = (url_str.strip(), schema_key)
    with _LOCK:
        if cache_key in _INITIALIZED_METADATA:
            return
        metadata.create_all(engine)
        _INITIALIZED_METADATA.add(cache_key)


def _safe_target_label(database_url: str) -> str:
    try:
        parsed = urlparse(database_url)
        if parsed.scheme.startswith("sqlite"):
            return "sqlite-file"
        host = parsed.hostname or "unknown"
        port = f":{parsed.port}" if parsed.port else ""
        db_name = (parsed.path or "").lstrip("/") or "unknown"
        return f"{parsed.scheme}://{host}{port}/{db_name}"
    except Exception:
        return sanitize_db_url(database_url)


def get_engine_pool_summary() -> Dict[str, Any]:
    """Return secret-free pool utilization metrics for cached shared engines."""
    with _LOCK:
        entries = []
        for url_str, engine in _SHARED_ENGINES.items():
            pool = engine.pool
            info: Dict[str, Any] = {
                "dialect": engine.dialect.name,
                "pool_class": type(pool).__name__,
            }
            for attr in ("size", "checkedout", "overflow", "checkedin"):
                fn = getattr(pool, attr, None)
                if callable(fn):
                    try:
                        info[attr] = int(fn())
                    except Exception:
                        pass
            entries.append(info)
        return {
            "shared_engine_count": len(entries),
            "pools": entries,
        }


def dispose_all_engines() -> int:
    """Dispose all cached shared engines and reset metadata initialization cache."""
    with _LOCK:
        count = len(_SHARED_ENGINES)
        for engine in _SHARED_ENGINES.values():
            try:
                engine.dispose()
            except Exception as exc:
                logger.warning("Error disposing shared SQLAlchemy engine: %s", exc)
        _SHARED_ENGINES.clear()
        _INITIALIZED_METADATA.clear()
        return count
