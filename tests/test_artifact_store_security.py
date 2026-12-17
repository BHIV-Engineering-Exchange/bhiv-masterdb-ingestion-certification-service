"""Regression tests for ArtifactStore path containment and access-request request_id validation."""
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt
import pytest

import main
from services.artifact_store import ArtifactStore


def _generate_rsa_pair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv_pem, pub_pem


def test_artifact_store_allows_legitimate_operations(tmp_path):
    store = ArtifactStore(reports_dir=str(tmp_path))
    saved = store.save("ds-legit_01.v1", {"ok": True})
    assert saved == {"ok": True}
    assert store.load("ds-legit_01.v1") == {"ok": True}
    assert store.delete("ds-legit_01.v1") is True
    assert store.load("ds-legit_01.v1") is None

    res = store.persist_target_dataset("postgres_target", "ds_01", "json", [{"id": 1}])
    assert res["status"] == "PERSISTED"
    assert store.get_target_dataset("postgres_target", "ds_01")["record_count"] == 1
    assert store.list_target_records("postgres_target", "ds_01") == [{"id": 1}]


@pytest.mark.parametrize(
    "bad_id",
    [
        "../escape",
        "../../etc/passwd",
        "..\\escape",
        "/abs/path",
        "C:\\Windows\\System32\\evil",
        "C:/Windows/evil",
        "sub/dir",
        "sub\\dir",
        ".",
        "..",
        ".hidden",
        "bad\x00id",
        "",
        "a" * 129,
    ],
)
def test_artifact_store_blocks_traversal_and_unsafe_keys(tmp_path, bad_id):
    store = ArtifactStore(reports_dir=str(tmp_path))
    for fn in (store.report_path, store.load, store.delete):
        with pytest.raises(ValueError):
            fn(bad_id)
    with pytest.raises(ValueError):
        store.save(bad_id, {"evil": True})
    with pytest.raises(ValueError):
        store.persist_target_dataset(bad_id, "ds-1", "json", [])
    with pytest.raises(ValueError):
        store.persist_target_dataset("db-1", bad_id, "json", [])
    with pytest.raises(ValueError):
        store.get_target_dataset(bad_id, "ds-1")
    with pytest.raises(ValueError):
        store.list_target_records("db-1", bad_id)


def test_artifact_store_blocks_symlink_escape(tmp_path):
    root = tmp_path / "store"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    target_link = root / "symlink_escape.json"
    try:
        os.symlink(outside / "secret.json", target_link)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation requires elevated privileges on this Windows host")

    store = ArtifactStore(reports_dir=str(root))
    with pytest.raises(ValueError):
        store.save("symlink_escape", {"leak": True})
    with pytest.raises(ValueError):
        store.load("symlink_escape")


@pytest.mark.parametrize("route", ["/tantra/access/request", "/access/request", "/capabilities/access/request"])
@pytest.mark.parametrize(
    "bad_request_id",
    [
        "../cap-mangrove-monitoring",
        "..\\cap-mangrove-monitoring",
        "/tmp/pwn",
        "C:\\temp\\pwn",
        "a" * 65,
        "bad.dot",
        "bad/slash",
    ],
)
def test_access_request_route_aliases_reject_unsafe_request_id(monkeypatch, route, bad_request_id):
    priv_pem, pub_pem = _generate_rsa_pair()
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("JWT_ALGORITHM", "RS256")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("AUTH_ISSUER", "tantra-sarathi")
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "masterdb")
    monkeypatch.setenv("AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER", "TANTRA")
    prev_pub = getattr(main.auth_service, "_public_key_pem", None)
    main.auth_service._public_key_pem = pub_pem
    try:
        now = datetime.now(timezone.utc)
        tok = jwt.encode(
            {
                "sub": "tantra-sarathi-reader",
                "iss": "tantra-sarathi",
                "aud": "masterdb",
                "roles": ["ecosystem-reader"],
                "exp": int((now + timedelta(minutes=5)).timestamp()),
                "iat": int(now.timestamp()),
                "jti": f"jti-{uuid.uuid4().hex}",
            },
            priv_pem,
            algorithm="RS256",
        )
        client = TestClient(main.app)
        resp = client.post(
            route,
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "application_id": "TANTRA",
                "capability_id": "cap-mangrove-monitoring",
                "purpose": "environmental_monitoring",
                "request_id": bad_request_id,
            },
        )
        assert resp.status_code == 422, resp.text
    finally:
        main.auth_service._public_key_pem = prev_pub
