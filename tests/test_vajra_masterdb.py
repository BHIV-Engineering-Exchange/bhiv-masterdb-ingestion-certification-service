"""
Comprehensive test suite for VAJRA DB inside BHIV MasterDB:
- Idempotent schema creation & table inspection
- Unique constraints (username, wallet address, tx_hash)
- Required fields & enum validation
- Wallet registration & login (/wallet/api/register, /wallet/api/login)
- Password hashing & plaintext private key rejection
- Authenticated CRUD, RBAC, and unauthorized access
- Read-only VAJRA Intelligence APIs & cursor pagination
- GRANT / USE / RESTRICT / REVOKE states & fail-closed enforcement
- Zero raw PII & evidence_ref validation in permissions_optout
- Audit SHA-256 digest & chained entry_hash integrity
- Service integration adapters (Wallet, Relay Chain, Bridge, Intelligence, Pravesh SSO)
- Restart persistence on isolated file-backed SQLite DB
"""
import hashlib
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

import main
from services.vajra.adapters import (
    BridgePersistenceAdapter,
    HttpPraveshSSOAdapter,
    RelayChainPersistenceAdapter,
    UnconfiguredPraveshSSOAdapter,
    VajraExternalDependencyUnavailableError,
    VajraIntelligenceAdapter,
    VajraWalletAdapter,
)
from services.vajra.models import (
    AuditProvenanceRequest,
    PermissionOptOutRequest,
    PermissionState,
    TransactionCreateRequest,
    TransactionStatus,
    WalletLoginRequest,
    WalletRegisterRequest,
    WalletType,
)
from services.vajra.schema import configure_vajra_engine, migrate_vajra_schema, resolve_vajra_database_url
from services.vajra.security import (
    compute_audit_entry_hash,
    compute_content_digest,
    hash_password,
    pseudonymize_subject,
    verify_password,
)
from services.vajra.service import (
    VajraAuthenticationError,
    VajraConflictError,
    VajraPermissionDeniedError,
    VajraRepositoryService,
)
from tests.test_identity_fixtures import get_test_auth_headers


@pytest.fixture
def isolated_vajra_service(tmp_path):
    db_path = tmp_path / "vajra_test.db"
    svc = VajraRepositoryService(database_url=f"sqlite:///{db_path}")
    prev = getattr(main.app.state, "vajra_service", None)
    main.app.state.vajra_service = svc
    yield svc, f"sqlite:///{db_path}"
    main.app.state.vajra_service = prev


@pytest.fixture
def client(isolated_vajra_service):
    return TestClient(main.app)


