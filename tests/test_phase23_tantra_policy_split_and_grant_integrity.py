"""Phase 23 mandatory tests: TANTRA policy split & atomic access-grant integrity."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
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
from services.capability_registry_service import CapabilityRegistryService, DuplicateAccessRequestError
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
    assert _match_sarathi_route_policies("POST", "/capabilities/cap-cmo-marketing-intelligence/retrieve") == (
        "masterdb.tantra.retrieve@v1",
    )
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

    # 2) Removed policy rejected everywhere; cross-policy rejected; grant status/revocation denied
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
    assert main.capability_registry_service.get_access_contract(req_id).access_token == orig_token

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


def test_atomic_concurrent_and_cross_caller_grant_protection(tmp_path):
    sql_store = SqlArtifactStore(database_url=f"sqlite:///{tmp_path / 'grants.db'}", store_name="access_grants")
    svc = CapabilityRegistryService(
        store_dir=str(tmp_path / "cap_store"),
        grant_store=sql_store,
        actor_application_entitlements={
            "caller-a": ["tantra"],
            "caller-b": ["tantra"],
        },
    )

    req_id = f"req-conc-{uuid.uuid4().hex[:8]}"

    def _call_as(actor: str):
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

    results = []
    errors = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(_call_as, "caller-a" if i % 2 == 0 else "caller-b") for i in range(6)]
        for fut in futures:
            try:
                results.append(fut.result())
            except DuplicateAccessRequestError as exc:
                errors.append(exc)

    assert len(results) == 1
    assert len(errors) == 5

    winner = results[0]
    persisted = sql_store.load(req_id)
    assert persisted["contract"]["access_token"] == winner.access_token

    # Cross-caller sequential overwrite rejected & original actor/grant preserved
    other_actor = "caller-b" if persisted["actor"] == "caller-a" else "caller-a"
    with pytest.raises(DuplicateAccessRequestError):
        _call_as(other_actor)
    after = sql_store.load(req_id)
    assert after["actor"] == persisted["actor"]
    assert after["contract"]["access_token"] == winner.access_token
