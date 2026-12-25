"""Comprehensive tests for MasterDB /cmo/workflows durable persistence (GAP-23, GAP-24, BLK-002)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import SQLAlchemyError

from auth.models import AuthIdentity
from services.cmo.models import (
    WorkflowCreatePayload,
    WorkflowRecordSchema,
    WorkflowRequestSchema,
    WorkflowStatus,
)
from services.cmo.service import (
    CmoWorkflowConflictError,
    CmoWorkflowService,
)
import main


def _sample_record(
    request_id: str = "REQ-CMO-001",
    status: WorkflowStatus = WorkflowStatus.AWAITING_APPROVAL,
    department: str = "Marketing",
    budget: float = 8000.0,
) -> WorkflowRecordSchema:
    now_iso = datetime.now(timezone.utc).isoformat()
    return WorkflowRecordSchema(
        request_id=request_id,
        status=status,
        trace_id=f"TRC-{request_id}",
        request=WorkflowRequestSchema(
            request_id=request_id,
            title="Q1 Campaign",
            proposal_text="Launch Q1 campaign within budget.",
            department=department,
            requested_budget=budget,
            submitted_by="marketing-analyst",
            created_at=now_iso,
            metadata={"channel": "linkedin"},
        ),
        evidence_set=[],
        citations=[],
        conflict=None,
        recommendation=None,
        approval=None,
        history=[{"action": "EVALUATED", "status": status.value, "timestamp": now_iso}],
        created_at=now_iso,
        updated_at=now_iso,
    )


@pytest.fixture
def cmo_client(tmp_path, monkeypatch):
    db_file = tmp_path / "cmo_test.db"
    svc = CmoWorkflowService(database_url=f"sqlite:///{db_file}")
    orig_cmo_service = getattr(main.app.state, "cmo_service", None)
    main.app.state.cmo_service = svc
    monkeypatch.setenv("AUTH_ENTITLED_APPS_CMO_AGENT", "CMO_AGENT")
    monkeypatch.setenv("AUTH_ALLOWED_TENANTS_CMO_AGENT", "tenant:cmo_agent,tenant:cmo_secondary")
    monkeypatch.setenv("AUTH_ENTITLED_APPS_OTHER_TENANT", "CMO_AGENT")

    current_identity = {
        "id": AuthIdentity(
            actor="CMO_AGENT",
            roles=["ecosystem-reader"],
            auth_method="EdDSA",
            issuer="https://sarathi.bhiv.internal/authority",
            is_tantra_verified=True,
        )
    }

    def _override_identity():
        return current_identity["id"]

    main.app.dependency_overrides[main.get_identity] = _override_identity
    client = TestClient(main.app)
    yield client, svc, current_identity, db_file
    main.app.dependency_overrides.clear()
    main.app.state.cmo_service = orig_cmo_service


def test_cmo_workflows_crud_pagination_audit_and_restart(cmo_client):
    client, svc, _, db_file = cmo_client
    headers = {"Idempotency-Key": "idem-create-001", "X-Trace-Id": "TRC-E2E-01"}

    # 1. Create WorkflowRecord -> 201 + ETag
    rec = _sample_record("REQ-E2E-001")
    resp = client.post("/cmo/workflows", json={"record": rec.model_dump(mode="json")}, headers=headers)
    assert resp.status_code == 201
    assert resp.headers["ETag"] == '"1"'
    body = resp.json()
    assert body["tenant_id"] == "tenant:cmo_agent"
    assert body["version"] == 1
    assert body["record"]["request_id"] == "REQ-E2E-001"

    # 2. Idempotent duplicate POST -> 200 without duplicate write
    replay_resp = client.post("/cmo/workflows", json={"record": rec.model_dump(mode="json")}, headers=headers)
    assert replay_resp.status_code == 200
    assert replay_resp.json()["version"] == 1

    # 3. Conflicting Idempotency-Key with different payload -> 409
    rec_diff = _sample_record("REQ-E2E-002")
    conflict_resp = client.post("/cmo/workflows", json={"record": rec_diff.model_dump(mode="json")}, headers=headers)
    assert conflict_resp.status_code == 409

    # 4. Retrieve WorkflowRecord -> 200
    get_resp = client.get("/cmo/workflows/REQ-E2E-001")
    assert get_resp.status_code == 200
    assert get_resp.json()["record"]["trace_id"] == "TRC-REQ-E2E-001"

    # 5. Update with wrong If-Match -> 412
    upd_payload = {
        "status": "APPROVED",
        "approval": {
            "request_id": "REQ-E2E-001",
            "decision": "APPROVED",
            "reviewer": "Aditi Rao",
            "decision_notes": "Approved for Q1",
        },
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    precond_resp = client.patch(
        "/cmo/workflows/REQ-E2E-001",
        json=upd_payload,
        headers={"If-Match": '"99"', "Idempotency-Key": "idem-upd-bad"},
    )
    assert precond_resp.status_code == 412

    # 6. Authorized update with matching If-Match -> 200, version=2
    upd_resp = client.patch(
        "/cmo/workflows/REQ-E2E-001",
        json=upd_payload,
        headers={"If-Match": '"1"', "Idempotency-Key": "idem-upd-001"},
    )
    assert upd_resp.status_code == 200
    assert upd_resp.headers["ETag"] == '"2"'
    assert upd_resp.json()["record"]["status"] == "APPROVED"

    # 7. Duplicate finalized update with new Idempotency-Key -> 409
    dup_final = client.patch(
        "/cmo/workflows/REQ-E2E-001",
        json=upd_payload,
        headers={"If-Match": '"2"', "Idempotency-Key": "idem-upd-002"},
    )
    assert dup_final.status_code == 409

    # 8. List & pagination + filtering
    for i in range(3):
        r = _sample_record(f"REQ-PAGE-{i}", status=WorkflowStatus.AWAITING_APPROVAL, department="Growth")
        client.post("/cmo/workflows", json={"record": r.model_dump(mode="json")}, headers={"Idempotency-Key": f"idem-p-{i}"})

    page1 = client.get("/cmo/workflows?department=Growth&limit=2")
    assert page1.status_code == 200
    p1_data = page1.json()
    assert p1_data["count"] == 2
    assert p1_data["next_cursor"] is not None

    page2 = client.get(f"/cmo/workflows?department=Growth&limit=2&cursor={p1_data['next_cursor']}")
    assert page2.status_code == 200
    assert page2.json()["count"] == 1

    # 9. Audit history preserved & persistence survives service restart
    restarted_svc = CmoWorkflowService(database_url=f"sqlite:///{db_file}")
    persisted = restarted_svc.get_workflow(tenant_id="tenant:cmo_agent", request_id="REQ-E2E-001")
    assert persisted.version == 2
    assert persisted.record.status == WorkflowStatus.APPROVED
    audit_rows = restarted_svc.get_audit_history(tenant_id="tenant:cmo_agent", request_id="REQ-E2E-001")
    assert [a["action"] for a in audit_rows] == ["WORKFLOW_CREATED", "WORKFLOW_UPDATED"]


def test_cmo_workflows_auth_tenant_entitlement_and_validation(cmo_client, monkeypatch):
    client, _, current_identity, _ = cmo_client
    rec = _sample_record("REQ-SEC-001")
    client.post("/cmo/workflows", json={"record": rec.model_dump(mode="json")}, headers={"Idempotency-Key": "idem-sec-1"})

    # 1. Invalid tenant header -> 403
    bad_tenant = client.get("/cmo/workflows/REQ-SEC-001", headers={"X-Tenant-Id": "tenant:evil"})
    assert bad_tenant.status_code == 403

    # 2. Cross-tenant read & write isolation -> 404
    current_identity["id"] = AuthIdentity(
        actor="other-tenant",
        roles=["ecosystem-reader"],
        auth_method="EdDSA",
        issuer="https://sarathi.bhiv.internal/authority",
        is_tantra_verified=True,
    )
    cross_read = client.get("/cmo/workflows/REQ-SEC-001")
    assert cross_read.status_code == 404
    cross_write = client.patch(
        "/cmo/workflows/REQ-SEC-001",
        json={"status": "REJECTED", "updated_at": datetime.now(timezone.utc).isoformat()},
        headers={"If-Match": '"1"', "Idempotency-Key": "idem-cross"},
    )
    assert cross_write.status_code == 404

    # 3. Missing capability entitlement -> 403
    current_identity["id"] = AuthIdentity(
        actor="unentitled-actor",
        roles=["ecosystem-reader"],
        auth_method="EdDSA",
        issuer="https://sarathi.bhiv.internal/authority",
        is_tantra_verified=True,
    )
    no_ent = client.get("/cmo/workflows")
    assert no_ent.status_code == 403

    # 4. Invalid schema -> 422
    current_identity["id"] = AuthIdentity(
        actor="CMO_AGENT",
        roles=["ecosystem-reader"],
        auth_method="EdDSA",
        issuer="https://sarathi.bhiv.internal/authority",
        is_tantra_verified=True,
    )
    bad_schema = client.post("/cmo/workflows", json={"record": {"request_id": "bad"}}, headers={"Idempotency-Key": "idem-bad"})
    assert bad_schema.status_code == 422

    # 5. Missing identity -> 401 (without override)
    main.app.dependency_overrides.clear()
    unauth_client = TestClient(main.app)
    assert unauth_client.get("/cmo/workflows").status_code == 401


def test_cmo_workflows_concurrency_and_rollback(tmp_path, monkeypatch):
    svc = CmoWorkflowService(database_url=f"sqlite:///{tmp_path / 'conc.db'}")
    rec = _sample_record("REQ-CONC-001")
    payload = WorkflowCreatePayload(record=rec)

    def create_once(_):
        try:
            env, created = svc.create_workflow(
                tenant_id="tenant:cmo_agent",
                actor="CMO_AGENT",
                payload=payload,
                idempotency_key="idem-conc-1",
            )
            return ("CREATED" if created else "REPLAY", env.version)
        except CmoWorkflowConflictError:
            return ("CONFLICT", 0)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(create_once, range(6)))

    created_count = sum(1 for r, _ in results if r == "CREATED")
    assert created_count == 1

    # Transaction rollback on audit failure leaves no partial workflow record
    rec_rb = _sample_record("REQ-RB-001")

    from sqlalchemy.orm import Session
    real_flush = Session.flush

    def failing_flush(self, *args, **kwargs):
        if any(getattr(obj, "request_id", None) == "REQ-RB-001" for obj in self.new):
            raise SQLAlchemyError("simulated DB failure")
        return real_flush(self, *args, **kwargs)

    monkeypatch.setattr(Session, "flush", failing_flush)
    with pytest.raises(SQLAlchemyError):
        svc.create_workflow(
            tenant_id="tenant:cmo_agent",
            actor="CMO_AGENT",
            payload=WorkflowCreatePayload(record=rec_rb),
            idempotency_key="idem-rb-1",
        )
    monkeypatch.undo()
    with pytest.raises(Exception):
        svc.get_workflow(tenant_id="tenant:cmo_agent", request_id="REQ-RB-001")


def test_cmo_openapi_and_ready_check(cmo_client):
    client, _, _, _ = cmo_client
    openapi = client.get("/openapi.json").json()
    assert "/cmo/workflows" in openapi["paths"]
    assert "/cmo/workflows/{request_id}" in openapi["paths"]
    ready = client.get("/ready").json()
    assert ready["checks"]["cmo_db"] == "ok"


def test_cmo_tantra_only_entitlement_human_transition_and_prod_migration_guard(cmo_client, tmp_path, monkeypatch):
    client, _, current_identity, _ = cmo_client

    # 1. TANTRA-only entitlement (without CMO_AGENT) must be rejected (403)
    monkeypatch.setenv("AUTH_ENTITLED_APPS_TANTRA_ONLY_ACTOR", "TANTRA")
    current_identity["id"] = AuthIdentity(
        actor="TANTRA_ONLY_ACTOR",
        roles=["ecosystem-reader"],
        auth_method="EdDSA",
        issuer="https://sarathi.bhiv.internal/authority",
        is_tantra_verified=True,
    )
    rec_t = _sample_record("REQ-TANTRA-ONLY")
    resp_t = client.post(
        "/cmo/workflows",
        json={"record": rec_t.model_dump(mode="json")},
        headers={"Idempotency-Key": "idem-tantra-only"},
    )
    assert resp_t.status_code == 403

    # Restore entitled CMO_AGENT identity
    current_identity["id"] = AuthIdentity(
        actor="CMO_AGENT",
        roles=["ecosystem-reader"],
        auth_method="EdDSA",
        issuer="https://sarathi.bhiv.internal/authority",
        is_tantra_verified=True,
    )

    # 2. Invalid human approval transition from CONFLICT_DETECTED -> APPROVED is rejected (409)
    rec_conflict = _sample_record("REQ-CONF-01", status=WorkflowStatus.CONFLICT_DETECTED)
    c_resp = client.post(
        "/cmo/workflows",
        json={"record": rec_conflict.model_dump(mode="json")},
        headers={"Idempotency-Key": "idem-conf-01"},
    )
    assert c_resp.status_code == 201
    bad_approve = client.patch(
        "/cmo/workflows/REQ-CONF-01",
        json={
            "status": "APPROVED",
            "approval": {
                "request_id": "REQ-CONF-01",
                "decision": "APPROVED",
                "reviewer": "Aditi Rao",
                "decision_notes": "Should be blocked",
            },
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        headers={"If-Match": '"1"', "Idempotency-Key": "idem-conf-upd"},
    )
    assert bad_approve.status_code == 409

    # 3. Production startup must not auto-migrate non-sqlite DB unless CMO_AUTO_MIGRATE=true
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("CMO_AUTO_MIGRATE", raising=False)
    called = {"migrate": 0}
    monkeypatch.setattr("services.cmo.service.configure_cmo_engine", lambda url: object())
    monkeypatch.setattr(
        "services.cmo.service.migrate_cmo_schema",
        lambda engine: called.__setitem__("migrate", called["migrate"] + 1),
    )
    CmoWorkflowService(database_url="postgresql://user:pass@localhost:5432/masterdb")
    assert called["migrate"] == 0