def _sample_digest(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 1. Schema & Migration Tests
# ---------------------------------------------------------------------------

def test_schema_creation_and_idempotency(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'schema_check.db'}"
    engine = configure_vajra_engine(db_url)
    migrate_vajra_schema(engine)
    # Idempotent second call must not fail
    migrate_vajra_schema(engine)

    tables = set(inspect(engine).get_table_names())
    assert {
        "users",
        "wallets",
        "transactions",
        "permissions_optout",
        "audit_and_provenance",
    }.issubset(tables)


# ---------------------------------------------------------------------------
# 2. Security, Password Hashing, & Unique Constraint Tests
# ---------------------------------------------------------------------------

def test_password_hashing_and_verification():
    pw_hash, pw_salt = hash_password("StrongPass!2026")
    assert "StrongPass!2026" not in pw_hash
    assert verify_password("StrongPass!2026", pw_hash, pw_salt) is True
    assert verify_password("WrongPass!2026", pw_hash, pw_salt) is False


def test_unique_username_wallet_address_and_tx_hash(isolated_vajra_service):
    svc, _ = isolated_vajra_service
    res = svc.register_wallet_user(
        WalletRegisterRequest(
            username="alice_vajra",
            email="alice@example.org",
            password="Password123!",
            wallet_name="main",
            address="vajra1uniqueaddr0001",
            public_key="pub_ed25519_0000000000000001",
        )
    )
    user_id = res["user"]["id"]
    wallet_id = res["wallet"]["id"]

    with pytest.raises(VajraConflictError):
        svc.register_wallet_user(
            WalletRegisterRequest(
                username="alice_vajra",
                email="alice2@example.org",
                password="Password123!",
                address="vajra1uniqueaddr0002",
                public_key="pub_ed25519_0000000000000002",
            )
        )

    with pytest.raises(VajraConflictError):
        svc.register_wallet_user(
            WalletRegisterRequest(
                username="bob_vajra",
                email="bob@example.org",
                password="Password123!",
                address="vajra1uniqueaddr0001",
                public_key="pub_ed25519_0000000000000003",
            )
        )

    svc.create_transaction(
        TransactionCreateRequest(
            user_id=user_id,
            wallet_id=wallet_id,
            tx_hash="0x" + "a" * 64,
            type="transfer",
            status=TransactionStatus.PENDING,
            from_address="vajra1uniqueaddr0001",
            to_address="vajra1recipient0001",
            token_symbol="VJR",
            amount="10.5",
            fee="0.01",
            nonce=1,
        )
    )
    with pytest.raises(VajraConflictError):
        svc.create_transaction(
            TransactionCreateRequest(
                user_id=user_id,
                wallet_id=wallet_id,
                tx_hash="0x" + "a" * 64,
                type="transfer",
                status=TransactionStatus.PENDING,
                from_address="vajra1uniqueaddr0001",
                to_address="vajra1recipient0001",
                token_symbol="VJR",
                amount="10.5",
                fee="0.01",
                nonce=2,
            )
        )


def test_reject_plaintext_private_key_in_wallet_registration(client):
    resp = client.post(
        "/wallet/api/register",
        json={
            "username": "badkey_user",
            "email": "badkey@example.org",
            "password": "Password123!",
            "public_key": "pub_ed25519_0000000000000009",
            "encrypted_key_meta": '{"private_key": "0xdeadbeef"}',
        },
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 3. Wallet API & Auth Tests
# ---------------------------------------------------------------------------

def test_wallet_register_and_login_flow(client):
    reg = client.post(
        "/wallet/api/register",
        json={
            "username": "hariom_wallet",
            "email": "hariom@example.org",
            "password": "SecurePassword!99",
            "wallet_name": "treasury",
            "wallet_type": "multisig",
            "public_key": "pub_ed25519_hariom_00000001",
        },
    )
    assert reg.status_code == 201, reg.text
    data = reg.json()
    assert data["user"]["username"] == "hariom_wallet"
    assert "password_hash" not in data["user"]
    assert "password_salt" not in data["user"]
    assert data["wallet"]["wallet_type"] == WalletType.MULTISIG.value
    assert data["auth"]["access_token"]

    login_ok = client.post(
        "/wallet/api/login",
        json={"username": "hariom_wallet", "password": "SecurePassword!99"},
    )
    assert login_ok.status_code == 200
    login_data = login_ok.json()
    assert login_data["user"]["last_login_at"] is not None
    assert len(login_data["wallets"]) == 1

    login_bad = client.post(
        "/wallet/api/login",
        json={"username": "hariom_wallet", "password": "WrongPassword"},
    )
    assert login_bad.status_code == 401


def test_unauthorized_access_blocked(client):
    assert client.get("/vajra/users").status_code == 401
    assert client.get("/vajra/intelligence/events").status_code == 401
    viewer_headers = get_test_auth_headers(actor="test-viewer", roles=["viewer"])
    # Admin-only endpoint must reject viewer role
    assert client.get("/vajra/users", headers=viewer_headers).status_code == 403


def test_required_fields_and_enum_validation(client):
    headers = get_test_auth_headers(actor="admin", roles=["admin"])
    # Missing required fields
    assert client.post("/wallet/api/register", json={"username": "ab"}).status_code == 422
    # Invalid permission state enum
    resp = client.post(
        "/vajra/permissions",
        headers=headers,
        json={
            "subject": pseudonymize_subject("user-123"),
            "requester": "vajra-intel",
            "scope": "events:read",
            "state": "INVALID_STATE",
            "trace_id": "tr-1",
            "evidence_ref": f"sha256:{_sample_digest('ev1')}",
        },
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 4. Permissions/Opt-Out & Fail-Closed Tests
# ---------------------------------------------------------------------------

def test_permissions_zero_pii_and_states_fail_closed(client):
    admin_headers = get_test_auth_headers(actor="admin", roles=["admin"])
    viewer_headers = get_test_auth_headers(actor="intel-reader", roles=["viewer"])
    subj = pseudonymize_subject("synthetic-subject-42")

    # Reject raw email PII in subject
    pii_resp = client.post(
        "/vajra/permissions",
        headers=admin_headers,
        json={
            "subject": "realperson@example.com",
            "requester": "intel-reader",
            "scope": "events:read",
            "state": "GRANT",
            "trace_id": "tr-pii",
            "evidence_ref": f"sha256:{_sample_digest('pii')}",
        },
    )
    assert pii_resp.status_code == 422

    # Missing permission fails closed
    missing = client.get(
        "/vajra/intelligence/events",
        headers=viewer_headers,
        params={"subject": subj, "scope": "events:read"},
    )
    assert missing.status_code == 403

    # GRANT -> allowed
    for state, expected_status in [
        ("GRANT", 200),
        ("USE", 200),
        ("RESTRICT", 403),
        ("REVOKE", 403),
    ]:
        up = client.post(
            "/vajra/permissions",
            headers=admin_headers,
            json={
                "subject": subj,
                "requester": "intel-reader",
                "scope": "events:read",
                "state": state,
                "trace_id": f"tr-{state}",
                "evidence_ref": f"sha256:{_sample_digest(state)}",
            },
        )
        assert up.status_code == 201
        ev = client.get(
            "/vajra/intelligence/events",
            headers=viewer_headers,
            params={"subject": subj, "scope": "events:read"},
        )
        assert ev.status_code == expected_status


# ---------------------------------------------------------------------------
# 5. Intelligence Cursor Pagination, Read-Only, & Audit Integrity Tests
# ---------------------------------------------------------------------------

def test_intelligence_cursor_pagination_and_audit_chain(client, isolated_vajra_service):
    svc, _ = isolated_vajra_service
    headers = get_test_auth_headers(actor="admin", roles=["admin"])

    # Insert 5 audit entries
    entries = []
    for i in range(5):
        entry = svc.record_audit_provenance(
            AuditProvenanceRequest(
                trace_id=f"trace-{i}",
                request_id=f"req-{i}",
                capability_id="cap-vajra-ledger",
                dataset_id="vajra.transactions",
                action="tx_committed",
                actor="relay-chain",
                content_digest=_sample_digest(f"payload-{i}"),
                record_count=i + 1,
                status="committed",
            )
        )
        entries.append(entry)
        time.sleep(0.005)

    # Verify chained entry_hash on the first entry (previous_hash = 64 zeros)
    first = entries[0]
    expected_first_hash = compute_audit_entry_hash(
        previous_hash="0" * 64,
        trace_id=first["trace_id"],
        request_id=first["request_id"],
        capability_id=first["capability_id"],
        dataset_id=first["dataset_id"],
        action=first["action"],
        actor=first["actor"],
        content_digest=first["content_digest"],
        record_count=first["record_count"],
        status=first["status"],
        created_at_iso=first["created_at"],
    )
    assert first["entry_hash"] == expected_first_hash

    # Cursor pagination: page size 2 -> 2 + 2 + 1
    p1 = client.get("/vajra/intelligence/events", headers=headers, params={"limit": 2})
    assert p1.status_code == 200
    b1 = p1.json()
    assert set(b1.keys()) == {"events", "next_cursor"}
    assert len(b1["events"]) == 2
    assert b1["next_cursor"] is not None

    p2 = client.get(
        "/vajra/intelligence/events",
        headers=headers,
        params={"limit": 2, "cursor": b1["next_cursor"]},
    )
    b2 = p2.json()
    assert len(b2["events"]) == 2
    assert b2["next_cursor"] is not None

    p3 = client.get(
        "/vajra/intelligence/events",
        headers=headers,
        params={"limit": 2, "cursor": b2["next_cursor"]},
    )
    b3 = p3.json()
    assert len(b3["events"]) == 1
    assert b3["next_cursor"] is None

    seen_ids = [e["event_id"] for e in b1["events"] + b2["events"] + b3["events"]]
    assert len(set(seen_ids)) == 5

    # Read-only enforcement: POST to intelligence endpoint must return 405
    assert client.post("/vajra/intelligence/events", headers=headers, json={}).status_code == 405


# ---------------------------------------------------------------------------
# 6. Service Adapters & Restart Persistence Tests
# ---------------------------------------------------------------------------

def test_vajra_service_adapters_and_restart_persistence(isolated_vajra_service):
    svc, db_url = isolated_vajra_service
    wallet_adapter = VajraWalletAdapter(svc)
    relay_adapter = RelayChainPersistenceAdapter(svc)
    bridge_adapter = BridgePersistenceAdapter(svc)
    intel_adapter = VajraIntelligenceAdapter(svc)

    # Pravesh SSO fails closed when external contract is unavailable
    with pytest.raises(VajraExternalDependencyUnavailableError):
        UnconfiguredPraveshSSOAdapter().verify_sso_assertion("dummy-token")

    reg = wallet_adapter.register(
        WalletRegisterRequest(
            username="adapter_user",
            email="adapter@example.org",
            password="AdapterPassword!1",
            address="vajra1adapteraddr001",
            public_key="pub_ed25519_adapter_0000001",
        )
    )
    user_id = reg["user"]["id"]
    wallet_id = reg["wallet"]["id"]

    tx = relay_adapter.record_relay_transaction(
        TransactionCreateRequest(
            user_id=user_id,
            wallet_id=wallet_id,
            tx_hash="0x" + "b" * 64,
            type="relay_transfer",
            status=TransactionStatus.PENDING,
            from_address="vajra1adapteraddr001",
            to_address="vajra1dest0001",
            token_symbol="VJR",
            amount="42.0",
            fee="0.05",
            nonce=1,
        )
    )
    finalized = relay_adapter.finalize_relay_transaction(
        tx_id=tx["id"],
        block_height=1024,
        block_hash="0x" + "c" * 64,
        succeeded=True,
    )
    assert finalized["status"] == "completed"
    assert finalized["block_height"] == 1024

    bridged = bridge_adapter.record_bridge_transfer(
        TransactionCreateRequest(
            user_id=user_id,
            wallet_id=wallet_id,
            tx_hash="0x" + "d" * 64,
            type="bridge_lock",
            status=TransactionStatus.COMPLETED,
            from_address="vajra1adapteraddr001",
            to_address="0xbridgevault0001",
            token_symbol="VJR",
            amount="100",
            fee="0.1",
            nonce=2,
        ),
        trace_id="trace-bridge-1",
        request_id="req-bridge-1",
        actor="vajra-bridge",
    )
    assert bridged["audit"]["content_digest"] == compute_content_digest(bridged["transaction"])

    subj = pseudonymize_subject("adapter-subject")
    svc.upsert_permission(
        PermissionOptOutRequest(
            subject=subj,
            requester="vajra-intelligence",
            scope="events:read",
            state=PermissionState.GRANT,
            trace_id="tr-adapter",
            evidence_ref=f"sha256:{_sample_digest('adapter-grant')}",
        )
    )
    events = intel_adapter.fetch_events(
        subject=subj,
        requester="vajra-intelligence",
        scope="events:read",
    )
    assert len(events["events"]) == 1

    # Simulate service restart with a fresh VajraRepositoryService on the same DB
    restarted_svc = VajraRepositoryService(database_url=db_url)
    assert restarted_svc.get_user(user_id)["username"] == "adapter_user"
    assert restarted_svc.get_transaction(tx["id"])["status"] == "completed"
    assert len(restarted_svc.get_intelligence_events()["events"]) == 1


def test_cross_user_ownership_denied(client):
    reg_a = client.post(
        "/wallet/api/register",
        json={
            "username": "owner_alice",
            "email": "alice_own@example.org",
            "password": "Password!123",
            "public_key": "pub_ed25519_alice_00000001",
        },
    ).json()
    reg_b = client.post(
        "/wallet/api/register",
        json={
            "username": "owner_bob",
            "email": "bob_own@example.org",
            "password": "Password!123",
            "public_key": "pub_ed25519_bob_000000001",
        },
    ).json()

    alice_headers = {"Authorization": f"Bearer {reg_a['auth']['access_token']}"}
    admin_headers = get_test_auth_headers(actor="admin", roles=["admin"])

    # Alice can read her own user & wallets
    assert client.get(f"/vajra/users/{reg_a['user']['id']}", headers=alice_headers).status_code == 200
    assert client.get(f"/vajra/users/{reg_a['user']['id']}/wallets", headers=alice_headers).status_code == 200

    # Alice cannot read Bob's user, wallet, or create a wallet for Bob
    assert client.get(f"/vajra/users/{reg_b['user']['id']}", headers=alice_headers).status_code == 403
    assert client.get(f"/vajra/wallets/{reg_b['wallet']['id']}", headers=alice_headers).status_code == 403
    assert client.get(f"/vajra/users/{reg_b['user']['id']}/wallets", headers=alice_headers).status_code == 403

    # Admin can read Bob's user & wallet
    assert client.get(f"/vajra/users/{reg_b['user']['id']}", headers=admin_headers).status_code == 200
    assert client.get(f"/vajra/wallets/{reg_b['wallet']['id']}", headers=admin_headers).status_code == 200


def test_pravesh_sso_http_adapter_contract(isolated_vajra_service):
    svc, _ = isolated_vajra_service

    # Unconfigured fails closed
    with pytest.raises(VajraExternalDependencyUnavailableError):
        HttpPraveshSSOAdapter(auth_api_url="").verify_sso_assertion("tok-1")

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/me"
        cookie = request.headers.get("Cookie", "")
        if "valid-vajra" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv-101",
                        "email": "sso@example.org",
                        "roles": ["user"],
                        "allowedApps": ["vajra"],
                    }
                },
            )
        if "wrong-app" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv-102",
                        "email": "other@example.org",
                        "roles": ["user"],
                        "allowedApps": ["gurukul"],
                    }
                },
            )
        return httpx.Response(401, json={"error": "unauthorized"})

    adapter = HttpPraveshSSOAdapter(
        auth_api_url="https://pravesh.example.test/api",
        transport=httpx.MockTransport(_mock_handler),
    )
    wallet_adapter = VajraWalletAdapter(svc, sso_adapter=adapter)

    claims = wallet_adapter.verify_sso_login("valid-vajra")
    assert claims["user_id"] == "prv-101"
    assert "vajra" in claims["allowedApps"]

    with pytest.raises(VajraAuthenticationError):
        wallet_adapter.verify_sso_login("wrong-app")

    with pytest.raises(VajraAuthenticationError):
        wallet_adapter.verify_sso_login("bad-token")


