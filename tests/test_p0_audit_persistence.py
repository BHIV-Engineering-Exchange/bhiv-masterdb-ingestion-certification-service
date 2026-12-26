"""P0 Step 1 Regression Tests: CryptoAuditEmitter storage selection, integrity, and readiness.

Note on scope:
- Unit tests use mocks and temporary SQLite databases to verify deterministic
  backend selection, fail-closed production guards, reload/integrity checks,
  multi-emitter freshness, and /ready behavior.
- Real PostgreSQL durability requires a live PostgreSQL DSN in
  MASTERDB_DATABASE_URL (covered by test_multi_instance_postgres_audit_chain_atomic
  in tests/test_audit_concurrency_postgres.py and explicitly skipped locally
  when no PostgreSQL server is configured).
"""
from __future__ import annotations

import concurrent.futures
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import main
from services.artifact_store import ArtifactStore
from services.crypto_audit_emitter import AuditCorruptionError, CryptoAuditEmitter
from services.sql_artifact_store import SqlArtifactStore


def _clear_audit_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "ENVIRONMENT",
        "APP_ENV",
        "MASTERDB_ENV",
        "MASTERDB_DATABASE_URL",
        "MASTERDB_STORAGE_DIR",
        "MASTERDB_AUDIT_STORE_DIR",
    ):
        monkeypatch.delenv(key, raising=False)


def test_production_prefers_database_url_over_storage_and_audit_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When ENVIRONMENT=production and both storage vars are set, SqlArtifactStore MUST win."""
    _clear_audit_env(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("MASTERDB_STORAGE_DIR", str(tmp_path / "ephemeral_tmp"))
    monkeypatch.setenv("MASTERDB_AUDIT_STORE_DIR", str(tmp_path / "audit_override"))
    pg_url = "postgresql://audit_user:super_secret_pw@postgres:5432/masterdb"
    monkeypatch.setenv("MASTERDB_DATABASE_URL", pg_url)

    mock_sql_instance = MagicMock()
    mock_sql_instance.load.return_value = None
    mock_sql_instance.ping.return_value = True

    with patch("services.sql_artifact_store.SqlArtifactStore", return_value=mock_sql_instance) as mock_cls:
        emitter = CryptoAuditEmitter()

    mock_cls.assert_called_once_with(database_url=pg_url, store_name="audit_records")
    mock_sql_instance.ping.assert_called_once()
    assert emitter.store is mock_sql_instance
    assert not isinstance(emitter.store, ArtifactStore)
    assert not (tmp_path / "ephemeral_tmp").exists()
    assert not (tmp_path / "audit_override").exists()


def test_production_missing_database_url_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production with no DB URL — or only MASTERDB_STORAGE_DIR — must refuse startup."""
    _clear_audit_env(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="MASTERDB_AUDIT_STORE_DIR must be configured in production"):
        CryptoAuditEmitter()

    monkeypatch.setenv("MASTERDB_STORAGE_DIR", str(tmp_path / "storage_only"))
    with pytest.raises(RuntimeError, match="MASTERDB_STORAGE_DIR alone is not permitted"):
        CryptoAuditEmitter()


