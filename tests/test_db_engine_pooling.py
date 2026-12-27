"""Unit and integration tests for services/db_engine.py shared engine pooling & atomicity."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, select
from sqlalchemy.orm import Session

import main
from auth.sarathi_replay import SarathiReplayStore
from services import db_engine
from services.cmo.service import CmoWorkflowService
from services.sql_artifact_store import (
    ArtifactRecord,
    SqlArtifactStore,
    TargetDatasetRecord,
    TargetDatasetSummary,
)
from services.vajra.service import VajraRepositoryService


@pytest.fixture(autouse=True)
def _clean_engine_cache():
    db_engine.dispose_all_engines()
    yield
    db_engine.dispose_all_engines()


def test_multiple_sql_artifact_stores_share_single_engine_and_pool(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'shared_artifact.db'}"
    stores = [SqlArtifactStore(db_url, store_name=f"store_{i}") for i in range(10)]
    base_engine = stores[0]._engine
    for store in stores[1:]:
        assert store._engine is base_engine
        assert store._engine.pool is base_engine.pool

    summary = db_engine.get_engine_pool_summary()
    assert summary["shared_engine_count"] == 1


def test_all_four_persistence_subsystems_share_underlying_pool(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'unified.db'}"
    sql_store = SqlArtifactStore(db_url, store_name="bcaes_registry")
    vajra = VajraRepositoryService(database_url=db_url)
    cmo = CmoWorkflowService(database_url=db_url, auto_migrate=True)
    replay = SarathiReplayStore(database_url=db_url)

    assert vajra._engine.pool is sql_store._engine.pool
    assert cmo.engine.pool is sql_store._engine.pool
    assert replay._engine.pool is sql_store._engine.pool
    assert db_engine.get_engine_pool_summary()["shared_engine_count"] == 1

    # Verify cross-subsystem read/write still works cleanly on the shared pool
    sql_store.save("k1", {"ok": True})
    assert sql_store.load("k1") == {"ok": True}
    assert vajra.ping() is True
    assert cmo.health_check() is True
    assert replay.is_jti_consumed("nonexistent-jti") is False


def test_ephemeral_in_memory_engines_are_never_cached() -> None:
    e1 = db_engine.get_shared_engine("sqlite:///:memory:")
    e2 = db_engine.get_shared_engine("sqlite:///:memory:")
    assert e1 is not e2
    assert e1.pool is not e2.pool
    assert db_engine.get_engine_pool_summary()["shared_engine_count"] == 0
    e1.dispose()
    e2.dispose()


def test_run_create_all_once_skips_redundant_ddl_and_resets_on_dispose(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'ddl_once.db'}"
    engine = db_engine.get_shared_engine(db_url)
    mock_meta = MagicMock(spec=MetaData)

    db_engine.run_create_all_once(engine, mock_meta, "test_schema")
    db_engine.run_create_all_once(engine, mock_meta, "test_schema")
    assert mock_meta.create_all.call_count == 1

    # Different schema key still initializes once
    db_engine.run_create_all_once(engine, mock_meta, "other_schema")
    assert mock_meta.create_all.call_count == 2

    # After dispose_all_engines(), cache clears cleanly
    assert db_engine.dispose_all_engines() == 1
    engine2 = db_engine.get_shared_engine(db_url)
    db_engine.run_create_all_once(engine2, mock_meta, "test_schema")
    assert mock_meta.create_all.call_count == 3


def test_postgresql_engine_receives_bounded_pool_and_pre_ping_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MASTERDB_DB_POOL_SIZE", "7")
    monkeypatch.setenv("MASTERDB_DB_MAX_OVERFLOW", "3")
    monkeypatch.setenv("MASTERDB_DB_POOL_TIMEOUT_SECONDS", "15")
    monkeypatch.setenv("MASTERDB_DB_POOL_RECYCLE_SECONDS", "900")
    monkeypatch.setenv("MASTERDB_DB_CONNECT_TIMEOUT_SECONDS", "5")

    secret_pw = "SuperSecretPoolPw42"
    pg_url = f"postgresql://masterdb:{secret_pw}@postgres:5432/masterdb"

    fake_engine = MagicMock()
    fake_engine.dialect.name = "postgresql"
    fake_engine.pool = MagicMock()
    fake_engine.pool.size.return_value = 7
    fake_engine.pool.checkedout.return_value = 0
    fake_engine.pool.overflow.return_value = 0
    fake_engine.pool.checkedin.return_value = 1

    with patch("services.db_engine.create_engine", return_value=fake_engine) as mock_create:
        eng = db_engine.get_shared_engine(pg_url)
        eng2 = db_engine.get_shared_engine(pg_url)

    assert eng is fake_engine
    assert eng2 is fake_engine
    mock_create.assert_called_once_with(
        pg_url,
        future=True,
        pool_pre_ping=True,
        pool_size=7,
        max_overflow=3,
        pool_timeout=15,
        pool_recycle=900,
        connect_args={"connect_timeout": 5},
    )

    summary = db_engine.get_engine_pool_summary()
    assert summary["shared_engine_count"] == 1
    assert secret_pw not in str(summary)
    assert "postgres:5432" not in str(summary)


def test_persist_target_dataset_commits_summary_and_records_atomically(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'atomic_target.db'}"
    store = SqlArtifactStore(db_url, store_name="target_datasets_store")

    result = store.persist_target_dataset(
        target_database="relationaldb",
        dataset_id="ds-atomic-1",
        source_format="json",
        records=[{"id": 1, "name": "a"}, {"id": 2, "name": "b"}],
        metadata={"source": "unit-test"},
    )
    assert result["status"] == "PERSISTED"
    assert result["record_count"] == 2
    assert store.get_target_dataset("relationaldb", "ds-atomic-1") is not None
    assert len(store.list_target_records("relationaldb", "ds-atomic-1")) == 2
    assert store.load("relationaldb:ds-atomic-1")["record_count"] == 2

    # Inject non-JSON-serializable record on second row -> entire transaction rolls back
    with pytest.raises(TypeError):
        store.persist_target_dataset(
            target_database="relationaldb",
            dataset_id="ds-atomic-fail",
            source_format="json",
            records=[{"ok": 1}, {"bad": object()}],
        )

    with Session(store._engine) as session:
        assert session.get(TargetDatasetSummary, "relationaldb:ds-atomic-fail") is None
        assert session.get(ArtifactRecord, ("target_datasets_store", "relationaldb:ds-atomic-fail")) is None
        rows = session.execute(
            select(TargetDatasetRecord).where(TargetDatasetRecord.dataset_id == "ds-atomic-fail")
        ).scalars().all()
        assert rows == []


def test_ready_reports_shared_sql_engine_count_without_secrets(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'ready_pool.db'}"
    SqlArtifactStore(db_url, store_name="probe_a")
    SqlArtifactStore(db_url, store_name="probe_b")
    client = TestClient(main.app)
    resp = client.get("/ready")
    checks = resp.json()["checks"]
    assert checks["shared_sql_engines"] == 1
    assert str(tmp_path) not in resp.text