def test_pravesh_sso_rejects_guest_and_malformed_user_payloads(isolated_vajra_service):
    svc, _ = isolated_vajra_service

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        cookie = request.headers.get("Cookie", "")
        if "guest-session" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "guest-001",
                        "email": "guest@example.org",
                        "roles": ["guest"],
                        "allowedApps": ["vajra"],
                        "isGuest": True,
                    }
                },
            )
        if "non-guest-explicit" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv-201",
                        "email": "member@example.org",
                        "roles": ["user"],
                        "allowedApps": ["vajra"],
                        "isGuest": False,
                    }
                },
            )
        if "missing-is-guest" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv-202",
                        "email": "legacy@example.org",
                        "roles": ["user"],
                        "allowedApps": ["vajra"],
                    }
                },
            )
        if "missing-user-obj" in cookie:
            return httpx.Response(200, json={"ok": True})
        if "invalid-user-type" in cookie:
            return httpx.Response(200, json={"user": "not-a-dict"})
        if "malformed-json" in cookie:
            return httpx.Response(200, text="not-json")
        return httpx.Response(401, json={"error": "unauthorized"})

    adapter = HttpPraveshSSOAdapter(
        auth_api_url="https://pravesh.example.test/api",
        transport=httpx.MockTransport(_mock_handler),
    )
    wallet_adapter = VajraWalletAdapter(svc, sso_adapter=adapter)

    # 1. HTTP 200 + isGuest=True -> rejected
    with pytest.raises(VajraAuthenticationError, match="guest"):
        wallet_adapter.verify_sso_login("guest-session")

    # 2. HTTP 200 + isGuest=False -> accepted
    claims_false = wallet_adapter.verify_sso_login("non-guest-explicit")
    assert claims_false["user_id"] == "prv-201"
    assert "vajra" in claims_false["allowedApps"]

    # 3. Missing isGuest -> existing safe behavior preserved
    claims_missing = wallet_adapter.verify_sso_login("missing-is-guest")
    assert claims_missing["user_id"] == "prv-202"

    # 4. Invalid/missing user object or malformed JSON -> safely rejected
    for bad_tok in ("missing-user-obj", "invalid-user-type", "malformed-json"):
        with pytest.raises(VajraAuthenticationError):
            wallet_adapter.verify_sso_login(bad_tok)


