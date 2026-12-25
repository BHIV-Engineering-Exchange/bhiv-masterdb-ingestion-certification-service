"""Multi-instance atomic audit-chain concurrency tests (SQLite & PostgreSQL)."""
from __future__ import annotations

import concurrent.futures
import os
from pathlib import Path

import pytest

from services.crypto_audit_emitter import AuditPersistenceError, CryptoAuditEmitter
from services.sql_artifact_store import SqlArtifactStore


def _verify_independent_emitters(database_url: str, store_name: str, workers: int = 8) -> None:
    # Ensure schema exists before concurrent workers construct independent store instances.
    SqlArtifactStore(database_url=database_url, store_name=store_name)

    def _emit_one(idx: int) -> str:
        store = SqlArtifactStore(database_url=database_url, store_name=store_name)
        emitter = CryptoAuditEmitter(store=store)
        entry = emitter.emit(
            event_type="CONCURRENT_TEST",
            actor=f"worker-{idx}",
            payload={"worker": idx},
        )
        return entry.entry_hash

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        emitted_hashes = list(ex.map(_emit_one, range(workers)))

    assert len(set(emitted_hashes)) == workers

    verifier_store = SqlArtifactStore(database_url=database_url, store_name=store_name)
    verifier = CryptoAuditEmitter(store=verifier_store)
    chain = verifier.get_chain()
    assert len(chain) == workers
    assert verifier.verify_chain() is True

    # Verify exact sequential linkage across all entries committed by separate instances.
    assert {e.actor for e in chain} == {f"worker-{i}" for i in range(workers)}
    for i, entry in enumerate(chain):
        expected_prev = "0" * 64 if i == 0 else chain[i - 1].entry_hash
        assert entry.previous_hash == expected_prev

    manifest = verifier_store.load("audit_manifest")
    assert manifest == {"count": workers, "last_hash": chain[-1].entry_hash}


def test_multi_instance_sqlite_audit_chain_atomic(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'audit_multi.db'}"
    _verify_independent_emitters(db_url, "audit_sqlite_test", workers=8)


def test_multi_instance_postgres_audit_chain_atomic() -> None:
    dsn = os.environ.get("MASTERDB_DATABASE_URL", "")
    if not dsn.startswith(("postgresql://", "postgres://")):
        pytest.skip("MASTERDB_DATABASE_URL PostgreSQL DSN not configured")
    _verify_independent_emitters(dsn, f"audit_pg_test_{os.getpid()}", workers=8)


def test_db_audit_consistency_failure_does_not_delete_existing_entry(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'audit_fail_closed.db'}"
    store = SqlArtifactStore(database_url=db_url, store_name="audit_conflict_test")
    emitter = CryptoAuditEmitter(store=store)
    first = emitter.emit("FIRST", "actor-1", {"n": 1})

    # Simulate stale manifest pointing to existing entry 0: append must fail closed
    # without deleting or overwriting entry 0.
    store.save("audit_manifest", {"count": 0, "last_hash": "0" * 64})
    with pytest.raises(AuditPersistenceError):
        emitter.emit("SECOND", "actor-2", {"n": 2})

    preserved = store.load("audit_entry_00000000")
    assert preserved is not None
    assert preserved["entry_hash"] == first.entry_hash
    assert preserved["event_type"] == "FIRST"
