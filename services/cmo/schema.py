"""Idempotent schema/namespace setup and SQLAlchemy engine configuration for `cmo`."""
import os
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from services.cmo.models import CMO_SCHEMA_NAME, CmoBase
from services.startup_config import is_ephemeral_db_url, sanitize_db_url
from services.vajra.schema import is_production_env, is_sqlite_engine


def resolve_cmo_database_url(
    database_url: Optional[str] = None,
    storage_dir: Optional[str] = None,
    is_production: Optional[bool] = None,
) -> str:
    """Resolve CMO persistence SQLAlchemy URL, refusing silent in-memory fallback in production."""
    prod = is_production_env() if is_production is None else is_production
    db_url = (database_url or "").strip()
    storage = (storage_dir or "").strip()

    if db_url:
        if prod and is_ephemeral_db_url(db_url):
            raise RuntimeError(
                f"Configured MASTERDB_DATABASE_URL ('{sanitize_db_url(db_url)}') is ephemeral "
                "and cannot be used for CMO workflows in production mode."
            )
        return db_url

    if prod:
        if storage and storage != ":memory:":
            os.makedirs(storage, exist_ok=True)
            return f"sqlite:///{os.path.join(storage, 'cmo_workflows.db')}"
        raise RuntimeError(
            "Production mode requires persistent storage (MASTERDB_DATABASE_URL or MASTERDB_STORAGE_DIR) "
            "for CMO workflows; silent in-memory SQLite fallback is prohibited."
        )

    return "sqlite:///:memory:"


def configure_cmo_engine(database_url: str) -> Engine:
    """Return a shared pooled SQLAlchemy Engine configured for the `cmo` namespace."""
    from services.db_engine import get_shared_engine

    if str(database_url).strip().lower().startswith("sqlite"):
        return get_shared_engine(database_url, schema_translate_map={CMO_SCHEMA_NAME: None})
    return get_shared_engine(database_url)


def migrate_cmo_schema(engine: Engine) -> None:
    """Idempotently create the `cmo` namespace/schema and all CMO workflow tables."""
    if not is_sqlite_engine(engine):
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {CMO_SCHEMA_NAME}"))
    CmoBase.metadata.create_all(engine)
