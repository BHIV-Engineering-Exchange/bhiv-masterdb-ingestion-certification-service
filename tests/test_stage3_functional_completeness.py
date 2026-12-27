"""Stage 3 Regression Tests: Registry, Versioning, Validation, Certification, Search, Pagination & Retrieval."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import main
from bcaes_registry.models import RegisterObjectRequest, RegistryType, UpdateObjectRequest
from bcaes_registry.service import BCAESRegistryService
from models import CertificationState, PackageStatus
from services.artifact_store import ArtifactStore
from services.certification_service import CertificationService
from services.dataset_retrieval_service import DatasetRetrievalService
from services.knowledge_object_service import KnowledgeObjectService
from services.package_registry_service import (
    InvalidTransitionError,
    PackageAlreadyExistsError,
    PackageNotFoundError,
    PackageRegistryService,
)
from services.report_service import ReportService
from services.retrieval_readiness_service import RetrievalReadinessService
from services.runtime_discovery_service import RuntimeDiscoveryService
from services.sql_artifact_store import SqlArtifactStore
from services.validation_service import ValidationService


@pytest.fixture
def isolated_platform(tmp_path: Path):
    reports = ArtifactStore(reports_dir=str(tmp_path / "reports"))
    report_svc = ReportService(artifact_store=reports)
    registry = PackageRegistryService(store_dir=str(tmp_path / "registry"), report_service=report_svc)
    ko_svc = KnowledgeObjectService(registry=registry, store_dir=str(tmp_path / "knowledge_objects"))
    readiness = RetrievalReadinessService(
        registry=registry,
        knowledge_object_service=ko_svc,
        store_dir=str(tmp_path / "retrieval_evidence"),
        report_service=report_svc,
    )
    retrieval = DatasetRetrievalService(
        registry=registry,
        knowledge_object_service=ko_svc,
        retrieval_readiness_service=readiness,
    )
    discovery = RuntimeDiscoveryService(registry=registry)
    validation = ValidationService(artifact_store=reports)
    certification = CertificationService(
        validation_service=validation,
        artifact_store=reports,
        package_registry=registry,
    )

    orig = (
        main.package_registry_service,
        main.knowledge_object_service,
        main.retrieval_readiness_service,
        main.dataset_retrieval_service,
        main.runtime_discovery_service,
    )
    main.package_registry_service = registry
    main.knowledge_object_service = ko_svc
    main.retrieval_readiness_service = readiness
    main.dataset_retrieval_service = retrieval
    main.runtime_discovery_service = discovery
    token, _ = main.auth_service.issue_token("stage3-admin", ["bhiv-admin", "operator"])
    client = TestClient(main.app, headers={"Authorization": f"Bearer {token}"})
    try:
        yield {
            "client": client,
            "registry": registry,
            "ko_svc": ko_svc,
            "readiness": readiness,
            "retrieval": retrieval,
            "discovery": discovery,
            "validation": validation,
            "certification": certification,
            "reports": reports,
            "tmp_path": tmp_path,
        }
    finally:
        (
            main.package_registry_service,
            main.knowledge_object_service,
            main.retrieval_readiness_service,
            main.dataset_retrieval_service,
            main.runtime_discovery_service,
        ) = orig


def _promote_certified(registry: PackageRegistryService, package_id: str) -> None:
    for st in (
        PackageStatus.INGESTED,
        PackageStatus.VALIDATED,
        PackageStatus.VERIFIED,
        PackageStatus.CERTIFIED,
    ):
        registry.promote(package_id, st, actor="pipeline", reason=f"move to {st.value}")


def test_registration_duplicate_detection_and_deterministic_lookup(isolated_platform) -> None:
    registry: PackageRegistryService = isolated_platform["registry"]
    p1 = registry.register(
        dataset_id="ds-dup",
        dataset_version="1.0.0",
        schema_version="1.0",
        board="AI",
        medium="text",
        language="en",
        owner="alice",
        package_id="pkg-fixed-01",
    )
    with pytest.raises(PackageAlreadyExistsError):
        registry.register(
            dataset_id="ds-dup",
            dataset_version="1.0.0",
            schema_version="1.0",
            board="AI",
            medium="text",
            language="en",
            owner="alice",
            package_id="pkg-fixed-01",
        )

    p2 = registry.register(
        dataset_id="ds-dup",
        dataset_version="1.0.0",
        schema_version="1.0",
        board="AI",
        medium="text",
        language="en",
        owner="alice",
        package_id="pkg-fixed-02",
    )
    dups = registry.find_duplicate_versions()
    assert dups == {"ds-dup@1.0.0": ["pkg-fixed-01", "pkg-fixed-02"]}
    # Deterministic newest tie-break returns p2, not arbitrary alphabetical first
    assert registry.get_by_dataset_id("ds-dup").package_id == p2.package_id
    assert p1.package_id != p2.package_id


def test_current_and_historical_version_retrieval_and_provenance(isolated_platform) -> None:
    client: TestClient = isolated_platform["client"]
    registry: PackageRegistryService = isolated_platform["registry"]
    ko_svc: KnowledgeObjectService = isolated_platform["ko_svc"]

    # Deliberately give v1 a lexicographically smaller package_id than v2
    v1 = registry.register(
        dataset_id="ds-ver",
        dataset_version="1.0.0",
        schema_version="1.0",
        board="Science",
        medium="csv",
        language="en",
        owner="bob",
        package_id="pkg-0001-v1",
    )
    _promote_certified(registry, v1.package_id)
    ko_svc.register_object(package_id=v1.package_id, source_reference="src://v1", derivation_path=["ingest-v1"])

    v2 = registry.register(
        dataset_id="ds-ver",
        dataset_version="2.0.0",
        schema_version="2.0",
        board="Science",
        medium="csv",
        language="en",
        owner="bob",
        package_id="pkg-zzzz-v2",
    )
    _promote_certified(registry, v2.package_id)
    ko_svc.register_object(package_id=v2.package_id, source_reference="src://v2", derivation_path=["ingest-v2"])

    # Default current-version lookup MUST select v2 (NOT pkg-0001-v1!)
    cur = client.get("/datasets/ds-ver")
    assert cur.status_code == 200
    assert cur.json()["package_id"] == v2.package_id
    assert cur.json()["dataset_version"] == "2.0.0"

    # Historical version via path and query param remains intact & immutable
    hist_path = client.get("/datasets/ds-ver/versions/1.0.0")
    assert hist_path.status_code == 200
    assert hist_path.json()["package_id"] == v1.package_id
    assert hist_path.json()["schema_version"] == "1.0"

    hist_q = client.get("/datasets/ds-ver", params={"dataset_version": "1.0.0"})
    assert hist_q.status_code == 200
    assert hist_q.json()["package_id"] == v1.package_id

    # Schema fallback reflects current version (2.0), not alphabetical first (1.0)
    schema = client.get("/datasets/ds-ver/schema")
    assert schema.status_code == 200
    assert schema.json()["schema_version"] == "2.0"

    # Versions list is deterministically newest-first
    versions = client.get("/datasets/ds-ver/versions")
    assert versions.status_code == 200
    body = versions.json()
    assert body["version_count"] == 2
    assert [v["dataset_version"] for v in body["versions"]] == ["2.0.0", "1.0.0"]
    assert body["latest"]["package_id"] == v2.package_id

    # Provenance distinguishes current vs historical version
    prov_cur = client.get("/datasets/ds-ver/provenance")
    assert prov_cur.status_code == 200
    assert prov_cur.json()["package_id"] == v2.package_id
    assert prov_cur.json()["masterdb_lineage"]["source_reference"] == "src://v2"

    prov_v1 = client.get("/datasets/ds-ver/provenance", params={"dataset_version": "1.0.0"})
    assert prov_v1.status_code == 200
    assert prov_v1.json()["package_id"] == v1.package_id
    assert prov_v1.json()["masterdb_lineage"]["source_reference"] == "src://v1"

    # Invalid version & missing dataset return 404
    assert client.get("/datasets/ds-ver/versions/9.9.9").status_code == 404
    assert client.get("/datasets/no-such-ds").status_code == 404
    assert client.get("/datasets/no-such-ds/provenance").status_code == 404


def test_search_filters_and_pagination_across_datasets_and_discovery(isolated_platform) -> None:
    client: TestClient = isolated_platform["client"]
    registry: PackageRegistryService = isolated_platform["registry"]

    for i in range(5):
        registry.register(
            dataset_id=f"ds-geo-{i}",
            dataset_version="1.0.0",
            schema_version="1.0",
            board="Geospatial",
            medium="geojson",
            language="en",
            owner="alice" if i % 2 == 0 else "carol",
            package_id=f"pkg-geo-{i:02d}",
        )
    registry.register(
        dataset_id="ds-fin-1",
        dataset_version="1.0.0",
        schema_version="1.0",
        board="Finance",
        medium="json",
        language="en",
        owner="alice",
        package_id="pkg-fin-01",
    )

    # Filter + paginate /datasets
    p1 = client.get("/datasets", params={"owner": "alice", "limit": 2, "offset": 0})
    p2 = client.get("/datasets", params={"owner": "alice", "limit": 2, "offset": 2})
    assert p1.status_code == 200 and p2.status_code == 200
    assert p1.json()["total"] == 4
    assert p1.json()["count"] == 2
    assert p2.json()["count"] == 2
    ids_p1 = [d["dataset_id"] for d in p1.json()["datasets"]]
    ids_p2 = [d["dataset_id"] for d in p2.json()["datasets"]]
    assert ids_p1 == ["ds-fin-1", "ds-geo-0"]
    assert ids_p2 == ["ds-geo-2", "ds-geo-4"]

    # Search /discovery/packages with owner + pagination
    disc = client.get("/discovery/packages", params={"search": "geo", "owner": "carol", "limit": 1, "offset": 1})
    assert disc.status_code == 200
    assert disc.json()["total"] == 2
    assert disc.json()["count"] == 1
    assert disc.json()["packages"][0]["package_id"] == "pkg-geo-03"

    # Invalid pagination parameters rejected with 422
    assert client.get("/datasets", params={"limit": 0}).status_code == 422
    assert client.get("/datasets", params={"offset": -1}).status_code == 422
    assert client.get("/discovery/packages", params={"limit": 999}).status_code == 422
    assert client.get("/bcaes/search", params={"limit": 0}).status_code == 422


def test_validation_reproducibility_and_certification_rejection_gate(
    isolated_platform, monkeypatch: pytest.MonkeyPatch
) -> None:
    validation: ValidationService = isolated_platform["validation"]
    certification: CertificationService = isolated_platform["certification"]
    registry: PackageRegistryService = isolated_platform["registry"]
    tmp_path: Path = isolated_platform["tmp_path"]
    monkeypatch.setenv("MASTERDB_DATASET_ROOT", str(tmp_path))

    # Create valid dataset matching config/schema.json
    schema = json.loads((Path(__file__).resolve().parent.parent / "config" / "schema.json").read_text(encoding="utf-8"))
    row = {}
    for col, dtype in schema["columns"].items():
        if dtype in ("int64", "int32"):
            row[col] = 25 if col == "age" else 1
        elif dtype in ("float64", "float32"):
            row[col] = 1.5
        else:
            row[col] = f"val_{col}"
    valid_csv = tmp_path / "valid.csv"
    pd.DataFrame([row]).to_csv(valid_csv, index=False)

    valid_meta = tmp_path / "valid_meta.json"
    valid_meta.write_text(
        json.dumps(
            {
                "dataset_name": "stage3_valid",
                "owner": "platform",
                "source": "internal_fixture",
                "license": "internal",
                "version": "1.0.0",
                "lineage": ["raw->clean"],
                "transformation_log": ["validated"],
            }
        ),
        encoding="utf-8",
    )

    # Reproducibility: two runs produce identical score/classification/flags
    r1 = validation.validate(str(valid_csv), str(valid_meta), dataset_id="ds-val-ok")
    r2 = validation.validate(str(valid_csv), str(valid_meta), dataset_id="ds-val-ok")
    assert r1["integrity_score"] == r2["integrity_score"]
    assert r1["classification"] == r2["classification"]
    assert r1["risk_flags"] == r2["risk_flags"]

    # Invalid dataset (empty metadata + missing required columns) MUST be REJECTED
    bad_csv = tmp_path / "bad.csv"
    pd.DataFrame([{"unexpected_col": "oops"}]).to_csv(bad_csv, index=False)
    bad_report = validation.validate(str(bad_csv), None, dataset_id="ds-val-bad")
    assert bad_report["integrity_score"] < 90
    assert bad_report["risk_flags"]

    cert_bad = certification.certify(dataset_id="ds-val-bad")
    assert cert_bad["state"] == CertificationState.REJECTED.value
    assert cert_bad["ingestion_decision"]["eligible_for_masterdb"] is False

    # Rejected dataset CANNOT be promoted to CERTIFIED
    pkg = registry.register(
        dataset_id="ds-val-bad",
        dataset_version="1.0.0",
        schema_version="1.0",
        board="AI",
        medium="csv",
        language="en",
        owner="tester",
    )
    for st in (PackageStatus.INGESTED, PackageStatus.VALIDATED, PackageStatus.VERIFIED):
        registry.promote(pkg.package_id, st, actor="pipeline", reason="setup")
    with pytest.raises(InvalidTransitionError, match="failed certification"):
        registry.promote(pkg.package_id, PackageStatus.CERTIFIED, actor="pipeline", reason="attempt")


def test_bcaes_metadata_update_and_sql_persistence_reload(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'stage3_bcaes.db'}"
    svc1 = BCAESRegistryService(artifact_store=SqlArtifactStore(db_url, store_name="bcaes_registry"))
    obj = svc1.register(
        RegistryType.CAPABILITY,
        RegisterObjectRequest(
            name="Dataset Catalog",
            purpose="Catalog",
            owner="kavy",
            authority_boundaries=["kavy"],
        ),
        actor="kavy",
        actor_roles=["bhiv-admin"],
    )
    svc1.update(
        RegistryType.CAPABILITY,
        obj.id,
        UpdateObjectRequest(version="1.1.0", purpose="Updated metadata"),
        actor="kavy",
        actor_roles=["bhiv-admin"],
    )

    svc2 = BCAESRegistryService(artifact_store=SqlArtifactStore(db_url, store_name="bcaes_registry"))
    reloaded = svc2.get(RegistryType.CAPABILITY, obj.id)
    assert reloaded.version == "1.1.0"
    assert reloaded.purpose == "Updated metadata"
