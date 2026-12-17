"""
Governance Convergence Test Configuration & Shared Fixtures
===========================================================
Task ID: T-GOV-F01 / T-GOV-002
Candidate: Ansh Gupta (Product Governance: BHIV)
"""

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

import main
from api.governance import reset_governance_state


@pytest.fixture(autouse=True)
def clean_governance_environment():
    """Resets governance convergence state before and after each governance test."""
    reset_governance_state()
    yield
    reset_governance_state()


@pytest.fixture
def client() -> TestClient:
    """Unified FastAPI TestClient mounted with governance convergence routers."""
    return TestClient(main.app)


def gov_auth_headers(role: str, actor: str = "gov-test-actor") -> Dict[str, str]:
    """Mint a real signed JWT for governance integration tests."""
    token, _ = main.auth_service.issue_token(actor=actor, roles=[role])
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def valid_dataset_payload() -> Dict[str, Any]:
    """Sample valid dataset payload compliant with MasterDB schema."""
    return {
        "dataset_id": "masterdb.spatial.survey_of_india.administrative_boundaries",
        "dataset_name": "Survey of India Administrative Boundaries",
        "source_system": "BharatMala-GIS",
        "category": "geospatial",
        "schema_contract": {
            "columns": [
                {"name": "state_code", "type": "string", "nullable": False},
                {"name": "district_code", "type": "string", "nullable": False},
                {"name": "geometry", "type": "geojson_polygon", "nullable": False},
                {"name": "area_sqkm", "type": "float", "nullable": True},
            ],
            "primary_key": ["state_code", "district_code"],
            "crs": "EPSG:4326",
        },
        "records_sample": [
            {
                "state_code": "MH",
                "district_code": "PUN",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[73.8, 18.5], [73.9, 18.5], [73.9, 18.6], [73.8, 18.5]]],
                },
                "area_sqkm": 15642.0,
            }
        ],
        "sensitivity_level": "RESTRICTED",
        "owner": "BharatMala Spatial Governance Team",
        "documentation_uri": "https://gov.bhiv.in/docs/spatial/soi-boundaries",
        "metadata": {
            "version": "1.4.0",
            "curator": "Ansh Gupta",
            "section16_compliant": True,
        },
    }


@pytest.fixture
def synthetic_dataset_payload() -> Dict[str, Any]:
    """Sample synthetic test fixture that must be quarantined."""
    return {
        "dataset_id": "mock_synthetic_dataset_fixture_01",
        "dataset_name": "Test Dummy Data",
        "source_system": "mock_generator",
        "category": "test_fixture",
        "schema_contract": {
            "columns": [{"name": "dummy_id", "type": "int"}],
        },
        "sensitivity_level": "PUBLIC",
        "owner": "Unit Tester",
    }
