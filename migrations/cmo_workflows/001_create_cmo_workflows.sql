-- Migration 001: Create `cmo` schema and durable `cmo_workflows` / `cmo_workflow_audit` tables.
-- Target: PostgreSQL 16 (prepared locally; execute only under authorized migration window).

CREATE SCHEMA IF NOT EXISTS cmo;

CREATE TABLE IF NOT EXISTS cmo.cmo_workflows (
    id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    request_id VARCHAR(128) NOT NULL,
    status VARCHAR(64) NOT NULL,
    department VARCHAR(128) NOT NULL DEFAULT 'Marketing',
    trace_id VARCHAR(128),
    version INTEGER NOT NULL DEFAULT 1,
    idempotency_key VARCHAR(128),
    payload_hash VARCHAR(64) NOT NULL,
    record_json TEXT NOT NULL,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL,
    CONSTRAINT uq_cmo_tenant_request UNIQUE (tenant_id, request_id),
    CONSTRAINT uq_cmo_tenant_idempotency UNIQUE (tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS ix_cmo_tenant_status_created
    ON cmo.cmo_workflows (tenant_id, status, created_at);
CREATE INDEX IF NOT EXISTS ix_cmo_tenant_dept
    ON cmo.cmo_workflows (tenant_id, department);
CREATE INDEX IF NOT EXISTS ix_cmo_trace_id
    ON cmo.cmo_workflows (trace_id);

CREATE TABLE IF NOT EXISTS cmo.cmo_workflow_audit (
    id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(128) NOT NULL,
    request_id VARCHAR(128) NOT NULL,
    action VARCHAR(64) NOT NULL,
    actor VARCHAR(128) NOT NULL,
    version INTEGER NOT NULL,
    idempotency_key VARCHAR(128),
    trace_id VARCHAR(128),
    details_json TEXT NOT NULL,
    created_at VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_cmo_audit_tenant_req
    ON cmo.cmo_workflow_audit (tenant_id, request_id, id);