def test_audit_chain_verification_and_tamper_detection(client, isolated_vajra_service):
    svc, _ = isolated_vajra_service
    admin_headers = get_test_auth_headers(actor="admin", roles=["admin"])

    for i in range(3):
        svc.record_audit_provenance(
            AuditProvenanceRequest(
                trace_id=f"tr-chain-{i}",
                request_id=f"req-chain-{i}",
                capability_id="cap-vajra",
                dataset_id="vajra.transactions",
                action="tx_recorded",
                actor="relay",
                content_digest=_sample_digest(f"item-{i}"),
                record_count=1,
                status="completed",
            )
        )
        time.sleep(0.005)

    ok_resp = client.get("/vajra/audit/verify", headers=admin_headers)
    assert ok_resp.status_code == 200
    assert ok_resp.json()["valid"] is True
    assert ok_resp.json()["checked_count"] == 3

    # Tamper with one row directly in SQLite and verify detection
    with svc._engine.begin() as conn:
        conn.execute(
            text("UPDATE audit_and_provenance SET content_digest = :bad WHERE trace_id = 'tr-chain-1'"),
            {"bad": "f" * 64},
        )
    bad_resp = client.get("/vajra/audit/verify", headers=admin_headers)
    assert bad_resp.status_code == 200
    assert bad_resp.json()["valid"] is False


