-- Rollback 001: Drop CMO workflow tables (preserves `cmo` schema if shared).
DROP TABLE IF EXISTS cmo.cmo_workflow_audit;
DROP TABLE IF EXISTS cmo.cmo_workflows;