def test_production_ephemeral_and_malformed_database_url_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No silent fallback when MASTERDB_DATABASE_URL is ephemeral or malformed in production."""
    _clear_audit_env(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("MASTERDB_STORAGE_DIR", str(tmp_path / "no_fallback"))

    monkeypatch.setenv("MASTERDB_DATABASE_URL", "sqlite:///:memory:")
    with pytest.raises(RuntimeError, match="ephemeral"):
        CryptoAuditEmitter()

    monkeypatch.setenv("MASTERDB_DATABASE_URL", "not-a-valid-url")
    with pytest.raises(RuntimeError, match="malformed"):
        CryptoAuditEmitter()

    assert not (tmp_path / "no_fallback").exists()


def test_production_unavailable_postgres_fails_without_fallback_or_secret_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If PostgreSQL init or ping fails in production, fail closed without leaking password."""
    _clear_audit_env(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("MASTERDB_STORAGE_DIR", str(tmp_path / "no_fallback"))
    secret_pw = "DoNotLeakThisSecret987"
    pg_url = f"postgresql://masterdb:{secret_pw}@postgres:5432/masterdb"
    monkeypatch.setenv("MASTERDB_DATABASE_URL", pg_url)

    with patch(
        "services.sql_artifact_store.SqlArtifactStore",
        side_effect=ConnectionError(f"could not connect using {pg_url}"),
    ):
        with pytest.raises(RuntimeError, match="unusable in production") as exc_info:
            CryptoAuditEmitter()

    assert secret_pw not in str(exc_info.value)
    assert not (tmp_path / "no_fallback").exists()


def test_development_filesystem_storage_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Development mode with MASTERDB_STORAGE_DIR (and no DB URL) uses ArtifactStore."""
    _clear_audit_env(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "development")
    dev_dir = tmp_path / "dev_storage"
    monkeypatch.setenv("MASTERDB_STORAGE_DIR", str(dev_dir))

    emitter = CryptoAuditEmitter()
    assert isinstance(emitter.store, ArtifactStore)
    assert emitter.store.reports_dir == dev_dir / "audit_records"

    e1 = emitter.emit("dev_evt", "dev-actor", {"k": "v"})
    assert (dev_dir / "audit_records" / "audit_entry_00000000.json").exists()
    reloaded = CryptoAuditEmitter()
    assert reloaded.get_chain() == [e1]
    assert reloaded.verify_chain() is True


def test_test_mode_in_memory_and_sql_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test/dev mode stays in-memory with no env vars, and prefers DB URL when set."""
    _clear_audit_env(monkeypatch)
    emitter_mem = CryptoAuditEmitter()
    assert emitter_mem.store is None
    e = emitter_mem.emit("mem_evt", "tester", {"ok": True})
    assert emitter_mem.get_chain() == [e]

    db_url = f"sqlite:///{tmp_path / 'dev_audit.db'}"
    monkeypatch.setenv("MASTERDB_STORAGE_DIR", str(tmp_path / "ignored_dir"))
    monkeypatch.setenv("MASTERDB_DATABASE_URL", db_url)
    emitter_sql = CryptoAuditEmitter()
    assert isinstance(emitter_sql.store, SqlArtifactStore)
    assert not (tmp_path / "ignored_dir").exists()


def test_audit_persistence_and_fresh_get_chain_across_emitters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Events emitted by one SQL-backed emitter are visible to another via get_chain()."""
    _clear_audit_env(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "production")
    db_url = f"sqlite:///{tmp_path / 'prod_sim_audit.db'}"
    monkeypatch.setenv("MASTERDB_DATABASE_URL", db_url)
    monkeypatch.setenv("MASTERDB_STORAGE_DIR", str(tmp_path / "ignored_prod_dir"))

    em1 = CryptoAuditEmitter()
    assert isinstance(em1.store, SqlArtifactStore)
    e1 = em1.emit("event_1", "actor-a", {"n": 1})

    em2 = CryptoAuditEmitter()
    assert isinstance(em2.store, SqlArtifactStore)
    e2 = em2.emit("event_2", "actor-b", {"n": 2})

    # em1.get_chain() MUST refresh from the SQL store (multi-worker freshness)
    chain_from_em1 = em1.get_chain()
    assert [x.entry_hash for x in chain_from_em1] == [e1.entry_hash, e2.entry_hash]
    assert e2.previous_hash == e1.entry_hash
    assert em1.verify_chain() is True
    assert not (tmp_path / "ignored_prod_dir").exists()


def test_hash_chain_integrity_detected_on_reload_strict_and_non_strict(
    tmp_path: Path,
) -> None:
    """Tampered payload or broken previous_hash linkage is detected during _load_from_store."""
    db_url = f"sqlite:///{tmp_path / 'tamper_audit.db'}"
    store = SqlArtifactStore(database_url=db_url, store_name="audit_records")
    em = CryptoAuditEmitter(store=store)
    e1 = em.emit("ev_1", "a", {"val": "clean"})
    em.emit("ev_2", "b", {"val": "next"})

    # Tamper with entry 0 payload without updating its hash or manifest
    rec0 = store.load("audit_entry_00000000")
    assert rec0 is not None
    rec0["payload"]["val"] = "tampered"
    store.save("audit_entry_00000000", rec0)

    non_strict = CryptoAuditEmitter(store=SqlArtifactStore(database_url=db_url, store_name="audit_records"))
    assert non_strict.is_consistent is False
    assert "hash mismatch" in (non_strict.corruption_reason or "").lower()
    assert non_strict.verify_chain() is False

    with pytest.raises(AuditCorruptionError, match="hash mismatch"):
        CryptoAuditEmitter(store=SqlArtifactStore(database_url=db_url, store_name="audit_records"), strict=True)

    # Restore entry 0 hash and break entry 1 previous_hash linkage instead
    rec0["payload"]["val"] = "clean"
    store.save("audit_entry_00000000", rec0)
    rec1 = store.load("audit_entry_00000001")
    assert rec1 is not None
    rec1["previous_hash"] = "f" * 64
    store.save("audit_entry_00000001", rec1)
    assert e1.entry_hash != "f" * 64

    with pytest.raises(AuditCorruptionError, match="linkage mismatch"):
        CryptoAuditEmitter(store=SqlArtifactStore(database_url=db_url, store_name="audit_records"), strict=True)


def test_concurrent_sql_audit_writes_preserve_chain_order(tmp_path: Path) -> None:
    """Concurrent writes across threads produce a gap-free, valid SHA-256 chain."""
    db_url = f"sqlite:///{tmp_path / 'concurrent_audit.db'}"
    store = SqlArtifactStore(database_url=db_url, store_name="audit_records")
    emitter = CryptoAuditEmitter(store=store)

    def _write(i: int) -> str:
        return emitter.emit("concurrent_evt", f"worker-{i}", {"idx": i}).entry_hash

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hashes = list(pool.map(_write, range(12)))

    assert len(set(hashes)) == 12
    reloaded = CryptoAuditEmitter(store=SqlArtifactStore(database_url=db_url, store_name="audit_records"), strict=True)
    chain = reloaded.get_chain()
    assert len(chain) == 12
    assert reloaded.verify_chain() is True


def test_ready_fails_when_audit_persistence_missing_or_wrong_backend_in_prod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """/ready returns 503 degraded if audit emitter is non-SQL in prod with DB URL, missing, or ping fails."""
    client = TestClient(main.app)
    orig_emitter = main.app.state.audit_emitter
    try:
        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("MASTERDB_DATABASE_URL", "postgresql://u:secret@postgres:5432/masterdb")

        # 1. File-backed emitter when MASTERDB_DATABASE_URL is set in production -> 503
        main.app.state.audit_emitter = CryptoAuditEmitter(store=ArtifactStore(reports_dir=str(tmp_path / "wrong")))
        resp = client.get("/ready")
        assert resp.status_code == 503
        body = resp.json()
        assert body["status"] == "degraded"
        assert "SQL audit store required" in body["checks"]["crypto_audit"]

        # 2. Post-startup ping failure -> 503 without leaking credentials
        failing_sql = MagicMock(spec=SqlArtifactStore)
        failing_sql.load.return_value = None
        failing_sql.append_audit_entry = MagicMock()
        failing_sql.ping.return_value = True
        main.app.state.audit_emitter = CryptoAuditEmitter(store=failing_sql)
        failing_sql.ping.side_effect = RuntimeError("pg down secret_token_xyz")
        resp2 = client.get("/ready")
        assert resp2.status_code == 503
        assert resp2.json()["checks"]["crypto_audit"] == "error: audit store ping failed"
        assert "secret_token_xyz" not in resp2.text

        # 3. Healthy SQL store -> check passes (crypto_audit_backend == "sql")
        ok_sql = SqlArtifactStore(database_url=f"sqlite:///{tmp_path / 'ready_audit.db'}", store_name="audit_records")
        main.app.state.audit_emitter = CryptoAuditEmitter(store=ok_sql)
        resp3 = client.get("/ready")
        assert resp3.json()["checks"]["crypto_audit"] == "ok"
        assert resp3.json()["checks"]["crypto_audit_backend"] == "sql"
    finally:
        main.app.state.audit_emitter = orig_emitter


def test_real_postgres_audit_persistence_if_configured() -> None:
    """Live PostgreSQL smoke test; skipped unless MASTERDB_DATABASE_URL is PostgreSQL."""
    dsn = os.environ.get("MASTERDB_DATABASE_URL", "")
    if not dsn.startswith(("postgresql://", "postgres://")):
        pytest.skip("No live PostgreSQL MASTERDB_DATABASE_URL configured in local environment.")

    env_backup = {k: os.environ.get(k) for k in ("ENVIRONMENT", "MASTERDB_STORAGE_DIR", "MASTERDB_AUDIT_STORE_DIR")}
    try:
        os.environ["ENVIRONMENT"] = "production"
        os.environ["MASTERDB_STORAGE_DIR"] = "/tmp/should-be-ignored"
        os.environ.pop("MASTERDB_AUDIT_STORE_DIR", None)
        emitter = CryptoAuditEmitter()
        assert isinstance(emitter.store, SqlArtifactStore)
        assert emitter.verify_chain() is True
    finally:
        for k, v in env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