def test_intelligence_permission_status_endpoint(client):
    admin_headers = get_test_auth_headers(actor="admin", roles=["admin"])
    viewer_headers = get_test_auth_headers(actor="intel-svc", roles=["viewer"])
    subj = pseudonymize_subject("status-subject-1")

    missing = client.get(
        "/vajra/intelligence/permissions/status",
        headers=viewer_headers,
        params={"subject": subj, "scope": "events:read"},
    )
    assert missing.status_code == 200
    assert missing.json()["allowed"] is False
    assert missing.json()["state"] == "DENY_NOT_FOUND"

    client.post(
        "/vajra/permissions",
        headers=admin_headers,
        json={
            "subject": subj,
            "requester": "intel-svc",
            "scope": "events:read",
            "state": "GRANT",
            "trace_id": "tr-stat-1",
            "evidence_ref": f"sha256:{_sample_digest('stat-grant')}",
        },
    )
    granted = client.get(
        "/vajra/intelligence/permissions/status",
        headers=viewer_headers,
        params={"subject": subj, "scope": "events:read"},
    )
    assert granted.status_code == 200
    assert granted.json()["allowed"] is True
    assert granted.json()["state"] == "GRANT"


def test_intelligence_events_requires_subject_and_scope_for_non_admin(client):
    admin_headers = get_test_auth_headers(actor="admin", roles=["admin"])
    viewer_headers = get_test_auth_headers(actor="intel-viewer", roles=["viewer"])
    subj = pseudonymize_subject("scoped-subject-99")

    # Grant permission only to "trusted-requester", not "intel-viewer"
    client.post(
        "/vajra/permissions",
        headers=admin_headers,
        json={
            "subject": subj,
            "requester": "trusted-requester",
            "scope": "events:read",
            "state": "GRANT",
            "trace_id": "tr-scope-1",
            "evidence_ref": f"sha256:{_sample_digest('scope-grant')}",
        },
    )

    # Viewer omitting subject and scope must be denied (403)
    assert client.get("/vajra/intelligence/events", headers=viewer_headers).status_code == 403
    # Viewer omitting one of subject/scope must be rejected (400)
    assert client.get("/vajra/intelligence/events", headers=viewer_headers, params={"subject": subj}).status_code == 400
    assert client.get("/vajra/intelligence/events", headers=viewer_headers, params={"scope": "events:read"}).status_code == 400
    # Viewer cannot spoof requester="trusted-requester"
    assert client.get(
        "/vajra/intelligence/events",
        headers=viewer_headers,
        params={"subject": subj, "scope": "events:read", "requester": "trusted-requester"},
    ).status_code == 403


def test_audit_write_requires_admin_and_binds_actor(client):
    viewer_headers = get_test_auth_headers(actor="viewer-1", roles=["viewer"])
    operator_headers = get_test_auth_headers(actor="ops-user", roles=["operator"])
    payload = {
        "trace_id": "tr-aud-sec-1",
        "request_id": "req-aud-sec-1",
        "capability_id": "cap-vajra",
        "dataset_id": "vajra.transactions",
        "action": "tx_committed",
        "actor": "spoofed-actor",
        "content_digest": _sample_digest("aud-sec"),
        "record_count": 1,
        "status": "completed",
    }

    assert client.post("/vajra/audit", json=payload).status_code == 401
    assert client.post("/vajra/audit", headers=viewer_headers, json=payload).status_code == 403

    ok = client.post("/vajra/audit", headers=operator_headers, json=payload)
    assert ok.status_code == 201
    assert ok.json()["actor"] == "ops-user"


def test_permissions_listing_requires_admin_operator(client):
    viewer_headers = get_test_auth_headers(actor="viewer-2", roles=["viewer"])
    admin_headers = get_test_auth_headers(actor="admin", roles=["admin"])

    assert client.get("/vajra/permissions").status_code == 401
    assert client.get("/vajra/permissions", headers=viewer_headers).status_code == 403
    assert client.get("/vajra/permissions", headers=admin_headers).status_code == 200


def test_production_wallet_register_and_login_auth_contract(client, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")

    reg = client.post(
        "/wallet/api/register",
        json={
            "username": "prod_wallet_user",
            "email": "prod_wallet@example.org",
            "password": "StrongPassword!99",
            "public_key": "pub_ed25519_prod_00000001",
        },
    )
    assert reg.status_code == 201, reg.text
    expected_auth = {
        "access_token": None,
        "token_type": "bearer",
        "issued": False,
        "reason": "local_token_issuance_disabled_in_production",
        "required_auth": "RS256",
    }
    assert reg.json()["auth"] == expected_auth

    login = client.post(
        "/wallet/api/login",
        json={"username": "prod_wallet_user", "password": "StrongPassword!99"},
    )
    assert login.status_code == 200, login.text
    assert login.json()["auth"] == expected_auth


def test_vajra_refuses_silent_in_memory_fallback_in_production(monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match="silent in-memory SQLite fallback is prohibited"):
        resolve_vajra_database_url(database_url=None, storage_dir=None, is_production=True)

    with pytest.raises(RuntimeError, match="ephemeral"):
        resolve_vajra_database_url(database_url="sqlite:///:memory:", storage_dir=None, is_production=True)

    resolved = resolve_vajra_database_url(database_url=None, storage_dir=str(tmp_path), is_production=True)
    assert resolved.startswith("sqlite:///")
    assert resolved.endswith("vajra.db")

    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="ephemeral database"):
        VajraRepositoryService(database_url="sqlite:///:memory:")


