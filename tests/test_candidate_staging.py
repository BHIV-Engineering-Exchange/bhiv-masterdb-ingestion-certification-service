"""
Tests for Metadata-Only Candidate Staging Workflow (CWC Badlapur Pilot Verification).

Covers:
1. Exact CWC pilot payload compatibility (all metadata preserved, including station & 3 CSV files).
2. Missing mandatory metadata & inconsistent licence/data-quality flags.
3. Invalid SHA-256 format, invalid coordinates, incorrect total row count, and missing file metadata.
4. Pending external storage semantics (and server-side PENDING enforcement).
5. Invalid, unauthorized, and fail-closed authentication/authorization.
6. Canonical registration & discoverability prevention (including client override rejection).
7. Cryptographic & structured audit logging.
8. Duplicate candidate registration rejection (by ID, dataset_id, and metadata fingerprint).
9. Production-write prevention (zero target DB / certification / registry writes).
10. OpenAPI visibility & backward compatibility with minimal staging payloads and existing APIs.
"""
import copy
import logging
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

import main
from auth.constants import ADMIN_ROLE
from auth.service import AuthService
from services.candidate_staging_service import CandidateStagingService
from services.crypto_audit_emitter import CryptoAuditEmitter
from services.sql_artifact_store import SqlArtifactStore, TargetDatasetRecord, TargetDatasetSummary
from tests.identity_fixtures import get_test_auth_headers


def cwc_badlapur_pilot_payload() -> Dict[str, Any]:
    """Approved-schema representation of CWC Badlapur water quality (Ulhas river), 1993-2025."""
    return {
        "candidate_id": "cand-cwc-badlapur-wq-1993-2025",
        "dataset_id": "cwc-badlapur-water-quality-1993-2025",
        "name": "CWC Badlapur water quality (Ulhas river), 1993-2025",
        "description": (
            "Physical, chemical and biological water-quality sampling records for "
            "CWC's Badlapur station, Thane district"
        ),
        "provenance": {
            "source_owner": "Central Water Commission (CWC)",
            "source_system": "NWIC National Water Data Portal",
            "received_via": "files received via Hemanth, AIAIC",
            "attribution": (
                "Source: Central Water Commission (CWC), Ministry of Jal Shakti, "
                "via NWIC's National Water Data Portal."
            ),
            "sender_reference": "sender README",
        },
        "station": {
            "name": "Badlapur",
            "river": "Ulhas",
            "latitude": 19.16222222,
            "longitude": 73.25416667,
            "crs": "not stated by source",
        },
        "licence": {
            "identifier": "GODL-India",
            "recorded_by": "AIAIC",
            "verification_status": "UNVERIFIED",
            "evidence_ref": None,
            "notes": "GODL-India, subject to source-owner/licence verification.",
        },
        "temporal_coverage": {
            "observation_start": "1993-07-02",
            "observation_end": "2025-04-25",
            "received_date": "2026-12-22",
        },
        "storage_reference": {
            "status": "PENDING",
            "location": None,
            "notes": "External storage is still being finalized.",
        },
        "structural_validation": {
            "status": "MATCHED",
            "sha256_status": "MATCHED",
            "row_count_status": "MATCHED",
            "file_count": 3,
            "declared_row_count": 1655,
            "file_format": "CSV",
            "reference_source": "sender README",
            "files": [
                {
                    "filename": "Badlapur_biological_parameters_1993-2025.csv",
                    "format": "CSV",
                    "encoding": "UTF-8",
                    "row_count": 539,
                    "columns": 23,
                    "sha256": "c7cb5a79482c209d8e8586e8f7dec201188d08cf3dfba9398bba0c23f0859059",
                },
                {
                    "filename": "Badlapur_chemical_parameters_1993-2025.csv",
                    "format": "CSV",
                    "encoding": "UTF-8",
                    "row_count": 558,
                    "columns": 52,
                    "sha256": "fb83b7271a4702caa98d07b1ae3f118ff094787bc5eb887276856cb3b3894e55",
                },
                {
                    "filename": "Badlapur_physical_parameters_1993-2025.csv",
                    "format": "CSV",
                    "encoding": "UTF-8",
                    "row_count": 558,
                    "columns": 25,
                    "sha256": "074b29711039306d6c0898f967b91a33eb301e978dc0b2990973f41cf642eaa6",
                },
            ],
            "notes": "Structural checks completed; SHA-256 and row counts match sender README.",
        },
        "data_quality_validation": {
            "status": "NOT_CHECKED",
            "values_checked": False,
            "calibrated": False,
            "notes": "Data values not independently verified or calibrated.",
        },
    }


