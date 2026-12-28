"""Phase 23 mandatory tests: TANTRA policy split & atomic access-grant integrity."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import uuid

from fastapi.testclient import TestClient
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.requests import Request

import main
from auth.dependencies import _enforce_sarathi_service_policy, _match_sarathi_route_policies
from auth.models import AuthIdentity
from auth.sarathi_registry import POLICY_OPERATION_MAP, SarathiCallerPolicy, SarathiCallerRegistry
from auth.sarathi_replay import SarathiReplayStore
from auth.service import AuthService
from models import CapabilityAccessRequest
from services.artifact_store import ArtifactStore
from services.capability_registry_service import (
    CapabilityRegistryService,
    DuplicateAccessRequestError,
    GrantPersistenceError,
)
from services.sql_artifact_store import SqlArtifactStore


def _new_rsa_pem():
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


def _make_request(method: str, path: str) -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "query_string": b"",
        "scheme": "http",
        "server": ("testserver", 80),
    }
    return Request(scope)


def _sarathi_identity(policy_ref: str, evaluator_id: str = "bhiv.tantra.execution.test.v1") -> AuthIdentity:
    return AuthIdentity(
        actor=evaluator_id,
        roles=["ecosystem-reader"],
        auth_source="sarathi-eddsa",
        is_service_identity=True,
        evaluator_id=evaluator_id,
        policy_reference=policy_ref,
        jti=f"jti-{uuid.uuid4().hex}",
        decision_sub=f"dec-{uuid.uuid4().hex}",
        trace_id=f"tr-{uuid.uuid4().hex}",
        execution_id=f"ex-{uuid.uuid4().hex}",
    )


def _make_auth_service(tmp_path, allow_unconfirmed: bool) -> AuthService:
    tmp_path.mkdir(parents=True, exist_ok=True)
    registry = SarathiCallerRegistry(
        {
            "bhiv.tantra.execution.test.v1": SarathiCallerPolicy(
                evaluator_id="bhiv.tantra.execution.test.v1",
                enabled=True,
                roles=["ecosystem-reader"],
                entitlements=["TANTRA"],
                allowed_policies=[
                    "masterdb.read@v1",
                    "masterdb.tantra.access.request@v1",
                    "masterdb.tantra.retrieve@v1",
                    "masterdb.tantra.read@v1",
                ],
                allowed_operations=[
                    "masterdb:read",
                    "tantra:access:request",
                    "tantra:retrieve",
                    "tantra:read",
                ],
            )
        },
        allow_unconfirmed_policies=allow_unconfirmed,
    )
    replay_store = SarathiReplayStore(database_url=f"sqlite:///{tmp_path / 'replay.db'}")
    return AuthService(sarathi_registry=registry, sarathi_replay_store=replay_store)


def test_policy_map_split_and_fail_closed():
    assert "masterdb.tantra.read@v1" not in POLICY_OPERATION_MAP

    acc = POLICY_OPERATION_MAP["masterdb.tantra.access.request@v1"]
    assert acc["operation"] == "tantra:access:request"
    assert acc["is_write"] is True
    assert acc["confirmed"] is False

    ret = POLICY_OPERATION_MAP["masterdb.tantra.retrieve@v1"]
    assert ret["operation"] == "tantra:retrieve"
    assert ret["is_write"] is False
    assert ret["confirmed"] is False

    assert POLICY_OPERATION_MAP["masterdb.read@v1"]["confirmed"] is True


def test_route_bindings_and_cross_policy_and_unconfirmed_enforcement(tmp_path):
    assert _match_sarathi_route_policies("POST", "/tantra/access/request") == ("masterdb.tantra.access.request@v1",)
    assert _match_sarathi_route_policies("POST", "/access/request") == ("masterdb.tantra.access.request@v1",)
    assert _match_sarathi_route_policies("POST", "/capabilities/access/request") == ("masterdb.tantra.access.request@v1",)
    assert _match_sarathi_route_policies("POST", "/tantra/capabilities/cap-cmo-marketing-intelligence/retrieve") == (
        "masterdb.tantra.retrieve@v1",
    )
    # Non-TANTRA retrieval alias must NOT be mapped to Sarathi callers
    assert _match_sarathi_route_policies("POST", "/capabilities/cap-cmo-marketing-intelligence/retrieve") is None
    assert _match_sarathi_route_policies("GET", "/production/health") == ("masterdb.read@v1",)
    assert _match_sarathi_route_policies("GET", "/tantra/capabilities") == (
        "masterdb.read@v1",
        "masterdb.capabilities.read@v1",
    )
    # Grant status and revocation remain unavailable to Sarathi callers
    assert _match_sarathi_route_policies("GET", "/access/req-123") is None
    assert _match_sarathi_route_policies("DELETE", "/access/req-123") is None

    # 1) Unconfirmed policies fail closed by default
    fail_closed_auth = _make_auth_service(tmp_path / "closed", allow_unconfirmed=False)
    with pytest.raises(Exception) as exc1:
        _enforce_sarathi_service_policy(
            _make_request("POST", "/tantra/access/request"),
            _sarathi_identity("masterdb.tantra.access.request@v1"),
            fail_closed_auth,
        )
    assert "unconfirmed" in str(exc1.value).lower()

    with pytest.raises(Exception) as exc2:
        _enforce_sarathi_service_policy(
            _make_request("POST", "/tantra/capabilities/cap-cmo-marketing-intelligence/retrieve"),
            _sarathi_identity("masterdb.tantra.retrieve@v1"),
            fail_closed_auth,
        )
    assert "unconfirmed" in str(exc2.value).lower()

    # 2) Removed policy rejected everywhere; cross-policy rejected; non-TANTRA retrieve alias & grant routes denied
    open_auth = _make_auth_service(tmp_path / "open", allow_unconfirmed=True)
    for method, path in (
        ("POST", "/tantra/access/request"),
        ("POST", "/access/request"),
        ("POST", "/capabilities/access/request"),
        ("POST", "/tantra/capabilities/cap-cmo-marketing-intelligence/retrieve"),
        ("POST", "/capabilities/cap-cmo-marketing-intelligence/retrieve"),
    ):
        with pytest.raises(Exception) as exc_removed:
            _enforce_sarathi_service_policy(
                _make_request(method, path),
                _sarathi_identity("masterdb.tantra.read@v1"),
                open_auth,
            )
        assert exc_removed.value.status_code == 403

    with pytest.raises(Exception) as exc_non_tantra_alias:
        _enforce_sarathi_service_policy(
            _make_request("POST", "/capabilities/cap-cmo-marketing-intelligence/retrieve"),
            _sarathi_identity("masterdb.tantra.retrieve@v1"),
            open_auth,
        )
    assert exc_non_tantra_alias.value.status_code == 403
    assert "DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE" in str(exc_non_tantra_alias.value)

    with pytest.raises(Exception) as exc_wrong1:
        _enforce_sarathi_service_policy(
            _make_request("POST", "/tantra/capabilities/cap-cmo-marketing-intelligence/retrieve"),
            _sarathi_identity("masterdb.tantra.access.request@v1"),
            open_auth,
        )
    assert "DENY:POLICY_MISMATCH" in str(exc_wrong1.value)

    for acc_path in ("/tantra/access/request", "/access/request", "/capabilities/access/request"):
        with pytest.raises(Exception) as exc_wrong2:
            _enforce_sarathi_service_policy(
                _make_request("POST", acc_path),
                _sarathi_identity("masterdb.tantra.retrieve@v1"),
                open_auth,
            )
        assert "DENY:POLICY_MISMATCH" in str(exc_wrong2.value)

    for method, path in (("GET", "/access/req-123"), ("DELETE", "/access/req-123")):
        with pytest.raises(Exception) as exc_grant_route:
            _enforce_sarathi_service_policy(
                _make_request(method, path),
                _sarathi_identity("masterdb.read@v1"),
                open_auth,
            )
        assert "DENY:ROUTE_NOT_PERMITTED_FOR_SERVICE" in str(exc_grant_route.value)

    # 3) Write-decision replay protection preserved on access-request grant creation
    id_write = _sarathi_identity("masterdb.tantra.access.request@v1")
    _enforce_sarathi_service_policy(_make_request("POST", "/tantra/access/request"), id_write, open_auth)
    id_write_replay = _sarathi_identity("masterdb.tantra.access.request@v1")
    id_write_replay.decision_sub = id_write.decision_sub
    with pytest.raises(Exception) as exc_rep:
        _enforce_sarathi_service_policy(_make_request("POST", "/tantra/access/request"), id_write_replay, open_auth)
    assert "DENY:REPLAY" in str(exc_rep.value)


def test_contract_access_endpoint_and_duplicate_request_id_http_409_and_rs256_compat(monkeypatch, tmp_path):
    priv_pem, pub_pem = _new_rsa_pem()
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("AUTH_ISSUER", "tantra-sarathi")
    monkeypatch.setenv("AUTH_AUDIENCE", "masterdb")
    monkeypatch.setenv("AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER", "TANTRA")
    auth_svc = AuthService(
        public_key_pem=pub_pem,
        sarathi_replay_store=SarathiReplayStore(database_url=f"sqlite:///{tmp_path / 'http_replay.db'}"),
    )
    monkeypatch.setattr(main, "auth_service", auth_svc)
    monkeypatch.setattr(main.capability_registry_service, "actor_application_entitlements", {"tantra-sarathi-reader": ["tantra"]})

    def _mint(jti: str):
        now = datetime.now(timezone.utc)
        return jwt.encode(
            {
                "sub": "tantra-sarathi-reader",
                "iss": "tantra-sarathi",
                "aud": "masterdb",
                "role": "ecosystem-reader",
                "roles": ["ecosystem-reader"],
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=5)).timestamp()),
                "jti": jti,
            },
            priv_pem,
            algorithm="RS256",
        )

    client = TestClient(main.app)

    # Contract access_endpoint must be /tantra/capabilities/{id}/retrieve
    c_resp = client.get(
        "/tantra/capabilities/cap-cmo-marketing-intelligence/contract",
        headers={"Authorization": f"Bearer {_mint(uuid.uuid4().hex)}"},
    )
    assert c_resp.status_code == 200
    assert c_resp.json()["access_endpoint"] == "/tantra/capabilities/cap-cmo-marketing-intelligence/retrieve"

    # RS256 single-use JWT replay still rejected
    reused_jti = uuid.uuid4().hex
    tok_reuse = _mint(reused_jti)
    assert client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {tok_reuse}"}).status_code == 200
    assert client.get("/tantra/capabilities", headers={"Authorization": f"Bearer {tok_reuse}"}).status_code == 401

    # Duplicate active, revoked, and expired request_id -> HTTP 409 and original grant untouched
    req_id = f"req-dup-{uuid.uuid4().hex[:8]}"
    r1 = client.post(
        "/tantra/access/request",
        headers={"Authorization": f"Bearer {_mint(uuid.uuid4().hex)}"},
        json={
            "request_id": req_id,
            "application_id": "TANTRA",
            "capability_id": "cap-cmo-marketing-intelligence",
            "purpose": "marketing_intelligence",
        },
    )
    assert r1.status_code == 200
    orig_token = r1.json()["access_token"]

    # Active duplicate -> 409
    r_dup_active = client.post(
        "/tantra/access/request",
        headers={"Authorization": f"Bearer {_mint(uuid.uuid4().hex)}"},
        json={
            "request_id": req_id,
            "application_id": "TANTRA",
            "capability_id": "cap-cmo-marketing-intelligence",
            "purpose": "marketing_intelligence",
        },
    )
    assert r_dup_active.status_code == 409
    assert main.capability_registry_service.get_access_contract(req_id) is not None
    assert main.capability_registry_service.get_access_contract(orig_token) is not None
    assert main.capability_registry_service.get_access_contract(req_id).access_token == "[REDACTED]"

    # Revoke grant -> duplicate still returns 409
    main.capability_registry_service.revoke_access_contract(req_id, actor="admin", reason="test")
    r_dup_revoked = client.post(
        "/tantra/access/request",
        headers={"Authorization": f"Bearer {_mint(uuid.uuid4().hex)}"},
        json={
            "request_id": req_id,
            "application_id": "TANTRA",
            "capability_id": "cap-cmo-marketing-intelligence",
            "purpose": "marketing_intelligence",
        },
    )
    assert r_dup_revoked.status_code == 409

    # Expired grant -> duplicate still returns 409
    exp_req_id = f"req-exp-{uuid.uuid4().hex[:8]}"
    r_exp_first = client.post(
        "/tantra/access/request",
        headers={"Authorization": f"Bearer {_mint(uuid.uuid4().hex)}"},
        json={
            "request_id": exp_req_id,
            "application_id": "TANTRA",
            "capability_id": "cap-cmo-marketing-intelligence",
            "purpose": "marketing_intelligence",
        },
    )
    assert r_exp_first.status_code == 200
    stored = main.capability_registry_service.grant_store.load(exp_req_id)
    stored["contract"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    main.capability_registry_service.grant_store.save(exp_req_id, stored)
    r_dup_expired = client.post(
        "/tantra/access/request",
        headers={"Authorization": f"Bearer {_mint(uuid.uuid4().hex)}"},
        json={
            "request_id": exp_req_id,
            "application_id": "TANTRA",
            "capability_id": "cap-cmo-marketing-intelligence",
            "purpose": "marketing_intelligence",
        },
    )
    assert r_dup_expired.status_code == 409


def _run_eight_worker_concurrency(make_svc):
    svc_a = make_svc()
    svc_b = make_svc()
    req_id = f"req-conc-{uuid.uuid4().hex[:8]}"

    def _call(idx: int):
        svc = svc_a if idx % 2 == 0 else svc_b
        actor = "caller-a" if idx % 2 == 0 else "caller-b"
        return svc.request_access(
            actor=actor,
            roles=["ecosystem-reader"],
            request_data=CapabilityAccessRequest(
                request_id=req_id,
                application_id="TANTRA",
                capability_id="cap-cmo-marketing-intelligence",
                purpose="marketing_intelligence",
            ),
        )

    results, errors = [], []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_call, i) for i in range(8)]
        for fut in futures:
            try:
                results.append(fut.result())
            except DuplicateAccessRequestError as exc:
                errors.append(exc)

    assert len(results) == 1
    assert len(errors) == 7
    winner = results[0]
    import hashlib
    expected_hash = hashlib.sha256(winner.access_token.encode("utf-8")).hexdigest()
    persisted = svc_a.grant_store.load(req_id)
    assert persisted is not None
    assert persisted["token_hash"] == expected_hash
    assert persisted["contract"]["access_token"] == "[REDACTED]"
    assert winner.access_token not in str(persisted)

    # Recreated service instance sees durable grant and rejects cross-caller duplicate
    svc_recreated = make_svc()
    assert svc_recreated.get_access_contract(req_id).request_id == req_id
    assert svc_recreated.get_access_contract(winner.access_token).request_id == req_id
    other_actor = "caller-b" if persisted["actor"] == "caller-a" else "caller-a"
    with pytest.raises(DuplicateAccessRequestError):
        svc_recreated.request_access(
            actor=other_actor,
            roles=["ecosystem-reader"],
            request_data=CapabilityAccessRequest(
                request_id=req_id,
                application_id="TANTRA",
                capability_id="cap-cmo-marketing-intelligence",
                purpose="marketing_intelligence",
            ),
        )
    after = svc_recreated.grant_store.load(req_id)
    assert after["actor"] == persisted["actor"]
    assert after["token_hash"] == expected_hash
    assert after["contract"]["access_token"] == "[REDACTED]"


def test_atomic_concurrent_and_two_instance_filesystem_and_sqlite_grants(tmp_path):
    fs_grant_dir = tmp_path / "fs_grants"
    _run_eight_worker_concurrency(
        lambda: CapabilityRegistryService(
            store_dir=str(tmp_path / f"fs_cap_{uuid.uuid4().hex[:6]}"),
            grant_store=ArtifactStore(reports_dir=str(fs_grant_dir)),
            actor_application_entitlements={"caller-a": ["tantra"], "caller-b": ["tantra"]},
        )
    )

    sqlite_url = f"sqlite:///{tmp_path / 'grants.db'}"
    _run_eight_worker_concurrency(
        lambda: CapabilityRegistryService(
            store_dir=str(tmp_path / f"sql_cap_{uuid.uuid4().hex[:6]}"),
            grant_store=SqlArtifactStore(database_url=sqlite_url, store_name="access_grants"),
            actor_application_entitlements={"caller-a": ["tantra"], "caller-b": ["tantra"]},
        )
    )


def test_atomic_eight_worker_postgresql_concurrency(tmp_path):
    pg_url = os.environ.get("MASTERDB_TEST_POSTGRES_URL") or os.environ.get("MASTERDB_DATABASE_URL") or ""
    if not pg_url.startswith("postgresql"):
        pytest.skip("PostgreSQL URL not configured (set MASTERDB_TEST_POSTGRES_URL to run)")
    store_name = f"p26_pg_grants_{uuid.uuid4().hex[:8]}"
    _run_eight_worker_concurrency(
        lambda: CapabilityRegistryService(
            store_dir=str(tmp_path / f"pg_cap_{uuid.uuid4().hex[:6]}"),
            grant_store=SqlArtifactStore(database_url=pg_url, store_name=store_name),
            actor_application_entitlements={"caller-a": ["tantra"], "caller-b": ["tantra"]},
        )
    )


def test_non_atomic_store_rejected_and_token_save_failure_rolls_back_503(monkeypatch, tmp_path):
    class _NonAtomicStore:
        def load(self, key):
            return None

        def save(self, key, val):
            return val

    svc_non_atomic = CapabilityRegistryService(
        store_dir=str(tmp_path / "non_atomic"),
        grant_store=_NonAtomicStore(),
        actor_application_entitlements={"caller-a": ["tantra"]},
    )
    with pytest.raises(GrantPersistenceError, match="create_if_absent"):
        svc_non_atomic.request_access(
            actor="caller-a",
            roles=["ecosystem-reader"],
            request_data=CapabilityAccessRequest(
                request_id=f"req-na-{uuid.uuid4().hex[:6]}",
                application_id="TANTRA",
                capability_id="cap-cmo-marketing-intelligence",
                purpose="marketing_intelligence",
            ),
        )

    # Access-token save failure rolls back request_id and returns HTTP 503 via API
    priv_pem, pub_pem = _new_rsa_pem()
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY", pub_pem)
    monkeypatch.setenv("AUTH_ISSUER", "tantra-sarathi")
    monkeypatch.setenv("AUTH_AUDIENCE", "masterdb")
    monkeypatch.setenv("AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER", "TANTRA")
    auth_svc = AuthService(
        public_key_pem=pub_pem,
        sarathi_replay_store=SarathiReplayStore(database_url=f"sqlite:///{tmp_path / 'r503.db'}"),
    )
    monkeypatch.setattr(main, "auth_service", auth_svc)
    monkeypatch.setattr(main.capability_registry_service, "actor_application_entitlements", {"tantra-sarathi-reader": ["tantra"]})

    failing_store = ArtifactStore(reports_dir=str(tmp_path / "failing_grants"))
    monkeypatch.setattr(failing_store, "save", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(main.capability_registry_service, "grant_store", failing_store)

    now = datetime.now(timezone.utc)
    tok = jwt.encode(
        {
            "sub": "tantra-sarathi-reader",
            "iss": "tantra-sarathi",
            "aud": "masterdb",
            "role": "ecosystem-reader",
            "roles": ["ecosystem-reader"],
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "jti": uuid.uuid4().hex,
        },
        priv_pem,
        algorithm="RS256",
    )
    req_id = f"req-rb-{uuid.uuid4().hex[:8]}"
    resp = TestClient(main.app).post(
        "/tantra/access/request",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "request_id": req_id,
            "application_id": "TANTRA",
            "capability_id": "cap-cmo-marketing-intelligence",
            "purpose": "marketing_intelligence",
        },
    )
    assert resp.status_code == 503
    assert failing_store.load(req_id) is None
    assert main.capability_registry_service.get_access_contract(req_id) is None


def test_production_startup_refuses_missing_or_unavailable_grant_store_and_ready_check(monkeypatch):
    import subprocess
    import sys
    import tempfile

    # 1) Production with missing durable storage env vars must refuse startup
    env_missing = os.environ.copy()
    env_missing["ENVIRONMENT"] = "production"
    env_missing["AUTH_JWT_SECRET"] = "test-prod-secret-at-least-32-characters-long"
    env_missing.pop("MASTERDB_DATABASE_URL", None)
    env_missing.pop("MASTERDB_STORAGE_DIR", None)
    res_missing = subprocess.run(
        [sys.executable, "-c", "import main"],
        env=env_missing,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res_missing.returncode != 0

    # 1b) Production with MASTERDB_DATABASE_URL absent BUT MASTERDB_STORAGE_DIR configured must also refuse startup
    with tempfile.TemporaryDirectory(prefix="p26_prod_nofs_") as prod_fs_dir:
        env_fs_only = env_missing.copy()
        env_fs_only["MASTERDB_STORAGE_DIR"] = prod_fs_dir
        res_fs_only = subprocess.run(
            [sys.executable, "-c", "import main"],
            env=env_fs_only,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res_fs_only.returncode != 0

    # 2) Production with unreachable PostgreSQL URL or invalid credentials must refuse startup (no FS fallback)
    env_bad_pg = env_missing.copy()
    env_bad_pg["MASTERDB_DATABASE_URL"] = "postgresql+psycopg2://postgres@127.0.0.1:59999/nonexistent"
    env_bad_pg["MASTERDB_STORAGE_DIR"] = os.path.join(os.path.dirname(__file__), ".tmp_no_fallback")
    res_bad_pg = subprocess.run(
        [sys.executable, "-c", "import main"],
        env=env_bad_pg,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res_bad_pg.returncode != 0

    env_bad_creds = env_bad_pg.copy()
    env_bad_creds["MASTERDB_DATABASE_URL"] = "postgresql+psycopg2://invalid_user:wrong_pass@127.0.0.1:5433/masterdb_tantra_local"
    res_bad_creds = subprocess.run(
        [sys.executable, "-c", "import main"],
        env=env_bad_creds,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res_bad_creds.returncode != 0

    # 3) Non-production with permitted MASTERDB_STORAGE_DIR succeeds with ArtifactStore
    with tempfile.TemporaryDirectory(prefix="p26_dev_fs_") as tmp_dir:
        env_dev = os.environ.copy()
        env_dev["ENVIRONMENT"] = "development"
        env_dev["MASTERDB_STORAGE_DIR"] = tmp_dir
        env_dev.pop("MASTERDB_DATABASE_URL", None)
        res_dev = subprocess.run(
            [
                sys.executable,
                "-c",
                "import main; from services.artifact_store import ArtifactStore; "
                "assert isinstance(main.capability_registry_service.grant_store, ArtifactStore)",
            ],
            env=env_dev,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res_dev.returncode == 0, res_dev.stderr

    # 4) Production with valid PostgreSQL persists grant + access_token across app wiring recreation
    pg_url = os.environ.get("MASTERDB_TEST_POSTGRES_URL") or os.environ.get("MASTERDB_DATABASE_URL") or ""
    if pg_url.startswith("postgresql"):
        priv_pem, pub_pem = _new_rsa_pem()
        req_id = f"req-appwire-{uuid.uuid4().hex[:8]}"
        env_pg = env_missing.copy()
        env_pg["MASTERDB_DATABASE_URL"] = pg_url
        env_pg["AUTH_JWT_PUBLIC_KEY"] = pub_pem
        env_pg["AUTH_ISSUER"] = "tantra-sarathi"
        env_pg["AUTH_AUDIENCE"] = "masterdb"
        env_pg["AUTH_ENTITLED_APPS_TANTRA_SARATHI_READER"] = "TANTRA"
        create_script = (
            "import datetime, jwt, main, uuid; "
            "from models import CapabilityAccessRequest; "
            "from services.sql_artifact_store import SqlArtifactStore; "
            "assert isinstance(main.capability_registry_service.grant_store, SqlArtifactStore); "
            "assert main.capability_registry_service.grant_store.store_name == 'access_grants'; "
            "main.capability_registry_service.actor_application_entitlements = {'tantra-sarathi-reader': ['tantra']}; "
            f"c = main.capability_registry_service.request_access(actor='tantra-sarathi-reader', roles=['ecosystem-reader'], "
            f"request_data=CapabilityAccessRequest(request_id='{req_id}', application_id='TANTRA', "
            f"capability_id='cap-cmo-marketing-intelligence', purpose='marketing_intelligence')); "
            "print(c.access_token)"
        )
        res_create = subprocess.run([sys.executable, "-c", create_script], env=env_pg, capture_output=True, text=True, timeout=45)
        assert res_create.returncode == 0, res_create.stderr
        issued_token = res_create.stdout.strip().splitlines()[-1]

        # Fresh Python process (simulating full service restart) reads grant & token via actual main.py wiring
        verify_script = (
            "import main; "
            f"c_by_id = main.capability_registry_service.get_access_contract('{req_id}'); "
            f"c_by_tok = main.capability_registry_service.get_access_contract('{issued_token}'); "
            "assert c_by_id is not None and c_by_tok is not None; "
            f"assert c_by_id.request_id == '{req_id}' and c_by_tok.request_id == '{req_id}'; "
            "assert c_by_id.access_token == '[REDACTED]'"
        )
        res_verify = subprocess.run([sys.executable, "-c", verify_script], env=env_pg, capture_output=True, text=True, timeout=45)
        assert res_verify.returncode == 0, res_verify.stderr

    # 3) /ready reports grant_store: ok when healthy and 503 when grant_store.ping() fails
    client = TestClient(main.app)
    r_ok = client.get("/ready")
    assert r_ok.status_code == 200
    assert r_ok.json()["checks"].get("grant_store") == "ok"

    monkeypatch.setattr(
        main.capability_registry_service.grant_store,
        "ping",
        lambda: (_ for _ in ()).throw(RuntimeError("grant_store down")),
    )
    r_deg = client.get("/ready")
    assert r_deg.status_code == 503
    assert "error:" in r_deg.json()["checks"].get("grant_store", "")