def test_ready_endpoint_reports_vajra_db_health(client, monkeypatch):
    ok_resp = client.get("/ready")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["checks"]["vajra_db"] == "ok"

    class BrokenVajraService:
        def ping(self):
            raise ConnectionError("VAJRA schema unreachable")

    monkeypatch.setattr(main.app.state, "vajra_service", BrokenVajraService())
    err_resp = client.get("/ready")
    assert err_resp.status_code == 503
    err_data = err_resp.json()
    assert err_data["status"] == "degraded"
    assert "VAJRA schema unreachable" in err_data["checks"]["vajra_db"]


def test_audit_listing_requires_admin_operator(client, isolated_vajra_service):
    svc, _ = isolated_vajra_service
    admin_headers = get_test_auth_headers(actor="admin", roles=["admin"])
    viewer_headers = get_test_auth_headers(actor="reader-1", roles=["ecosystem-reader"])

    svc.record_audit_provenance(
        AuditProvenanceRequest(
            trace_id="tr-rbac-audit-1",
            request_id="req-rbac-audit-1",
            capability_id="cap-vajra",
            dataset_id="vajra.transactions",
            action="tx_committed",
            actor="relay",
            content_digest=_sample_digest("rbac-audit"),
            record_count=1,
            status="completed",
        )
    )

    assert client.get("/vajra/audit").status_code == 401
    assert client.get("/vajra/audit", headers=viewer_headers).status_code == 403
    ok_resp = client.get("/vajra/audit", headers=admin_headers)
    assert ok_resp.status_code == 200
    assert len(ok_resp.json()["audit_entries"]) == 1


def test_intelligence_requester_spoofing_rejected_even_with_grant(client):
    admin_headers = get_test_auth_headers(actor="admin", roles=["admin"])
    reader_headers = get_test_auth_headers(actor="reader-self", roles=["ecosystem-reader"])
    subj = pseudonymize_subject("spoof-regression-01")

    for req_actor in ("reader-self", "other-service"):
        client.post(
            "/vajra/permissions",
            headers=admin_headers,
            json={
                "subject": subj,
                "requester": req_actor,
                "scope": "events:read",
                "state": "GRANT",
                "trace_id": f"tr-{req_actor}",
                "evidence_ref": f"sha256:{_sample_digest(req_actor)}",
            },
        )

    # Non-admin spoofing another requester must be rejected on both intelligence endpoints
    assert client.get(
        "/vajra/intelligence/permissions/status",
        headers=reader_headers,
        params={"subject": subj, "scope": "events:read", "requester": "other-service"},
    ).status_code == 403
    assert client.get(
        "/vajra/intelligence/events",
        headers=reader_headers,
        params={"subject": subj, "scope": "events:read", "requester": "other-service"},
    ).status_code == 403

    # Non-admin querying own actor or omitting requester succeeds; admin can query any requester
    assert client.get(
        "/vajra/intelligence/permissions/status",
        headers=reader_headers,
        params={"subject": subj, "scope": "events:read", "requester": "reader-self"},
    ).status_code == 200
    admin_status = client.get(
        "/vajra/intelligence/permissions/status",
        headers=admin_headers,
        params={"subject": subj, "scope": "events:read", "requester": "other-service"},
    )
    assert admin_status.status_code == 200
    assert admin_status.json()["requester"] == "other-service"


def test_cross_user_wallet_transaction_mismatch_denied(client):
    reg_a = client.post(
        "/wallet/api/register",
        json={
            "username": "tx_owner_a",
            "email": "tx_a@example.org",
            "password": "Password!123",
            "public_key": "pub_ed25519_tx_a_00000001",
        },
    ).json()
    reg_b = client.post(
        "/wallet/api/register",
        json={
            "username": "tx_owner_b",
            "email": "tx_b@example.org",
            "password": "Password!123",
            "public_key": "pub_ed25519_tx_b_00000001",
        },
    ).json()

    headers_a = {"Authorization": f"Bearer {reg_a['auth']['access_token']}"}
    resp = client.post(
        "/vajra/transactions",
        headers=headers_a,
        json={
            "user_id": reg_a["user"]["id"],
            "wallet_id": reg_b["wallet"]["id"],
            "tx_hash": "0x" + "f" * 64,
            "type": "transfer",
            "status": "pending",
            "from_address": reg_b["wallet"]["address"],
            "to_address": reg_a["wallet"]["address"],
            "token_symbol": "VJR",
            "amount": "5.0",
            "fee": "0.01",
            "nonce": 1,
        },
    )
    assert resp.status_code == 403


def test_pravesh_sso_rejects_non_list_allowed_apps(isolated_vajra_service):
    svc, _ = isolated_vajra_service

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "user": {
                    "user_id": "prv-str-apps",
                    "email": "str@example.org",
                    "roles": ["user"],
                    "allowedApps": "not-vajra",
                    "isGuest": False,
                }
            },
        )

    adapter = HttpPraveshSSOAdapter(
        auth_api_url="https://pravesh.example.test/api",
        transport=httpx.MockTransport(_mock_handler),
    )
    wallet_adapter = VajraWalletAdapter(svc, sso_adapter=adapter)
    with pytest.raises(VajraAuthenticationError):
        wallet_adapter.verify_sso_login("str-apps-token")