@pytest.fixture
def client() -> TestClient:
    return TestClient(main.app)


@pytest.fixture
def admin_headers() -> Dict[str, str]:
    return get_test_auth_headers(actor="kavy-owner", roles=[ADMIN_ROLE, "operator"])


@pytest.fixture
def operator_headers() -> Dict[str, str]:
    return get_test_auth_headers(actor="test-operator", roles=["operator", "ingest:operator"])


@pytest.fixture
def viewer_headers() -> Dict[str, str]:
    return get_test_auth_headers(actor="test-viewer", roles=["viewer", "ecosystem-reader"])


# 1. Exact CWC pilot payload compatibility
def test_1_exact_cwc_pilot_payload_compatibility(client: TestClient, admin_headers: Dict[str, str]):
    payload = cwc_badlapur_pilot_payload()
    resp = client.post("/candidates/stage", json=payload, headers=admin_headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()

    assert body["candidate_id"] == "cand-cwc-badlapur-wq-1993-2025"
    assert body["dataset_id"] == "cwc-badlapur-water-quality-1993-2025"
    assert body["name"] == "CWC Badlapur water quality (Ulhas river), 1993-2025"

    # Server-enforced governance defaults
    assert body["canonical"] is False
    assert body["discoverable"] is False
    assert body["storage_status"] == "PENDING"
    assert body["authorization_status"] == "PENDING_AUTHORIZATION"
    assert body["publication_status"] == "STAGED_METADATA_ONLY"
    assert body["certification_eligible"] is False
    assert body["production_writes_performed"] is False

    # Full provenance & station preservation
    assert body["provenance"]["source_owner"] == "Central Water Commission (CWC)"
    assert body["provenance"]["source_system"] == "NWIC National Water Data Portal"
    assert body["provenance"]["received_via"] == "files received via Hemanth, AIAIC"
    assert "Ministry of Jal Shakti" in body["provenance"]["attribution"]
    assert body["station"]["name"] == "Badlapur"
    assert body["station"]["river"] == "Ulhas"
    assert body["station"]["latitude"] == pytest.approx(19.16222222)
    assert body["station"]["longitude"] == pytest.approx(73.25416667)
    assert body["station"]["crs"] == "not stated by source"

    # Licence, temporal & file manifest preservation
    assert body["licence"]["identifier"] == "GODL-India"
    assert body["licence"]["recorded_by"] == "AIAIC"
    assert body["licence"]["verification_status"] == "UNVERIFIED"
    assert body["temporal_coverage"]["observation_start"] == "1993-07-02"
    assert body["temporal_coverage"]["observation_end"] == "2025-04-25"
    assert body["temporal_coverage"]["received_date"] == "2026-12-22"

    assert body["structural_validation"]["declared_row_count"] == 1655
    assert body["structural_validation"]["file_count"] == 3
    files = body["structural_validation"]["files"]
    assert len(files) == 3
    assert files[0]["filename"] == "Badlapur_biological_parameters_1993-2025.csv"
    assert files[0]["format"] == "CSV"
    assert files[0]["encoding"] == "UTF-8"
    assert files[0]["row_count"] == 539
    assert files[0]["columns"] == 23
    assert files[0]["sha256"] == "c7cb5a79482c209d8e8586e8f7dec201188d08cf3dfba9398bba0c23f0859059"
    assert body["data_quality_validation"]["status"] == "NOT_CHECKED"
    assert body["data_quality_validation"]["values_checked"] is False
    assert body["data_quality_validation"]["calibrated"] is False

    assert body["submitted_by"] == "kavy-owner"
    assert len(body["record_sha256"]) == 64

    listed = client.get("/candidates/staged", headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    fetched = client.get(f"/candidates/staged/{body['candidate_id']}", headers=admin_headers)
    assert fetched.status_code == 200
    assert fetched.json()["record_sha256"] == body["record_sha256"]

    # Unapproved placeholder fields from draft JSON must be rejected rather than silently discarded
    raw_draft = copy.deepcopy(payload)
    raw_draft["_note"] = "draft placeholder"
    assert client.post("/candidates/stage", json=raw_draft, headers=admin_headers).status_code == 422

    raw_state = copy.deepcopy(payload)
    raw_state["state"] = "proposed"
    assert client.post("/candidates/stage", json=raw_state, headers=admin_headers).status_code == 422


# 2. Missing mandatory metadata & inconsistent validation metadata
@pytest.mark.parametrize(
    "missing_field",
    ["name", "description", "provenance", "licence", "temporal_coverage", "structural_validation"],
)
def test_2a_missing_mandatory_metadata_rejected(
    client: TestClient, admin_headers: Dict[str, str], missing_field: str
):
    payload = cwc_badlapur_pilot_payload()
    del payload[missing_field]
    resp = client.post("/candidates/stage", json=payload, headers=admin_headers)
    assert resp.status_code == 422, resp.text


def test_2b_inconsistent_licence_and_quality_metadata_rejected(
    client: TestClient, admin_headers: Dict[str, str]
):
    bad_licence = cwc_badlapur_pilot_payload()
    bad_licence["licence"]["verification_status"] = "VERIFIED"
    assert client.post("/candidates/stage", json=bad_licence, headers=admin_headers).status_code == 422

    bad_quality = cwc_badlapur_pilot_payload()
    bad_quality["data_quality_validation"]["status"] = "VERIFIED"
    bad_quality["data_quality_validation"]["values_checked"] = False
    assert client.post("/candidates/stage", json=bad_quality, headers=admin_headers).status_code == 422

    bad_dates = cwc_badlapur_pilot_payload()
    bad_dates["temporal_coverage"]["observation_start"] = "2025-04-26"
    assert client.post("/candidates/stage", json=bad_dates, headers=admin_headers).status_code == 422


# 3. Invalid SHA-256 format, invalid coordinates, incorrect total row count, missing file metadata
@pytest.mark.parametrize(
    "bad_sha",
    [
        "abc123",  # too short
        "z" * 64,  # non-hex
        "c7cb5a79482c209d8e8586e8f7dec201188d08cf3dfba9398bba0c23f0859059ff",  # too long
        "",
    ],
)
def test_3a_invalid_sha256_format_rejected(
    client: TestClient, admin_headers: Dict[str, str], bad_sha: str
):
    payload = cwc_badlapur_pilot_payload()
    payload["structural_validation"]["files"][0]["sha256"] = bad_sha
    resp = client.post("/candidates/stage", json=payload, headers=admin_headers)
    assert resp.status_code == 422, resp.text


@pytest.mark.parametrize(
    "lat,lon",
    [
        (90.0001, 73.25),
        (-90.0001, 73.25),
        (19.16, 180.0001),
        (19.16, -180.0001),
        ("not-a-number", 73.25),
    ],
)
def test_3b_invalid_coordinates_rejected(
    client: TestClient, admin_headers: Dict[str, str], lat: Any, lon: Any
):
    payload = cwc_badlapur_pilot_payload()
    payload["station"]["latitude"] = lat
    payload["station"]["longitude"] = lon
    resp = client.post("/candidates/stage", json=payload, headers=admin_headers)
    assert resp.status_code == 422, resp.text


def test_3c_incorrect_total_row_count_rejected(client: TestClient, admin_headers: Dict[str, str]):
    # declared_row_count != sum of per-file rows (539+558+558 = 1655)
    payload = cwc_badlapur_pilot_payload()
    payload["structural_validation"]["declared_row_count"] = 1656
    resp = client.post("/candidates/stage", json=payload, headers=admin_headers)
    assert resp.status_code == 422, resp.text

    # file_count mismatch
    payload2 = cwc_badlapur_pilot_payload()
    payload2["structural_validation"]["file_count"] = 2
    resp2 = client.post("/candidates/stage", json=payload2, headers=admin_headers)
    assert resp2.status_code == 422, resp2.text

    # duplicate filename in manifest
    payload3 = cwc_badlapur_pilot_payload()
    payload3["structural_validation"]["files"][1]["filename"] = payload3["structural_validation"]["files"][0]["filename"]
    resp3 = client.post("/candidates/stage", json=payload3, headers=admin_headers)
    assert resp3.status_code == 422, resp3.text


def test_3d_missing_file_metadata_rejected(client: TestClient, admin_headers: Dict[str, str]):
    # Empty files list
    payload_empty = cwc_badlapur_pilot_payload()
    payload_empty["structural_validation"]["files"] = []
    assert client.post("/candidates/stage", json=payload_empty, headers=admin_headers).status_code == 422

    # Omitted files key
    payload_omitted = cwc_badlapur_pilot_payload()
    del payload_omitted["structural_validation"]["files"]
    assert client.post("/candidates/stage", json=payload_omitted, headers=admin_headers).status_code == 422

    # File entry missing sha256
    payload_no_sha = cwc_badlapur_pilot_payload()
    del payload_no_sha["structural_validation"]["files"][0]["sha256"]
    assert client.post("/candidates/stage", json=payload_no_sha, headers=admin_headers).status_code == 422

    # File entry missing row_count
    payload_no_rows = cwc_badlapur_pilot_payload()
    del payload_no_rows["structural_validation"]["files"][0]["row_count"]
    assert client.post("/candidates/stage", json=payload_no_rows, headers=admin_headers).status_code == 422


# 4. Pending external storage handling & enforcement
def test_4_pending_external_storage_enforced(client: TestClient, admin_headers: Dict[str, str]):
    # Omitted storage_reference defaults cleanly to PENDING
    payload = cwc_badlapur_pilot_payload()
    del payload["storage_reference"]
    resp = client.post("/candidates/stage", json=payload, headers=admin_headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["storage_status"] == "PENDING"
    assert body["storage_reference"]["status"] == "PENDING"
    assert body["storage_reference"]["location"] is None

    # Literal "PENDING" location with status PENDING normalizes cleanly to None
    payload2 = cwc_badlapur_pilot_payload()
    payload2["candidate_id"] = "cand-pending-literal"
    payload2["dataset_id"] = "ds-pending-literal"
    payload2["name"] = "Second pilot staging check"
    payload2["storage_reference"] = {"status": "PENDING", "location": "PENDING"}
    resp2 = client.post("/candidates/stage", json=payload2, headers=admin_headers)
    assert resp2.status_code == 201, resp2.text
    assert resp2.json()["storage_reference"]["location"] is None

    # Attempting to bypass PENDING storage on staging (FINALIZED or PROVISIONING or concrete location) fails 422
    bad_finalized = cwc_badlapur_pilot_payload()
    bad_finalized["candidate_id"] = "cand-bad-finalized"
    bad_finalized["storage_reference"] = {"status": "FINALIZED", "location": "s3://fake-bucket/cwc"}
    assert client.post("/candidates/stage", json=bad_finalized, headers=admin_headers).status_code == 422

    bad_pending_uri = cwc_badlapur_pilot_payload()
    bad_pending_uri["candidate_id"] = "cand-bad-pending-uri"
    bad_pending_uri["storage_reference"] = {"status": "PENDING", "location": "s3://not-allowed-yet"}
    assert client.post("/candidates/stage", json=bad_pending_uri, headers=admin_headers).status_code == 422


# 5. Authentication, authorization & fail-closed security configuration
def test_5_authentication_authorization_and_fail_closed(
    client: TestClient, viewer_headers: Dict[str, str], operator_headers: Dict[str, str], monkeypatch
):
    payload = cwc_badlapur_pilot_payload()

    # Anonymous / unauthenticated -> 401
    assert client.post("/candidates/stage", json=payload).status_code == 401
    assert client.get("/candidates/staged").status_code == 401
    assert client.get(f"/candidates/staged/{payload['candidate_id']}").status_code == 401

    # Invalid JWT -> 401
    bad_headers = {"Authorization": "Bearer invalid.jwt.token"}
    assert client.post("/candidates/stage", json=payload, headers=bad_headers).status_code == 401

    # Viewer role -> 403
    assert client.post("/candidates/stage", json=payload, headers=viewer_headers).status_code == 403
    assert client.get("/candidates/staged", headers=viewer_headers).status_code == 403

    # Actor named "admin" with only viewer role must be denied (no actor-name bypass)
    spoof_admin_name = get_test_auth_headers(actor="admin", roles=["viewer"])
    assert client.post("/candidates/stage", json=payload, headers=spoof_admin_name).status_code == 403

    # Fail closed in production when authoritative asymmetric keys are missing
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("AUTH_JWT_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("AUTH_JWT_PUBLIC_KEY_PATH", raising=False)
    monkeypatch.delenv("AUTH_SARATHI_PINNED_KEYS", raising=False)
    with pytest.raises(RuntimeError, match="AUTH_JWT_PUBLIC_KEY"):
        AuthService()

    main.auth_service._public_key_pem = None
    main.auth_service._sarathi_enabled = False
    resp_prod_fail = client.post("/candidates/stage", json=payload, headers=operator_headers)
    assert resp_prod_fail.status_code in (401, 503)


# 6. Canonical registration & discoverability prevention (including client override rejection)
@pytest.mark.parametrize(
    "override_field,override_value",
    [
        ("canonical", True),
        ("discoverable", True),
        ("authorization_status", "APPROVED"),
        ("storage_status", "FINALIZED"),
        ("certification_eligible", True),
        ("publication_status", "PUBLISHED"),
    ],
)
def test_6a_client_governance_overrides_rejected(
    client: TestClient, admin_headers: Dict[str, str], override_field: str, override_value: Any
):
    tampered = cwc_badlapur_pilot_payload()
    tampered[override_field] = override_value
    resp = client.post("/candidates/stage", json=tampered, headers=admin_headers)
    assert resp.status_code == 422


def test_6b_canonical_and_discoverability_remain_disabled(
    client: TestClient, admin_headers: Dict[str, str]
):
    before_pkg_ids = {p.package_id for p in main.package_registry_service.list_all()}
    before_discovery_count = client.get("/discovery/packages", headers=admin_headers).json()["count"]
    before_datasets_count = client.get("/datasets", headers=admin_headers).json()["count"]
    before_sources_count = len(client.get("/sources", headers=admin_headers).json())

    payload = cwc_badlapur_pilot_payload()
    resp = client.post("/candidates/stage", json=payload, headers=admin_headers)
    assert resp.status_code == 201
    assert resp.json()["canonical"] is False
    assert resp.json()["discoverable"] is False
    assert resp.json()["authorization_status"] == "PENDING_AUTHORIZATION"

    after_pkgs = main.package_registry_service.list_all()
    assert {p.package_id for p in after_pkgs} == before_pkg_ids
    assert all(p.dataset_id != payload["dataset_id"] for p in after_pkgs)

    discovery_resp = client.get("/discovery/packages", headers=admin_headers).json()
    assert discovery_resp["count"] == before_discovery_count
    assert all(p["dataset_id"] != payload["dataset_id"] for p in discovery_resp["packages"])

    datasets_resp = client.get("/datasets", headers=admin_headers).json()
    assert datasets_resp["count"] == before_datasets_count
    assert all(d.get("dataset_id") != payload["dataset_id"] for d in datasets_resp["datasets"])

    assert client.get(f"/status/{payload['dataset_id']}").status_code == 404
    assert client.get(f"/report/{payload['dataset_id']}").status_code == 404
    sources_after = client.get("/sources", headers=admin_headers).json()
    assert len(sources_after) == before_sources_count
    assert all(s["source_id"] != payload["dataset_id"] for s in sources_after)

    caps = client.get("/capabilities", headers=admin_headers)
    assert caps.status_code == 200
    assert all(
        payload["dataset_id"] not in (c.get("dataset_id") or "")
        and "Badlapur" not in (c.get("capability_name") or "")
        for c in caps.json()
    )
    assert client.get("/capabilities?search=Badlapur", headers=admin_headers).json() == []


# 7. Audit logging
def test_7_audit_logging_identifies_submitting_actor(
    client: TestClient, operator_headers: Dict[str, str], caplog
):
    before_len = len(main.production_audit_emitter.get_chain())
    payload = cwc_badlapur_pilot_payload()

    with caplog.at_level(logging.INFO, logger="masterdb.audit"):
        resp = client.post("/candidates/stage", json=payload, headers=operator_headers)
    assert resp.status_code == 201

    chain = main.production_audit_emitter.get_chain()
    assert len(chain) == before_len + 1
    latest = chain[-1]
    assert latest.event_type == "CANDIDATE_STAGED"
    assert latest.actor == "test-operator"
    assert latest.payload["candidate_id"] == payload["candidate_id"]
    assert latest.payload["canonical"] is False
    assert latest.payload["discoverable"] is False
    assert latest.payload["storage_status"] == "PENDING"

    assert any(
        "candidate.stage" in rec.message
        and "actor=test-operator" in rec.message
        and payload["candidate_id"] in rec.message
        for rec in caplog.records
    )
    assert resp.json()["audit_history"][0]["event"] == "CANDIDATE_STAGED_METADATA_ONLY"
    assert resp.json()["audit_history"][0]["actor"] == "test-operator"


# 8. Duplicate candidate handling
def test_8_duplicate_candidate_registration_rejected(client: TestClient, admin_headers: Dict[str, str]):
    payload = cwc_badlapur_pilot_payload()
    assert client.post("/candidates/stage", json=payload, headers=admin_headers).status_code == 201

    # Duplicate by explicit candidate_id -> 409
    assert client.post("/candidates/stage", json=payload, headers=admin_headers).status_code == 409

    # Duplicate by metadata fingerprint even when candidate_id and dataset_id differ -> 409
    dup_meta = copy.deepcopy(payload)
    dup_meta["candidate_id"] = "cand-different-id"
    dup_meta["dataset_id"] = "ds-different-id"
    dup_meta["name"] = "  cwc badlapur water quality (ulhas river), 1993-2025  "
    assert client.post("/candidates/stage", json=dup_meta, headers=admin_headers).status_code == 409

    # Duplicate by dataset_id -> 409
    dup_ds = copy.deepcopy(payload)
    dup_ds["candidate_id"] = "cand-another-id"
    dup_ds["name"] = "Distinct Name Same Dataset ID"
    assert client.post("/candidates/stage", json=dup_ds, headers=admin_headers).status_code == 409

    assert client.get("/candidates/staged", headers=admin_headers).json()["count"] == 1


# 9. Production-write prevention
def test_9_production_write_prevention(client: TestClient, admin_headers: Dict[str, str], tmp_path):
    db_path = tmp_path / "staging_isolation.db"
    sql_store = SqlArtifactStore(f"sqlite:///{db_path}", store_name="staged_candidates")
    emitter = CryptoAuditEmitter(store=SqlArtifactStore(f"sqlite:///{db_path}", store_name="audit"))
    main.candidate_staging_service = CandidateStagingService(store=sql_store, audit_emitter=emitter)

    jobs_before = len(main.database_router_service.list_jobs())
    payload = cwc_badlapur_pilot_payload()
    resp = client.post("/candidates/stage", json=payload, headers=admin_headers)
    assert resp.status_code == 201
    assert resp.json()["production_writes_performed"] is False

    with Session(sql_store._engine) as session:
        assert session.execute(select(TargetDatasetSummary)).scalars().all() == []
        assert session.execute(select(TargetDatasetRecord)).scalars().all() == []
    assert len(main.database_router_service.list_jobs()) == jobs_before
    assert sql_store.get_target_dataset("MetadataDB", payload["dataset_id"]) is None

    # Attempting to ingest the staged candidate's dataset_id into a target database must be rejected
    ingest_resp = client.post(
        "/ingest",
        json={
            "dataset_id": payload["dataset_id"],
            "target_database": "MetadataDB",
            "source_format": "JSON",
            "records": [{"sample": 1}],
        },
        headers=admin_headers,
    )
    assert ingest_resp.status_code in (400, 403, 404, 422)
    assert sql_store.get_target_dataset("MetadataDB", payload["dataset_id"]) is None


# 10. OpenAPI & backward compatibility with minimal staging payload
def test_10_openapi_and_backward_compatibility(client: TestClient, admin_headers: Dict[str, str]):
    spec = client.get("/openapi.json").json()
    assert "/candidates/stage" in spec["paths"]
    assert "/candidates/staged" in spec["paths"]
    assert "/candidates/staged/{candidate_id}" in spec["paths"]
    assert "CandidateStageRequest" in spec["components"]["schemas"]
    assert "StagedCandidateRecord" in spec["components"]["schemas"]
    assert "StationMetadata" in spec["components"]["schemas"]

    # Minimal backward-compatible payload without optional station, attribution, received_via, format/encoding/columns
    minimal_payload = {
        "name": "Minimal Backward Compatible Candidate",
        "description": "Metadata-only candidate without optional station or file format extras.",
        "provenance": {
            "source_owner": "Example Agency",
            "source_system": "Example Portal",
        },
        "licence": {
            "identifier": "GODL-India",
            "recorded_by": "AIAIC",
        },
        "temporal_coverage": {
            "observation_start": "2020-01-01",
            "observation_end": "2020-12-31",
            "received_date": "2026-12-22",
        },
        "structural_validation": {
            "file_count": 1,
            "declared_row_count": 10,
            "file_format": "CSV",
            "reference_source": "sender README",
            "files": [
                {
                    "filename": "sample.csv",
                    "sha256": "a" * 64,
                    "row_count": 10,
                }
            ],
        },
    }
    resp = client.post("/candidates/stage", json=minimal_payload, headers=admin_headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["station"] is None
    assert body["canonical"] is False
    assert body["discoverable"] is False
    assert body["storage_status"] == "PENDING"
    assert body["authorization_status"] == "PENDING_AUTHORIZATION"
