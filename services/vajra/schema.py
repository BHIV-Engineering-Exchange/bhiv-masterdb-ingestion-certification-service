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
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from services.vajra.models import VAJRA_SCHEMA_NAME, VajraBase


def is_sqlite_engine(engine: Engine) -> bool:
    return engine.dialect.name == "sqlite"


def configure_vajra_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy Engine configured for the `vajra` namespace."""
    engine = create_engine(database_url, future=True)
    if is_sqlite_engine(engine):
        engine = engine.execution_options(schema_translate_map={VAJRA_SCHEMA_NAME: None})
    return engine


def migrate_vajra_schema(engine: Engine) -> None:
    """Idempotently create the `vajra` namespace/schema and all VAJRA tables."""
    if not is_sqlite_engine(engine):
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {VAJRA_SCHEMA_NAME}"))
    VajraBase.metadata.create_all(engine)