def test_wallet_sso_login_http_route_and_user_sync(client, monkeypatch):
    # 1. Missing token -> 401
    assert client.post("/wallet/api/sso/login").status_code == 401

    # 2. Unconfigured PRAVESH_AUTH_API_URL / AUTH_API_URL -> fail closed 503
    monkeypatch.delenv("PRAVESH_AUTH_API_URL", raising=False)
    monkeypatch.delenv("AUTH_API_URL", raising=False)
    unconf = client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=tok-1"})
    assert unconf.status_code == 503

    # 3. Fallback AUTH_API_URL is honored when PRAVESH_AUTH_API_URL is unset
    monkeypatch.setenv("AUTH_API_URL", "https://fallback-pravesh.example.test/api")
    fallback_adapter = HttpPraveshSSOAdapter()
    assert fallback_adapter.auth_api_url == "https://fallback-pravesh.example.test/api"

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/me"
        cookie = request.headers.get("Cookie", "")
        if "valid-non-guest" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv-http-900",
                        "email": "sso.member@example.org",
                        "roles": "non-list-ignored",
                        "allowedApps": ["vajra"],
                        "isGuest": False,
                    }
                },
            )
        if "guest-tok" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv-guest-900",
                        "email": "guest.http@example.org",
                        "roles": ["guest"],
                        "allowedApps": ["vajra"],
                        "isGuest": True,
                    }
                },
            )
        if "guest-str-tok" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv-guest-str",
                        "email": "guest.str@example.org",
                        "roles": ["guest"],
                        "allowedApps": ["vajra"],
                        "isGuest": "true",
                    }
                },
            )
        if "wrong-app-tok" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv-other-900",
                        "email": "other.http@example.org",
                        "roles": ["user"],
                        "allowedApps": ["gurukul"],
                        "isGuest": False,
                    }
                },
            )
        if "missing-uid-tok" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "email": "no.uid@example.org",
                        "roles": ["user"],
                        "allowedApps": ["vajra"],
                        "isGuest": False,
                    }
                },
            )
        if "punct-a-tok" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv/1",
                        "email": "punct@example.org",
                        "roles": ["user"],
                        "allowedApps": ["vajra"],
                        "isGuest": False,
                    }
                },
            )
        if "punct-b-tok" in cookie:
            return httpx.Response(
                200,
                json={
                    "user": {
                        "user_id": "prv:1",
                        "email": "punct@example.org",
                        "roles": ["user"],
                        "allowedApps": ["vajra"],
                        "isGuest": False,
                    }
                },
            )
        if "unreachable-tok" in cookie:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(401, json={"error": "Not authenticated"})

    prev_adapter = getattr(main.app.state, "pravesh_sso_adapter", None)
    main.app.state.pravesh_sso_adapter = HttpPraveshSSOAdapter(
        auth_api_url="https://pravesh.example.test/api",
        transport=httpx.MockTransport(_mock_handler),
    )
    try:
        # Local registration cannot pre-claim reserved sso_ username namespace
        reserved_reg = client.post(
            "/wallet/api/register",
            json={
                "username": "sso_prv-http-900",
                "email": "attacker@example.org",
                "password": "Password!123",
                "public_key": "pub_ed25519_reserved_00001",
            },
        )
        assert reserved_reg.status_code == 422

        # Existing local account with matching unverified email must NOT be linked by email
        local_reg = client.post(
            "/wallet/api/register",
            json={
                "username": "local_email_owner",
                "email": "sso.member@example.org",
                "password": "Password!123",
                "public_key": "pub_ed25519_local_owner_01",
            },
        )
        assert local_reg.status_code == 201
        local_user_id = local_reg.json()["user"]["id"]

        # Guest session (boolean and stringified) rejected -> 401
        assert client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=guest-tok"}).status_code == 401
        assert client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=guest-str-tok"}).status_code == 401
        # Control characters in assertion_token rejected -> 401 (never 503 header-injection error)
        assert client.post("/wallet/api/sso/login", json={"assertion_token": "bad\r\nX-Inject: 1"}).status_code == 401
        # Unauthorized app rejected -> 401
        assert client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=wrong-app-tok"}).status_code == 401
        # Missing immutable user_id rejected -> 401
        assert client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=missing-uid-tok"}).status_code == 401
        # Invalid token rejected -> 401
        assert client.post("/wallet/api/sso/login", json={"assertion_token": "bad-tok"}).status_code == 401
        # Unreachable Pravesh fails closed -> 503
        assert client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=unreachable-tok"}).status_code == 503

        # Valid non-guest user provisions isolated vajra.users record (never linking local_email_owner)
        resp1 = client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=valid-non-guest"})
        assert resp1.status_code == 200, resp1.text
        b1 = resp1.json()
        assert b1["user"]["id"] != local_user_id
        assert b1["user"]["email"] == "sso.member@example.org"
        assert b1["user"]["username"].startswith("sso_prv-http-900_")
        assert "password_hash" not in b1["user"]
        assert "password_salt" not in b1["user"]
        assert b1["sso"]["provider"] == "pravesh"
        assert b1["sso"]["user_id"] == "prv-http-900"
        assert b1["sso"]["roles"] == []
        assert b1["auth"]["issued"] is True

        # Second login reuses existing SSO user idempotently
        resp2 = client.post("/wallet/api/sso/login", headers={"Authorization": "Bearer valid-non-guest"})
        assert resp2.status_code == 200, resp2.text
        assert resp2.json()["user"]["id"] == b1["user"]["id"]

        # Distinct immutable user_ids differing only in punctuation stay isolated
        pa = client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=punct-a-tok"})
        pb = client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=punct-b-tok"})
        assert pa.status_code == 200 and pb.status_code == 200
        assert pa.json()["user"]["id"] != pb.json()["user"]["id"]
        assert pa.json()["user"]["username"] != pb.json()["user"]["username"]

        # Production mode disables local HS256 token issuance across SSO login and /auth/token
        monkeypatch.setenv("ENVIRONMENT", "production")
        resp_prod = client.post("/wallet/api/sso/login", headers={"Cookie": "blackhole_token=valid-non-guest"})
        assert resp_prod.status_code == 200, resp_prod.text
        assert resp_prod.json()["auth"]["issued"] is False
        assert resp_prod.json()["auth"]["required_auth"] == "RS256"
        auth_tok_prod = client.post("/auth/token", json={"actor": "admin", "password": "any"})
        assert auth_tok_prod.status_code == 403
    finally:
        main.app.state.pravesh_sso_adapter = prev_adapter


