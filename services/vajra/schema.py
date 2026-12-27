"""
Idempotent schema/namespace setup and SQLAlchemy engine configuration for
the `vajra` namespace inside BHIV MasterDB.

Supports:
- PostgreSQL: creates the `vajra` schema (`CREATE SCHEMA IF NOT EXISTS vajra`)
  and creates all 5 VAJRA tables inside `vajra.*`.
- SQLite (local dev / isolated tests): maps the `vajra` schema to the default
  SQLite database via `schema_translate_map={"vajra": None}` so the exact same
  ORM models and queries work without changing application code.
"""
import os
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from services.startup_config import is_ephemeral_db_url, sanitize_db_url
from services.vajra.models import VAJRA_SCHEMA_NAME, VajraBase


def is_production_env() -> bool:
    env_mode = (
        os.environ.get("ENVIRONMENT")
        or os.environ.get("APP_ENV")
        or os.environ.get("MASTERDB_ENV")
        or ""
    ).strip().lower()
    return env_mode in ("production", "prod")


def resolve_vajra_database_url(
    database_url: Optional[str] = None,
    storage_dir: Optional[str] = None,
    is_production: Optional[bool] = None,
) -> str:
    """Resolve VAJRA's SQLAlchemy database URL, refusing silent in-memory fallback in production."""
    prod = is_production_env() if is_production is None else is_production
    db_url = (database_url or "").strip()
    storage = (storage_dir or "").strip()

    if db_url:
        if prod and is_ephemeral_db_url(db_url):
            raise RuntimeError(
                f"Configured MASTERDB_DATABASE_URL ('{sanitize_db_url(db_url)}') is ephemeral "
                "and cannot be used for VAJRA in production mode."
            )
        return db_url

    if prod:
        if storage and storage != ":memory:":
            os.makedirs(storage, exist_ok=True)
            return f"sqlite:///{os.path.join(storage, 'vajra.db')}"
        raise RuntimeError(
            "Production mode requires persistent storage (MASTERDB_DATABASE_URL or MASTERDB_STORAGE_DIR) "
            "for VAJRA; silent in-memory SQLite fallback is prohibited."
        )

    return "sqlite:///:memory:"


def is_sqlite_engine(engine: Engine) -> bool:
    return engine.dialect.name == "sqlite"


def configure_vajra_engine(database_url: str) -> Engine:
    """Return a shared pooled SQLAlchemy Engine configured for the `vajra` namespace."""
    from services.db_engine import get_shared_engine

    if str(database_url).strip().lower().startswith("sqlite"):
        return get_shared_engine(database_url, schema_translate_map={VAJRA_SCHEMA_NAME: None})
    return get_shared_engine(database_url)


def migrate_vajra_schema(engine: Engine) -> None:
    """Idempotently create the `vajra` namespace/schema and all VAJRA tables."""
    if not is_sqlite_engine(engine):
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {VAJRA_SCHEMA_NAME}"))
    VajraBase.metadata.create_all(engine)