def test_iso_utc_normalization_and_audit_chain_non_utc_timezone(tmp_path):
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    from services.vajra.service import _iso

    naive_dt = datetime(2026, 12, 25, 7, 0, 0)
    assert _iso(naive_dt) == "2026-12-25T07:00:00+00:00"

    utc_dt = datetime(2026, 12, 25, 7, 0, 0, tzinfo=timezone.utc)
    assert _iso(utc_dt) == "2026-12-25T07:00:00+00:00"

    ist_tz = timezone(timedelta(hours=5, minutes=30))
    ist_dt = datetime(2026, 12, 25, 12, 30, 0, tzinfo=ist_tz)
    assert _iso(ist_dt) == "2026-12-25T07:00:00+00:00"

    kolkata_dt = datetime(2026, 12, 25, 12, 30, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    assert _iso(kolkata_dt) == "2026-12-25T07:00:00+00:00"
    assert _iso(None) is None

    db_url = f"sqlite:///{tmp_path / 'vajra_tz_audit.db'}"
    svc = VajraRepositoryService(database_url=db_url)
    for i in range(3):
        svc.record_audit_provenance(
            AuditProvenanceRequest(
                trace_id=f"tr-tz-{i}",
                request_id=f"req-tz-{i}",
                capability_id="cap-vajra",
                dataset_id="vajra.transactions",
                action="tx_recorded",
                actor="relay-tz",
                content_digest=_sample_digest(f"tz-item-{i}"),
                record_count=i + 1,
                status="completed",
            )
        )
        time.sleep(0.005)

    # Fresh service instance simulates persistence across sessions
    restarted = VajraRepositoryService(database_url=db_url)
    res = restarted.verify_audit_chain()
    assert res["valid"] is True
    assert res["checked_count"] == 3

    # Tampering rejection across sessions
    with restarted._engine.begin() as conn:
        conn.execute(
            text("UPDATE audit_and_provenance SET content_digest = :bad WHERE trace_id = 'tr-tz-1'"),
            {"bad": "f" * 64},
        )
    tampered = restarted.verify_audit_chain()
    assert tampered["valid"] is False


def test_postgres_audit_chain_utc_and_asia_kolkata_session_timezones():
    import os
    from sqlalchemy import create_engine, event

    dsn = os.environ.get("MASTERDB_DATABASE_URL", "")
    if not dsn.startswith(("postgresql://", "postgres://")):
        pytest.skip("MASTERDB_DATABASE_URL PostgreSQL DSN not configured")

    def _service_with_pg_timezone(tz_name: str) -> VajraRepositoryService:
        svc = VajraRepositoryService(database_url=dsn)
        svc._engine.dispose()
        eng = create_engine(dsn, future=True)

        @event.listens_for(eng, "connect")
        def _set_tz(dbapi_conn, _conn_record):
            cur = dbapi_conn.cursor()
            cur.execute(f"SET TIME ZONE '{tz_name}'")
            cur.close()

        svc._engine = eng
        return svc

    utc_svc = _service_with_pg_timezone("UTC")
    with utc_svc._engine.begin() as conn:
        conn.execute(text("DELETE FROM vajra.audit_and_provenance"))

    for i in range(3):
        utc_svc.record_audit_provenance(
            AuditProvenanceRequest(
                trace_id=f"tr-pg-tz-{i}",
                request_id=f"req-pg-tz-{i}",
                capability_id="cap-vajra",
                dataset_id="vajra.transactions",
                action="tx_recorded",
                actor="pg-tz-tester",
                content_digest=_sample_digest(f"pg-tz-{i}"),
                record_count=i + 1,
                status="committed",
            )
        )
        time.sleep(0.005)

    res_utc = utc_svc.verify_audit_chain()
    assert res_utc["valid"] is True
    assert res_utc["checked_count"] == 3

    # Verify the exact same persisted rows under Asia/Kolkata session timezone
    ist_svc = _service_with_pg_timezone("Asia/Kolkata")
    res_ist = ist_svc.verify_audit_chain()
    assert res_ist["valid"] is True
    assert res_ist["checked_count"] == 3
    assert res_ist["head_hash"] == res_utc["head_hash"]

    # Tampering rejection across sessions under Asia/Kolkata
    with ist_svc._engine.begin() as conn:
        conn.execute(
            text("UPDATE vajra.audit_and_provenance SET content_digest = :bad WHERE trace_id = 'tr-pg-tz-1'"),
            {"bad": "f" * 64},
        )
    tampered = ist_svc.verify_audit_chain()
    assert tampered["valid"] is False
    utc_svc._engine.dispose()
    ist_svc._engine.dispose()
