"""
Capability Registry Service — Ecosystem-Wide Capability Discovery & Access.

Owns MASTERDB Capability registration, discovery, machine-readable contract resolution,
and authorization/access evaluation for TANTRA runtime integration.
"""
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from typing import Any, Dict, List, Optional, Tuple

from pydantic.fields import FieldInfo

from models import (
    AccessContract,
    Capability,
    CapabilityAccessRequest,
    CapabilityContract,
    CapabilityRetrieveRequest,
    CapabilityRetrieveResponse,
    CapabilityStatus,
    PackageStatus,
    RetrievalStatus,
)
from services.artifact_store import ArtifactStore
from services.crypto_audit_emitter import CryptoAuditEmitter
from services.dataset_retrieval_service import DatasetRetrievalService
from services.package_registry_service import PackageNotFoundError, PackageRegistryService
from services.vana_client import (
    VanaClient,
    VanaGovernanceDeniedError,
    VanaUnavailableError,
)

logger = logging.getLogger("masterdb")

# Schema extension fields are declared natively in models.py


class CapabilityNotFoundError(KeyError):
    """Raised when a requested capability_id does not exist."""
    pass


class CapabilityAlreadyExistsError(ValueError):
    """Raised when attempting to register a capability that already exists."""
    pass


class CapabilityAccessDeniedError(PermissionError):
    """Raised when authorization for capability access fails."""
    pass


class CapabilityVersionConflictError(ValueError):
    """Raised when a capability ID/version pair is already registered."""


class DuplicateAccessRequestError(ValueError):
    """Raised when an access request_id has already been used."""


class GrantPersistenceError(RuntimeError):
    """Raised when durable grant persistence fails or is non-atomic."""


class CapabilityDataUnavailableError(RuntimeError):
    """Raised when real data for a capability is unavailable and synthetic fallback is disallowed."""


def _is_production_env() -> bool:
    """Return True when the active deployment environment is production."""
    env = (
        os.environ.get("ENVIRONMENT")
        or os.environ.get("APP_ENV")
        or os.environ.get("MASTERDB_ENV")
        or ""
    ).strip().lower()
    return env in ("production", "prod")


def _hash_grant_token(token: str) -> str:
    """Return a deterministic SHA-256 digest for grant token storage and lookup."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _grant_token_storage_key(token_hash: str) -> str:
    """Derive a safe storage key strictly from a token hash (never the raw token)."""
    return f"tok_{token_hash}"


def _sanitize_grant_error(message: str, secrets: Tuple[Optional[str], ...] = ()) -> str:
    """Strip raw grant tokens and grant-* substrings from log, audit, and error strings."""
    cleaned = str(message)
    for sec in secrets:
        if sec and isinstance(sec, str) and sec in cleaned:
            cleaned = cleaned.replace(sec, "[REDACTED_GRANT_TOKEN]")
    return re.sub(r"grant-[A-Za-z0-9_-]+", "[REDACTED_GRANT_TOKEN]", cleaned)


def _redact_grant_key(key: Optional[str]) -> str:
    """Never emit raw grant tokens into logs or error messages."""
    if not key or not isinstance(key, str):
        return "<none>"
    cleaned = key.strip()
    if cleaned.startswith("grant-"):
        return "[REDACTED_GRANT_TOKEN]"
    if cleaned.startswith("tok_"):
        return "[REDACTED_GRANT_HASH]"
    if cleaned.startswith("req-"):
        return cleaned
    return "[REDACTED_GRANT_TOKEN]"


class CapabilityRegistryService:
    def __init__(
        self,
        store_dir: str = "capability_store",
        package_registry: Optional[PackageRegistryService] = None,
        retrieval_service: Optional[DatasetRetrievalService] = None,
        audit_emitter: Optional[CryptoAuditEmitter] = None,
        vana_client: Optional[VanaClient] = None,
        grant_store: Optional[Any] = None,
        sql_store: Optional[Any] = None,
        actor_application_entitlements: Optional[Dict[str, List[str]]] = None,
        earthquake_observation_service: Optional[Any] = None,
    ) -> None:
        self.store = ArtifactStore(reports_dir=store_dir)
        self.version_store = ArtifactStore(reports_dir=os.path.join(store_dir, "versions"))
        self.package_registry = package_registry or PackageRegistryService()
        self.retrieval_service = retrieval_service or DatasetRetrievalService(registry=self.package_registry)
        self.audit_emitter = audit_emitter or CryptoAuditEmitter()
        self.vana_client = vana_client or VanaClient()
        self.grant_store = grant_store or ArtifactStore(reports_dir=os.path.join(store_dir, "access_grants"))
        self.sql_store = sql_store
        self._access_lock = threading.Lock()
        self.actor_application_entitlements: Dict[str, List[str]] = (
            {
                k.strip().lower(): [x.strip().lower() for x in v if isinstance(x, str)]
                for k, v in actor_application_entitlements.items()
                if isinstance(k, str)
            }
            if actor_application_entitlements
            else {}
        )
        self.earthquake_observation_service = earthquake_observation_service
        self._access_contracts: Dict[str, AccessContract] = {}
        self._access_contract_actors: Dict[str, str] = {}
        self._seed_default_capabilities_if_empty()

    def _is_actor_entitled_to_application(
        self,
        actor: str,
        roles: List[str],
        application_id: str,
    ) -> bool:
        """
        D4 Entitlement Gate: Validates server-side whether authenticated actor is authorized
        to represent or act on behalf of the requested application_id.
        Fails closed (deny-by-default). Never trusts caller-supplied application_id alone.
        Automatic self-representation is removed to prevent shared-password impersonation.
        Requires explicit server-side entitlement via injected mapping or environment configuration.
        No hardcoded service accounts; no admin wildcards.
        """
        if not actor or not actor.strip():
            return False
        if not application_id or not application_id.strip():
            return False

        actor_clean = actor.strip()
        actor_lower = actor_clean.lower()
        app_clean = application_id.strip()
        app_lower = app_clean.lower()

        # 1. Injected service-level entitlement mapping
        allowed_injected = self.actor_application_entitlements.get(actor_lower, [])
        if app_lower in allowed_injected:
            return True

        # 2. Environment-configured delegation (AUTH_ENTITLED_APPS_<ACTOR_CLEAN>)
        env_actor_key = re.sub(r"[^A-Za-z0-9_]", "_", actor_clean).upper()
        env_var_name = f"AUTH_ENTITLED_APPS_{env_actor_key}"
        env_val = os.getenv(env_var_name)
        if env_val:
            allowed_env = [x.strip().lower() for x in env_val.split(",") if x.strip()]
            if app_lower in allowed_env:
                return True

        return False

    def _seed_default_capabilities_if_empty(self) -> None:
        # NOTE: Seed records below are DEMO / TEST FIXTURES for contract demonstration.
        # They demonstrate capability structure and discovery, not live production feeds.
        defaults = [
            Capability(
                capability_id="cap-mangrove-monitoring",
                capability_name="[DEMO] Mangrove Ecosystem Monitoring Service",
                description="Governed satellite and ground-truth mangrove vegetation and carbon index dataset (Demo Fixture)",
                dataset_id="ds-mangrove-001",
                source_id="src-isro-eos-001",
                purpose="environmental_monitoring",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="geospatial",
                schema_version="v1.2",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "area_of_interest", "type": "GeoJSON Polygon", "required": True},
                    {"name": "spectral_band", "type": "String", "required": False},
                ],
                outputs=[
                    {"name": "canopy_density_map", "type": "GeoJSON FeatureCollection"},
                    {"name": "biomass_index", "type": "Float"},
                ],
                dependencies=["ISRO EO Satellite Constellation (Demo)", "MDU-Semantic-Contract-Engine"],
                source_references=["src-isro-eos-001"],
                dataset_references=["ds-mangrove-001"],
                known_limitations=["Cloud cover monsoon distortion"],
                potential_consumers=["Bharat Mala (Demo)", "VANA/FIN (Demo)", "Marine Intelligence (Demo)"],
                licensing={"software_licence": "UNKNOWN", "dataset_licence": "PENDING VERIFICATION", "source_licence": "UNVERIFIED"},
                supported_access_methods=["QUERY", "EXPORT", "STREAM", "REFERENCE", "RETRIEVE"],
                required_purpose="environmental_monitoring",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "dashboard-viewer", "operator", "admin"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "ISRO/EO-Sat-Mangrove-Constellation (Demo Fixture)",
                    "certification": "MASTERDB-CERT-GEO-001-DEMO",
                    "lineage_ref": "lin-mangrove-2026-demo",
                },
            ),
            Capability(
                capability_id="cap-maritime-cargo",
                capability_name="[DEMO] Marine Vessel Tracking & Port Analytics",
                description="Real-time vessel positions, port congestion, and shipping manifest data service (Demo Fixture)",
                dataset_id="ds-maritime-001",
                source_id="src-maritime-gateway-002",
                purpose="maritime_logistics",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="maritime",
                schema_version="v2.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "vessel_id", "type": "IMO Standard ID", "required": False},
                    {"name": "port_code", "type": "UN/LOCODE", "required": False},
                ],
                outputs=[
                    {"name": "vessel_telemetry", "type": "JSON Object"},
                    {"name": "port_congestion_index", "type": "Float"},
                ],
                dependencies=["National Maritime Data Gateway (Demo)"],
                source_references=["src-maritime-gateway-002"],
                dataset_references=["ds-maritime-001"],
                known_limitations=["AIS transponder blind spots"],
                potential_consumers=["Marine (Demo)", "TANTRA", "Bharat Mala (Demo)"],
                licensing={"software_licence": "UNKNOWN", "dataset_licence": "PENDING VERIFICATION", "source_licence": "UNVERIFIED"},
                supported_access_methods=["QUERY", "EXPORT", "STREAM", "REFERENCE", "RETRIEVE"],
                required_purpose="maritime_logistics",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin"],
                    "allowed_consumers": ["Marine", "TANTRA", "*"],
                },
                provenance={
                    "source": "National Maritime Data Gateway (Demo Fixture)",
                    "certification": "MASTERDB-CERT-MAR-002-DEMO",
                    "lineage_ref": "lin-maritime-2026-demo",
                },
            ),
            Capability(
                capability_id="cap-fin-market-analytics",
                capability_name="[DEMO] Financial Market Analytics & Credit Risk Data",
                description="Governed financial transactions, credit indices, and market intelligence data (Demo Fixture)",
                dataset_id="ds-fin-001",
                source_id="src-fin-reserve-003",
                purpose="financial_analysis",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="finance",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[{"name": "symbol", "type": "Ticker String", "required": False}],
                outputs=[{"name": "market_index", "type": "JSON Object"}],
                dependencies=["Reserve Financial Network Gateway (Demo)"],
                source_references=["src-fin-reserve-003"],
                dataset_references=["ds-fin-001"],
                known_limitations=["Delayed after trading hours"],
                potential_consumers=["FIN (Demo)", "VANA/FIN (Demo)", "TANTRA"],
                licensing={"software_licence": "UNKNOWN", "dataset_licence": "PENDING VERIFICATION", "source_licence": "UNVERIFIED"},
                supported_access_methods=["QUERY", "EXPORT", "STREAM", "REFERENCE", "RETRIEVE"],
                required_purpose="financial_analysis",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin"],
                    "allowed_consumers": ["FIN", "TANTRA", "*"],
                },
                provenance={
                    "source": "Reserve Financial Network Gateway (Demo Fixture)",
                    "certification": "MASTERDB-CERT-FIN-003-DEMO",
                    "lineage_ref": "lin-fin-2026-demo",
                },
            ),
            Capability(
                capability_id="cap-bharat-mala-highways",
                capability_name="[DEMO] Bharat Mala Highway Infrastructure & Corridor Data",
                description="National highway construction status, toll collection, and freight corridor telemetry (Demo Fixture)",
                dataset_id="ds-bharatmala-001",
                source_id="src-nhai-corridor-003",
                purpose="infrastructure_planning",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="infrastructure",
                schema_version="v1.1",
                status=CapabilityStatus.ACTIVE,
                inputs=[{"name": "corridor_id", "type": "String", "required": False}],
                outputs=[{"name": "corridor_telemetry", "type": "JSON Object"}],
                dependencies=["NHAI Highway Infrastructure & Toll Engine (Demo)"],
                source_references=["src-nhai-corridor-003"],
                dataset_references=["ds-bharatmala-001"],
                known_limitations=["Remote toll booth connectivity delay"],
                potential_consumers=["Bharat Mala (Demo)", "VANA/FIN (Demo)", "TANTRA"],
                licensing={"software_licence": "UNKNOWN", "dataset_licence": "PENDING VERIFICATION", "source_licence": "UNVERIFIED"},
                supported_access_methods=["QUERY", "EXPORT", "STREAM", "REFERENCE", "RETRIEVE"],
                required_purpose="infrastructure_planning",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin"],
                    "allowed_consumers": ["Bharat Mala", "TANTRA", "*"],
                },
                provenance={
                    "source": "Ministry of Road Transport & Highways Data Engine (Demo Fixture)",
                    "certification": "MASTERDB-CERT-INF-004-DEMO",
                    "lineage_ref": "lin-infra-2026-demo",
                },
            ),
            Capability(
                capability_id="cap-marine-intel-ports",
                capability_name="Marine Intelligence - Indian Ports & Harbours Data Service",
                description="Governed Indian major & non-major port infrastructure, coordinates, state jurisdiction, and operational notes dataset from Marine Intelligence data layer.",
                dataset_id="ds-marine-intel-ports",
                source_id="src-marine-intel-ports",
                purpose="maritime_infrastructure_analytics",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="maritime",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "port_name", "type": "String", "required": False},
                    {"name": "state", "type": "String", "required": False},
                    {"name": "port_type", "type": "String", "required": False},
                ],
                outputs=[
                    {"name": "ports_list", "type": "JSON Array"},
                    {"name": "port_details", "type": "JSON Object"},
                ],
                dependencies=["Ministry of Ports, Shipping and Waterways", "Sagarmala Development Company", "Marine Intelligence Data Engine"],
                source_references=["src-marine-intel-ports"],
                dataset_references=["ds-marine-intel-ports"],
                known_limitations=["Port administrative updates subject to ministry publication cycles"],
                potential_consumers=["Marine Intelligence", "Bharat Mala", "VANA/FIN", "TANTRA"],
                licensing={"software_licence": "MIT", "dataset_licence": "PUBLIC_GOVERNMENT_DATA", "source_licence": "PUBLIC_GOVERNMENT_DATA"},
                supported_access_methods=["QUERY", "EXPORT", "RETRIEVE"],
                required_purpose="maritime_infrastructure_analytics",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "Ministry of Ports, Shipping and Waterways via Marine Intelligence Data Layer",
                    "repository": "https://github.com/shravani2207-tech/marine-intelligence-task",
                    "commit": "03af9e32eeba275592a8e19041d7b51d6139dad7",
                    "certification": "MASTERDB-VERIFIED-MARINE-001",
                },
            ),
            Capability(
                capability_id="cap-gev-satellite-pass-prediction",
                capability_name="God's Eye View - Satellite Orbit Propagation & Pass Prediction",
                description="Governed orbital state vector propagation and pass prediction using CelesTrak NORAD TLE catalogs and SGP4 orbit calculation.",
                dataset_id="ds-gev-satellite-tles",
                source_id="src-gev-celestrak",
                purpose="space_situational_awareness",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="geospatial",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "catnr", "type": "Integer", "required": False},
                    {"name": "group", "type": "String", "required": False},
                    {"name": "observer_lat", "type": "Float", "required": False},
                    {"name": "observer_lon", "type": "Float", "required": False},
                ],
                outputs=[
                    {"name": "tle_lines", "type": "JSON Array"},
                    {"name": "predicted_passes", "type": "JSON Array"},
                ],
                dependencies=["CelesTrak TLE catalog", "GEV /api/space proxy", "GEV /api/overpass proxy", "SGP4 calculator"],
                source_references=["src-gev-celestrak"],
                dataset_references=["ds-gev-satellite-tles"],
                known_limitations=["SGP4 accuracy degradation over time without fresh TLEs"],
                potential_consumers=["Bharat Mala", "VANA/FIN", "TANTRA"],
                licensing={"software_licence": "MIT", "dataset_licence": "US_GOVERNMENT_PUBLIC_DOMAIN", "source_licence": "US_GOVERNMENT_PUBLIC_DOMAIN"},
                supported_access_methods=["QUERY", "EXPORT", "RETRIEVE"],
                required_purpose="space_situational_awareness",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "CelesTrak via God's Eye View Proxy",
                    "repository": "https://github.com/bilawalsidhu/gods-eye-view",
                    "commit": "e7707d9a0f34d9fbffc300023c319f95caa5be30",
                    "certification": "MASTERDB-VERIFIED-GEV-002",
                },
            ),
            Capability(
                capability_id="cap-gev-wildfire-perimeter-monitoring",
                capability_name="God's Eye View - Wildfire Incident & Perimeter Monitoring",
                description="Governed active wildfire perimeters, containment status, thermal hot-spots, and InciWeb incident narrative integration.",
                dataset_id="ds-gev-wildfire-perimeters",
                source_id="src-gev-nifc-firms",
                purpose="disaster_response_and_safety",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="geospatial",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "bbox", "type": "BoundingBox Array", "required": False},
                    {"name": "incident_name", "type": "String", "required": False},
                ],
                outputs=[
                    {"name": "fire_perimeters", "type": "GeoJSON FeatureCollection"},
                    {"name": "inciweb_narrative", "type": "JSON Object"},
                ],
                dependencies=["NIFC WFIGS ArcGIS FeatureServer", "GEV /api/fire-perimeters proxy", "NASA FIRMS WMTS"],
                source_references=["src-gev-nifc-firms"],
                dataset_references=["ds-gev-wildfire-perimeters"],
                known_limitations=["Agency perimeter publication lag", "Cloud and smoke coverage on optical sensors"],
                potential_consumers=["Bharat Mala", "VANA/FIN", "TANTRA"],
                licensing={"software_licence": "MIT", "dataset_licence": "US_GOVERNMENT_PUBLIC_DOMAIN", "source_licence": "US_GOVERNMENT_PUBLIC_DOMAIN"},
                supported_access_methods=["QUERY", "STREAM", "RETRIEVE"],
                required_purpose="disaster_response_and_safety",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "NIFC WFIGS & NASA FIRMS via God's Eye View Proxy",
                    "repository": "https://github.com/bilawalsidhu/gods-eye-view",
                    "commit": "e7707d9a0f34d9fbffc300023c319f95caa5be30",
                    "certification": "MASTERDB-VERIFIED-GEV-003",
                },
            ),
            Capability(
                capability_id="cap-gev-weather-forecast-tracking",
                capability_name="God's Eye View - Severe Weather & Cyclone Track Forecast",
                description="Governed 10m global wind vectors, rain radar, satellite clouds, lightning density, and NHC cyclone forecast cones.",
                dataset_id="ds-gev-weather-telemetry",
                source_id="src-gev-noaa-weather",
                purpose="meteorological_monitoring",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="geospatial",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "layer_type", "type": "String (wind/cyclones/radar/satellite/lightning)", "required": True},
                    {"name": "storm_id", "type": "String", "required": False},
                ],
                outputs=[
                    {"name": "weather_grid_or_track", "type": "JSON Object"},
                ],
                dependencies=["NOAA GFS AWS S3", "NOAA nowCOAST GeoServer WMS", "NHC Tropical Weather MapServer", "GEV /api/weather /api/cyclones /api/wind proxies"],
                source_references=["src-gev-noaa-weather"],
                dataset_references=["ds-gev-weather-telemetry"],
                known_limitations=["GFS 0.25deg grid resolution limit", "nowCOAST radar coverage limited to CONUS/Americas"],
                potential_consumers=["Bharat Mala", "VANA/FIN", "Marine Intelligence", "TANTRA"],
                licensing={"software_licence": "MIT", "dataset_licence": "US_PUBLIC_DOMAIN", "source_licence": "US_PUBLIC_DOMAIN"},
                supported_access_methods=["QUERY", "STREAM", "RETRIEVE"],
                required_purpose="meteorological_monitoring",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "NOAA NWS & nowCOAST via God's Eye View Proxy",
                    "repository": "https://github.com/bilawalsidhu/gods-eye-view",
                    "commit": "e7707d9a0f34d9fbffc300023c319f95caa5be30",
                    "certification": "MASTERDB-VERIFIED-GEV-004",
                },
            ),
            Capability(
                capability_id="cap-gev-earthquake-monitoring",
                capability_name="God's Eye View - Real-time Global Seismic Event Detection",
                description="Governed real-time global earthquake events, magnitudes, focal depths, and shake-map intensity indicators from USGS.",
                dataset_id="ds-gev-seismic-events",
                source_id="src-gev-usgs-seismic",
                purpose="seismic_hazard_monitoring",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="geospatial",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "min_magnitude", "type": "Float", "required": False},
                    {"name": "time_window", "type": "String", "required": False},
                ],
                outputs=[
                    {"name": "seismic_events", "type": "GeoJSON FeatureCollection"},
                ],
                dependencies=["USGS Earthquake API GeoJSON feed"],
                source_references=["src-gev-usgs-seismic"],
                dataset_references=["ds-gev-seismic-events"],
                known_limitations=["Automated initial magnitude estimates revised after manual analyst review"],
                potential_consumers=["Bharat Mala", "VANA/FIN", "TANTRA"],
                licensing={"software_licence": "MIT", "dataset_licence": "US_GOVERNMENT_PUBLIC_DOMAIN", "source_licence": "US_GOVERNMENT_PUBLIC_DOMAIN"},
                supported_access_methods=["QUERY", "STREAM", "RETRIEVE"],
                required_purpose="seismic_hazard_monitoring",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "USGS Earthquake Hazards Program via God's Eye View Proxy",
                    "repository": "https://github.com/bilawalsidhu/gods-eye-view",
                    "commit": "e7707d9a0f34d9fbffc300023c319f95caa5be30",
                    "certification": "MASTERDB-VERIFIED-GEV-005",
                },
            ),
            Capability(
                capability_id="cap-vana-forest-cover",
                capability_name="VANA - FSI ISFR 2023 Official Forest Cover Records",
                description="Governed official Forest Survey of India (ISFR 2023) district forest canopy and mangrove coverage records with immutable source provenance.",
                dataset_id="DS-FSI-ISFR-2023-FOREST-COVER",
                source_id="src-fsi-isfr-2023",
                purpose="district_canopy_analysis",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="geospatial",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "district", "type": "String", "required": False},
                    {"name": "state", "type": "String", "required": False},
                ],
                outputs=[
                    {"name": "forest_cover_records", "type": "Array of FSI Canopy Records"},
                    {"name": "source_provenance", "type": "JSON Object"},
                ],
                dependencies=["FSI ISFR 2023 Official Catalog", "VANA 6-Tuple Governance Evaluation Gate"],
                source_references=["src-fsi-isfr-2023"],
                dataset_references=["DS-FSI-ISFR-2023-FOREST-COVER"],
                known_limitations=["Biennial reporting cycle (2023 edition)"],
                potential_consumers=["MASTERDB", "TANTRA", "Bharat Mala", "VANA/FIN"],
                licensing={"software_licence": "GOVERNMENT_OPEN_DATA", "dataset_licence": "FSI_OFFICIAL_ISFR", "source_licence": "GOVERNMENT_OPEN_DATA"},
                supported_access_methods=["QUERY", "EXPORT", "STREAM", "RETRIEVE"],
                required_purpose="district_canopy_analysis",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin", "APPROVED_CONSUMER"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "Forest Survey of India (ISFR 2023) via VANA Governance Layer",
                    "certification": "VANA-ISFR-2023-CANONICAL",
                    "governance_gate": "6_TUPLE_EVALUATION_GATE",
                },
            ),
            Capability(
                capability_id="cap-vana-thane-creek-carbon",
                capability_name="VANA - Thane Creek Mangrove Blue Carbon Engine",
                description="Governed Thane Creek Flamingo Sanctuary mangrove blue carbon quantification with strict measured vs satellite segregation.",
                dataset_id="DS-VANA-THANE-CREEK-BLUE-CARBON",
                source_id="src-vana-thane-creek",
                purpose="carbon_quantification",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="geospatial",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "zone", "type": "String", "required": False},
                    {"name": "segregation_mode", "type": "String (measured/satellite/combined)", "required": False},
                ],
                outputs=[
                    {"name": "blue_carbon_stock_tC", "type": "Float"},
                    {"name": "measurement_segregation", "type": "JSON Object"},
                ],
                dependencies=["VANA Carbon Quantification Engine", "Thane Creek Blue Carbon Ground Truth"],
                source_references=["src-vana-thane-creek"],
                dataset_references=["DS-VANA-THANE-CREEK-BLUE-CARBON"],
                known_limitations=["Field measurement sample interval 30-day refresh"],
                potential_consumers=["MASTERDB", "TANTRA", "Bharat Mala", "VANA/FIN"],
                licensing={"software_licence": "PROPRIETARY_BHIV", "dataset_licence": "BHIV_RESEARCH_USE", "source_licence": "BHIV_RESEARCH_USE"},
                supported_access_methods=["QUERY", "EXPORT", "STREAM", "RETRIEVE"],
                required_purpose="carbon_quantification",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin", "APPROVED_CONSUMER"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "VANA Blue Carbon Engine (Thane Creek)",
                    "certification": "VANA-BLUE-CARBON-VERIFIED",
                    "governance_gate": "6_TUPLE_EVALUATION_GATE",
                },
            ),
            Capability(
                capability_id="cap-vana-spatial-layers",
                capability_name="VANA - Spatial GIS GeoJSON Layers",
                description="Governed RFC 7946 WGS84 GeoJSON spatial layers: sanctuary boundaries, mangrove density, and nurseries.",
                dataset_id="DS-VANA-SPATIAL-LAYERS",
                source_id="src-vana-gis",
                purpose="spatial_gis_analysis",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="geospatial",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "layer_id", "type": "String", "required": False},
                ],
                outputs=[
                    {"name": "geojson_layer", "type": "RFC 7946 GeoJSON FeatureCollection"},
                ],
                dependencies=["VANA Spatial GIS Layer Catalog", "RFC 7946 Specification"],
                source_references=["src-vana-gis"],
                dataset_references=["DS-VANA-SPATIAL-LAYERS"],
                known_limitations=["WGS84 projection standard"],
                potential_consumers=["MASTERDB", "TANTRA", "Bharat Mala", "God's Eye View"],
                licensing={"software_licence": "PROPRIETARY_BHIV", "dataset_licence": "GOVERNMENT_OPEN_DATA", "source_licence": "GOVERNMENT_OPEN_DATA"},
                supported_access_methods=["QUERY", "EXPORT", "STREAM", "RETRIEVE"],
                required_purpose="spatial_gis_analysis",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin", "APPROVED_CONSUMER"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "VANA Spatial GIS Layer Catalog",
                    "certification": "VANA-RFC7946-GEOJSON",
                    "governance_gate": "6_TUPLE_EVALUATION_GATE",
                },
            ),
            Capability(
                capability_id="cap-cmo-marketing-intelligence",
                capability_name="CMO - Marketing Intelligence & Campaign Attribution Engine",
                description="Governed marketing campaign performance, ROI, CAC, ROAS, and multi-touch attribution telemetry for the CMO Agent in BIQOS/BHIV.",
                dataset_id="ds-cmo-marketing-001",
                source_id="src-biqos-marketing-hub",
                purpose="marketing_intelligence",
                capability_version="1.0.0",
                contract_version="1.0.0",
                domain="marketing",
                schema_version="v1.0",
                status=CapabilityStatus.ACTIVE,
                inputs=[
                    {"name": "channel", "type": "String (search/social/email/display/affiliate/video)", "required": False},
                    {"name": "status", "type": "String (ACTIVE/COMPLETED/PAUSED/SCHEDULED)", "required": False},
                    {"name": "min_roas", "type": "Float", "required": False},
                ],
                outputs=[
                    {"name": "records", "type": "JSON Array of Campaign Performance Objects"},
                    {"name": "summary", "type": "JSON Object"},
                ],
                dependencies=["BIQOS Marketing Telemetry Hub", "CMO Attribution Engine"],
                source_references=["src-biqos-marketing-hub"],
                dataset_references=["ds-cmo-marketing-001"],
                known_limitations=["Attribution refresh cycle 1-hour interval"],
                potential_consumers=["CMO Agent", "BIQOS", "TANTRA", "VAJRA"],
                licensing={"software_licence": "PROPRIETARY_BHIV", "dataset_licence": "BHIV_RESEARCH_USE", "source_licence": "BHIV_RESEARCH_USE"},
                supported_access_methods=["QUERY", "EXPORT", "STREAM", "RETRIEVE"],
                required_purpose="marketing_intelligence",
                authorization_requirements={
                    "required_roles": ["ecosystem-reader", "viewer", "operator", "admin", "APPROVED_CONSUMER", "cmo-agent"],
                    "allowed_consumers": ["*"],
                },
                provenance={
                    "source": "BIQOS Marketing Telemetry Hub",
                    "certification": "MASTERDB-CERT-CMO-2026-001",
                    "governance_gate": "6_TUPLE_EVALUATION_GATE",
                },
            ),
        ]

        existing_caps = {c.capability_id for c in self.list_capabilities()}
        for cap in defaults:
            if cap.capability_id not in existing_caps:
                self.register_capability(cap)

    def register_capability(
        self, capability: Capability, check_duplicate: bool = True
    ) -> Capability:
        restricted_keywords = ["opensky", "telegeography"]
        cap_str = (
            f"{capability.capability_id} {capability.capability_name} "
            f"{capability.description} {' '.join(capability.dependencies)} "
            f"{' '.join(capability.source_references)}"
        ).lower()
        is_verified_gev_proxy = (
            capability.capability_id in ("cap-gev-flight-tracking-staged", "cap-gev-flight-tracking")
            and isinstance(capability.provenance, dict)
            and any(k in str(capability.provenance).lower() for k in ("gods-eye-view", "gods_eye_view", "src-gev-opensky", "gev"))
        )
        if not is_verified_gev_proxy and any(keyword in cap_str for keyword in restricted_keywords):
            raise ValueError(
                f"Registration of commercially restricted/unverified capability "
                f"'{capability.capability_id}' is prohibited."
            )

        version_key = self._version_key(
            capability.capability_id, capability.capability_version
        )
        existing = self.store.load(capability.capability_id)
        if check_duplicate and existing and existing.get("capability_version") == capability.capability_version:
            raise CapabilityVersionConflictError(
                f"Capability '{capability.capability_id}' version "
                f"'{capability.capability_version}' is already registered."
            )
        if check_duplicate and self.version_store.load(version_key):
            raise CapabilityVersionConflictError(
                f"Capability '{capability.capability_id}' version "
                f"'{capability.capability_version}' is already registered."
            )

        try:
            self.package_registry.get_by_dataset_id(capability.dataset_id)
        except PackageNotFoundError:
            self.package_registry.register(
                dataset_id=capability.dataset_id,
                dataset_version=capability.capability_version,
                schema_version=capability.schema_version,
                board=capability.domain,
                medium="api",
                language="json",
                owner="masterdb-governance",
                actor="capability_registry",
                reason=f"Seeded for capability {capability.capability_id}",
            )

        serialized = capability.model_dump(mode="json")
        serialized["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.version_store.save(version_key, serialized)
        self.store.save(capability.capability_id, serialized)
        logger.info("capability_registered capability_id=%s domain=%s", capability.capability_id, capability.domain)
        return Capability.model_validate(serialized)

    def list_capabilities(
        self,
        domain: Optional[str] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[Capability]:
        records = self.store.list_all()
        capabilities: List[Capability] = []
        for rec in records:
            try:
                cap = Capability.model_validate(rec)
                capabilities.append(cap)
            except Exception as exc:
                logger.warning("Failed to parse capability record: %s", exc)

        if domain:
            capabilities = [c for c in capabilities if c.domain.lower() == domain.lower()]
        if status:
            capabilities = [c for c in capabilities if c.status.value.lower() == status.lower()]
        if search:
            s = search.lower()
            capabilities = [
                c
                for c in capabilities
                if s in c.capability_name.lower() or s in c.description.lower() or s in c.capability_id.lower()
            ]
        return sorted(capabilities, key=lambda x: x.capability_id)

    def get_capability(self, capability_id: str) -> Capability:
        data = self.store.load(capability_id)
        if not data:
            raise CapabilityNotFoundError(f"Capability '{capability_id}' not found.")
        return Capability.model_validate(data)

    def get_capability_version(self, capability_id: str, capability_version: str) -> Capability:
        """Resolve an exact registered capability version without silently substituting another version."""
        version_clean = (capability_version or "").strip()
        if not version_clean:
            raise CapabilityNotFoundError(f"Capability '{capability_id}' version must be non-empty.")
        version_key = self._version_key(capability_id, version_clean)
        record = self.version_store.load(version_key)
        if record:
            return Capability.model_validate(record)
        current_data = self.store.load(capability_id)
        if current_data and current_data.get("capability_version") == version_clean:
            return Capability.model_validate(current_data)
        raise CapabilityNotFoundError(
            f"Capability '{capability_id}' version '{version_clean}' not found."
        )

    def get_capability_versions(self, capability_id: str) -> List[Capability]:
        current = self.get_capability(capability_id)
        versions = [
            Capability.model_validate(record)
            for record in self.version_store.list_all()
            if record.get("capability_id") == capability_id
        ]
        if not any(item.capability_version == current.capability_version for item in versions):
            versions.append(current)
        return sorted(versions, key=lambda item: item.created_at)

    @staticmethod
    def _version_key(capability_id: str, version: str) -> str:
        digest = hashlib.sha256(f"{capability_id}\0{version}".encode("utf-8")).hexdigest()
        return f"cap-version-{digest}"

    def get_contract(self, capability_id: str) -> CapabilityContract:
        capability = self.get_capability(capability_id)
        schema_info = {}
        try:
            schema_info = self.retrieval_service.get_dataset_schema(capability.dataset_id)
        except Exception:
            schema_info = {
                "source": "capability-contract-declared",
                "dataset_id": capability.dataset_id,
                "schema_version": capability.schema_version,
            }

        provenance_info = {}
        try:
            provenance_info = self.retrieval_service.get_dataset_provenance(capability.dataset_id)
        except Exception:
            provenance_info = {
                "masterdb_lineage": None,
                "mdu_provenance": [],
                "mdu_source": "unavailable",
            }

        return CapabilityContract(
            capability_id=capability.capability_id,
            capability_name=capability.capability_name,
            purpose=capability.purpose,
            description=capability.description,
            dataset_id=capability.dataset_id,
            source_id=capability.source_id or "src-unknown",
            capability_version=capability.capability_version,
            contract_version=capability.contract_version,
            domain=capability.domain,
            schema_version=capability.schema_version,
            status=capability.status.value,
            inputs=capability.inputs,
            outputs=capability.outputs,
            dependencies=capability.dependencies,
            source_references=capability.source_references,
            dataset_references=capability.dataset_references,
            known_limitations=capability.known_limitations,
            potential_consumers=capability.potential_consumers,
            licensing_metadata=capability.licensing,
            required_purpose=capability.required_purpose,
            supported_access_methods=capability.supported_access_methods,
            authorization_requirements=capability.authorization_requirements,
            access_endpoint=f"/tantra/capabilities/{capability.capability_id}/retrieve",
            provenance_reference={
                "masterdb_lineage": provenance_info.get("masterdb_lineage"),
                "mdu_provenance": provenance_info.get("mdu_provenance"),
                "static_metadata": capability.provenance,
            },
            mdu_contract_ref=schema_info,
        )

    def request_access(
        self,
        actor: str,
        roles: List[str],
        request_data: CapabilityAccessRequest,
    ) -> AccessContract:
        if request_data.request_id is not None:
            cleaned_req_id = request_data.request_id.strip()
            if not re.match(r"^[A-Za-z0-9_-]{1,64}$", cleaned_req_id):
                raise CapabilityAccessDeniedError("Invalid request_id: must match ^[A-Za-z0-9_-]{1,64}$.")
            req_id = cleaned_req_id
        else:
            req_id = f"req-{uuid.uuid4().hex[:12]}"

        # 0. Validate actor identity
        if not actor or not actor.strip():
            reason = "Authenticated actor identity is required."
            self._emit_audit(
                request_id=req_id,
                actor=actor or "anonymous",
                application_id=request_data.application_id,
                capability_id=request_data.capability_id,
                action="ACCESS_REQUEST",
                result="DENIED",
                reason=reason,
            )
            raise CapabilityAccessDeniedError(reason)

        try:
            capability = self.get_capability(request_data.capability_id)
        except CapabilityNotFoundError as exc:
            self._emit_audit(
                request_id=req_id,
                actor=actor,
                application_id=request_data.application_id,
                capability_id=request_data.capability_id,
                action="ACCESS_REQUEST",
                result="DENIED",
                reason=str(exc),
            )
            raise

        # Check capability status
        if capability.status not in (CapabilityStatus.ACTIVE, CapabilityStatus.CERTIFIED):
            reason = f"Capability status '{capability.status.value}' is not active for access."
            self._emit_audit(
                request_id=req_id,
                actor=actor,
                application_id=request_data.application_id,
                capability_id=request_data.capability_id,
                action="ACCESS_REQUEST",
                result="DENIED",
                reason=reason,
            )
            raise CapabilityAccessDeniedError(reason)

        if request_data.capability_version and request_data.capability_version != capability.capability_version:
            reason = (
                f"Capability '{capability.capability_id}' version "
                f"'{request_data.capability_version}' is not the current registered version "
                f"'{capability.capability_version}'."
            )
            self._emit_audit(
                request_id=req_id,
                actor=actor,
                application_id=request_data.application_id,
                capability_id=capability.capability_id,
                action="ACCESS_REQUEST",
                result="DENIED",
                reason=reason,
            )
            raise CapabilityAccessDeniedError(reason)

        # D4 Entitlement Check: Verify actor identity against requested application_id
        if not self._is_actor_entitled_to_application(actor, roles, request_data.application_id):
            reason = (
                f"Actor '{actor}' is not entitled to represent application '{request_data.application_id}'."
            )
            self._emit_audit(
                request_id=req_id,
                actor=actor,
                application_id=request_data.application_id,
                capability_id=request_data.capability_id,
                action="ACCESS_REQUEST",
                result="DENIED",
                reason=reason,
            )
            raise CapabilityAccessDeniedError(reason)

        # Evaluate authorization requirements
        auth_reqs = capability.authorization_requirements or {}
        req_roles = auth_reqs.get("required_roles", [])
        allowed_apps = auth_reqs.get("allowed_consumers", ["*"])

        role_ok = not req_roles or any(r in roles for r in req_roles) or "bhiv-admin" in roles or "admin" in roles
        app_ok = "*" in allowed_apps or request_data.application_id in allowed_apps

        if not role_ok:
            reason = f"Identity '{actor}' with roles {roles} lacks required authority {req_roles}."
            self._emit_audit(
                request_id=req_id,
                actor=actor,
                application_id=request_data.application_id,
                capability_id=request_data.capability_id,
                action="ACCESS_REQUEST",
                result="DENIED",
                reason=reason,
            )
            raise CapabilityAccessDeniedError(reason)

        if not app_ok:
            reason = f"Application '{request_data.application_id}' is not authorized consumer for this capability."
            self._emit_audit(
                request_id=req_id,
                actor=actor,
                application_id=request_data.application_id,
                capability_id=request_data.capability_id,
                action="ACCESS_REQUEST",
                result="DENIED",
                reason=reason,
            )
            raise CapabilityAccessDeniedError(reason)

        allowed_purposes = {
            capability.required_purpose.lower(),
            "general_reuse",
            "production_integration",
            "testing",
        }
        if capability.required_purpose and request_data.purpose.strip().lower() not in allowed_purposes:
            reason = (
                f"Purpose '{request_data.purpose}' is not permitted for capability "
                f"'{capability.capability_id}'; required purpose is '{capability.required_purpose}'."
            )
            self._emit_audit(
                request_id=req_id,
                actor=actor,
                application_id=request_data.application_id,
                capability_id=capability.capability_id,
                action="ACCESS_REQUEST",
                result="DENIED",
                reason=reason,
            )
            raise CapabilityAccessDeniedError(reason)

        # Evaluate VANA 6-tuple governance evaluation gate if capability is VANA-governed
        is_vana_governed = (
            capability.capability_id.startswith("cap-vana-")
            or capability.dataset_id.startswith("DS-FSI-")
            or capability.dataset_id.startswith("DS-VANA-")
        )
        if is_vana_governed:
            if not self.vana_client or not self.vana_client.is_configured():
                reason = "VANA integration is required for governed capability but is not configured."
                self._emit_audit(
                    request_id=req_id,
                    actor=actor,
                    application_id=request_data.application_id,
                    capability_id=capability.capability_id,
                    action="ACCESS_REQUEST",
                    result="DENIED",
                    reason=reason,
                )
                raise VanaUnavailableError(reason)

            try:
                primary_role = roles[0] if roles else "APPROVED_CONSUMER"
                self.vana_client.evaluate_governance(
                    actor=actor,
                    role=primary_role,
                    dataset_id=capability.dataset_id,
                    action="READ",
                    purpose=request_data.purpose,
                )
            except VanaGovernanceDeniedError as exc:
                reason = f"VANA 6-tuple governance evaluation denied access: {exc}"
                self._emit_audit(
                    request_id=req_id,
                    actor=actor,
                    application_id=request_data.application_id,
                    capability_id=capability.capability_id,
                    action="ACCESS_REQUEST",
                    result="DENIED",
                    reason=reason,
                )
                raise CapabilityAccessDeniedError(reason) from exc
            except VanaUnavailableError as exc:
                reason = f"VANA governance evaluation service unavailable: {exc}"
                self._emit_audit(
                    request_id=req_id,
                    actor=actor,
                    application_id=request_data.application_id,
                    capability_id=capability.capability_id,
                    action="ACCESS_REQUEST",
                    result="DENIED",
                    reason=reason,
                )
                raise VanaUnavailableError(reason) from exc
            except Exception as exc:
                reason = f"VANA governance evaluation failed unexpectedly: {exc}"
                self._emit_audit(
                    request_id=req_id,
                    actor=actor,
                    application_id=request_data.application_id,
                    capability_id=capability.capability_id,
                    action="ACCESS_REQUEST",
                    result="DENIED",
                    reason=reason,
                )
                raise VanaUnavailableError(reason) from exc

        expires_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        access_contract = AccessContract(
            request_id=req_id,
            application_id=request_data.application_id,
            capability_id=capability.capability_id,
            capability_version=capability.capability_version,
            contract_version=capability.contract_version,
            purpose=request_data.purpose,
            authorized=True,
            access_scope=capability.supported_access_methods,
            reason="Access authorized based on authenticated application identity, role, and matching purpose.",
            expires_at=expires_at,
        )

        raw_token = access_contract.access_token
        token_hash = _hash_grant_token(raw_token)
        token_storage_key = _grant_token_storage_key(token_hash)

        persisted_contract = access_contract.model_dump(mode="json")
        persisted_contract["access_token"] = "[REDACTED]"
        cached_contract = access_contract.model_copy(update={"access_token": "[REDACTED]"})

        grant_record = {
            "contract": persisted_contract,
            "token_hash": token_hash,
            "actor": actor,
            "revoked": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        with self._access_lock:
            if access_contract.request_id in self._access_contracts:
                reason = f"Access request_id '{req_id}' already exists."
                self._emit_audit(
                    request_id=req_id,
                    actor=actor,
                    application_id=request_data.application_id,
                    capability_id=capability.capability_id,
                    action="ACCESS_REQUEST",
                    result="DENIED",
                    reason=reason,
                )
                raise DuplicateAccessRequestError(reason)

            # Persist atomically to durable grant store BEFORE updating in-memory state
            if self.grant_store is not None:
                create_fn = getattr(self.grant_store, "create_if_absent", None)
                if not callable(create_fn):
                    raise GrantPersistenceError(
                        "Configured grant_store does not support atomic create_if_absent persistence."
                    )
                try:
                    created = create_fn(access_contract.request_id, grant_record)
                except DuplicateAccessRequestError:
                    raise
                except Exception as exc:
                    safe_exc = _sanitize_grant_error(str(exc), (raw_token, token_storage_key))
                    reason = f"Failed to persist access grant: {safe_exc}"
                    self._emit_audit(
                        request_id=req_id,
                        actor=actor,
                        application_id=request_data.application_id,
                        capability_id=capability.capability_id,
                        action="ACCESS_REQUEST",
                        result="DENIED",
                        reason=reason,
                    )
                    raise GrantPersistenceError(reason) from None
                if not created:
                    reason = f"Access request_id '{req_id}' already exists."
                    self._emit_audit(
                        request_id=req_id,
                        actor=actor,
                        application_id=request_data.application_id,
                        capability_id=capability.capability_id,
                        action="ACCESS_REQUEST",
                        result="DENIED",
                        reason=reason,
                    )
                    raise DuplicateAccessRequestError(reason)
                try:
                    self.grant_store.save(token_storage_key, grant_record)
                except Exception as exc:
                    try:
                        delete_fn = getattr(self.grant_store, "delete", None)
                        if callable(delete_fn):
                            delete_fn(access_contract.request_id)
                    except Exception:
                        logger.warning("Failed to roll back grant request_id '%s' after token save failure", req_id)
                    safe_exc = _sanitize_grant_error(str(exc), (raw_token, token_storage_key))
                    reason = f"Failed to persist access token to grant store: {safe_exc}"
                    self._emit_audit(
                        request_id=req_id,
                        actor=actor,
                        application_id=request_data.application_id,
                        capability_id=capability.capability_id,
                        action="ACCESS_REQUEST",
                        result="DENIED",
                        reason=reason,
                    )
                    raise GrantPersistenceError(reason) from None

            self._access_contracts[access_contract.request_id] = cached_contract
            self._access_contracts[token_hash] = cached_contract
            self._access_contract_actors[token_hash] = actor
            self._access_contract_actors[access_contract.request_id] = actor

        self._emit_audit(
            request_id=req_id,
            actor=actor,
            application_id=request_data.application_id,
            capability_id=capability.capability_id,
            action="ACCESS_REQUEST",
            result="GRANTED",
            reason=access_contract.reason or "Access authorized based on authenticated application identity, role, and matching purpose.",
        )

        # Return the newly minted raw token exactly once to the authorized caller.
        return access_contract

    def _evict_grant_cache(
        self,
        *,
        cache_key: Optional[str] = None,
        token_hash: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> None:
        for k in (cache_key, token_hash, request_id):
            if k:
                self._access_contracts.pop(k, None)
                self._access_contract_actors.pop(k, None)

    def get_access_contract(self, request_id_or_token: str) -> Optional[AccessContract]:
        """
        D2 / Stage 5B Authoritative Hash-Based Grant Resolution:
        - Raw grant tokens ('grant-*') are hashed with SHA-256 before cache or store lookup.
          Raw tokens are never stored as keys or plaintext values in grant_store.
        - When a persistent grant_store is configured, it is authoritative across workers.
        - Missing, revoked, malformed, mismatched, or unreadable records evict cache and fail closed.
        """
        if not isinstance(request_id_or_token, str) or not request_id_or_token.strip():
            return None
        key_clean = request_id_or_token.strip()
        if not re.match(r"^[A-Za-z0-9_-]{1,128}$", key_clean):
            return None

        is_raw_token = key_clean.startswith("grant-")
        lookup_hash: Optional[str] = _hash_grant_token(key_clean) if is_raw_token else None
        storage_key = _grant_token_storage_key(lookup_hash) if lookup_hash is not None else key_clean
        cache_key = lookup_hash if lookup_hash is not None else key_clean

        if self.grant_store is not None:
            try:
                data = self.grant_store.load(storage_key)
            except Exception as exc:
                safe_exc = _sanitize_grant_error(str(exc), (key_clean if is_raw_token else None, storage_key))
                logger.error("Authoritative grant store read error for '%s': %s", _redact_grant_key(key_clean), safe_exc)
                self._evict_grant_cache(cache_key=cache_key)
                return None

            if not data or not isinstance(data, dict):
                self._evict_grant_cache(cache_key=cache_key)
                return None

            stored_hash = data.get("token_hash")
            contract_obj = data.get("contract")

            if data.get("revoked", False):
                req_id_val = contract_obj.get("request_id") if isinstance(contract_obj, dict) else None
                self._evict_grant_cache(
                    cache_key=cache_key,
                    token_hash=stored_hash if isinstance(stored_hash, str) else None,
                    request_id=req_id_val if isinstance(req_id_val, str) else None,
                )
                return None

            if not contract_obj or not isinstance(contract_obj, dict):
                self._evict_grant_cache(cache_key=cache_key)
                return None

            req_id_val = contract_obj.get("request_id")
            if not isinstance(req_id_val, str) or not req_id_val:
                self._evict_grant_cache(cache_key=cache_key)
                return None

            # Verify authoritative binding between lookup key and stored contract/hash
            if is_raw_token:
                if not isinstance(stored_hash, str) or not lookup_hash or not hmac.compare_digest(stored_hash, lookup_hash):
                    logger.warning("Mismatched token hash in grant store for key '%s'", _redact_grant_key(key_clean))
                    self._evict_grant_cache(cache_key=cache_key, request_id=req_id_val)
                    return None
            else:
                if req_id_val != key_clean:
                    logger.warning("Mismatched contract in grant store for key '%s'", _redact_grant_key(key_clean))
                    self._evict_grant_cache(cache_key=cache_key)
                    return None

            actor_val = data.get("actor")
            authoritative_actor = actor_val if isinstance(actor_val, str) else ""

            # Always ensure cached/returned contract never carries a raw token value
            sanitized_raw_contract = dict(contract_obj)
            sanitized_raw_contract["access_token"] = "[REDACTED]"

            cached_contract = self._access_contracts.get(cache_key)
            if cached_contract is not None:
                if isinstance(stored_hash, str) and stored_hash:
                    self._access_contract_actors[stored_hash] = authoritative_actor
                self._access_contract_actors[cached_contract.request_id] = authoritative_actor
                return cached_contract

            try:
                contract = AccessContract.model_validate(sanitized_raw_contract)
            except Exception as exc:
                safe_exc = _sanitize_grant_error(str(exc), (key_clean if is_raw_token else None,))
                logger.warning("Malformed AccessContract record in grant store for '%s': %s", _redact_grant_key(key_clean), safe_exc)
                self._evict_grant_cache(cache_key=cache_key)
                return None

            self._access_contracts[contract.request_id] = contract
            self._access_contract_actors[contract.request_id] = authoritative_actor
            if isinstance(stored_hash, str) and stored_hash:
                self._access_contracts[stored_hash] = contract
                self._access_contract_actors[stored_hash] = authoritative_actor
            return contract

        # In-memory only mode (when grant_store is explicitly None)
        return self._access_contracts.get(cache_key)

    def get_access_contract_actor(self, request_id_or_token: str) -> Optional[str]:
        contract = self.get_access_contract(request_id_or_token)
        if not contract:
            return None
        if isinstance(request_id_or_token, str) and request_id_or_token.strip().startswith("grant-"):
            token_hash = _hash_grant_token(request_id_or_token.strip())
            actor = self._access_contract_actors.get(token_hash)
            if actor:
                return actor
        return self._access_contract_actors.get(contract.request_id)

    def revoke_access_contract(self, request_id_or_token: str, actor: str, reason: str = "") -> bool:
        contract = self.get_access_contract(request_id_or_token)
        if not contract:
            return False

        raw_token_input = (
            request_id_or_token.strip()
            if isinstance(request_id_or_token, str) and request_id_or_token.strip().startswith("grant-")
            else None
        )
        token_hash: Optional[str] = _hash_grant_token(raw_token_input) if raw_token_input else None

        if self.grant_store is not None:
            try:
                data = self.grant_store.load(contract.request_id)
                if data is None and token_hash is not None:
                    data = self.grant_store.load(_grant_token_storage_key(token_hash))
                data = data or {}
                if token_hash is None and isinstance(data.get("token_hash"), str):
                    token_hash = data["token_hash"]
                if isinstance(data.get("contract"), dict):
                    data["contract"]["access_token"] = "[REDACTED]"
                data["revoked"] = True
                data["revoked_at"] = datetime.now(timezone.utc).isoformat()
                data["revoked_by"] = actor
                data["revocation_reason"] = reason
                self.grant_store.save(contract.request_id, data)
                if token_hash:
                    self.grant_store.save(_grant_token_storage_key(token_hash), data)
            except Exception as exc:
                safe_exc = _sanitize_grant_error(
                    str(exc),
                    (raw_token_input, _grant_token_storage_key(token_hash) if token_hash else None),
                )
                logger.error("Failed to persist revocation to grant store: %s", safe_exc)
                raise RuntimeError(f"Failed to persist grant revocation: {safe_exc}") from None

        self._evict_grant_cache(token_hash=token_hash, request_id=contract.request_id)

        self._emit_audit(
            request_id=contract.request_id,
            actor=actor,
            application_id=contract.application_id,
            capability_id=contract.capability_id,
            action="ACCESS_REVOKED",
            result="REVOKED",
            reason=reason or "Access contract revoked by administrator.",
        )
        return True

    def retrieve(
        self,
        actor: str,
        roles: List[str],
        capability_id: str,
        retrieve_req: CapabilityRetrieveRequest,
    ) -> CapabilityRetrieveResponse:
        if retrieve_req.capability_version is not None:
            requested_cap_version = retrieve_req.capability_version.strip()
            capability = self.get_capability_version(capability_id, requested_cap_version)
        else:
            requested_cap_version = None
            capability = self.get_capability(capability_id)
        if not capability:
            raise CapabilityNotFoundError(f"Capability '{capability_id}' not found.")

        # Resolve access grant: retrieval strictly requires a valid access_token
        # (request_id-only retrieval is disabled to prevent identifier-based bypass).
        raw_token = (retrieve_req.access_token or "").strip() if retrieve_req.access_token else ""
        has_explicit_credential = bool(raw_token)
        contract: Optional[AccessContract] = None
        token_hash: Optional[str] = None

        if raw_token:
            token_hash = _hash_grant_token(raw_token)
            if raw_token.startswith("grant-"):
                contract = self.get_access_contract(raw_token)
            else:
                contract = None

        if not contract:
            if not has_explicit_credential:
                reason = (
                    "Valid access grant required. Retrieval requires an authorized access_token "
                    "(request_id alone is not accepted)."
                )
                self._emit_audit(
                    request_id=retrieve_req.request_id or "unknown",
                    actor=actor,
                    application_id=retrieve_req.application_id or "unknown",
                    capability_id=capability_id,
                    action="DATA_RETRIEVAL",
                    result="DENIED",
                    reason=reason,
                    trace_id=retrieve_req.trace_id,
                    execution_id=retrieve_req.execution_id,
                )
                raise CapabilityAccessDeniedError(reason)
            else:
                was_revoked = False
                if self.grant_store is not None and token_hash is not None:
                    try:
                        data = self.grant_store.load(_grant_token_storage_key(token_hash))
                        if data and data.get("revoked", False):
                            was_revoked = True
                    except Exception:
                        pass

                reason = (
                    "Access grant has been revoked."
                    if was_revoked
                    else "Valid access grant required. Provided token is invalid or unauthorized."
                )
                self._emit_audit(
                    request_id=retrieve_req.request_id or "unknown",
                    actor=actor,
                    application_id=retrieve_req.application_id or "unknown",
                    capability_id=capability_id,
                    action="DATA_RETRIEVAL",
                    result="DENIED",
                    reason=reason,
                    trace_id=retrieve_req.trace_id,
                    execution_id=retrieve_req.execution_id,
                )
                raise CapabilityAccessDeniedError(reason)

        # If caller supplied both access_token and request_id, confirm they identify the same grant
        if retrieve_req.request_id and retrieve_req.request_id.strip() != contract.request_id:
            reason = (
                "Provided request_id does not match the access grant bound to this access_token."
            )
            self._emit_audit(
                request_id=contract.request_id,
                actor=actor,
                application_id=retrieve_req.application_id or contract.application_id,
                capability_id=capability_id,
                action="DATA_RETRIEVAL",
                result="DENIED",
                reason=reason,
                trace_id=retrieve_req.trace_id,
                execution_id=retrieve_req.execution_id,
            )
            raise CapabilityAccessDeniedError(reason)

        # Ensure grant authorizes the requested capability
        if contract.capability_id != capability_id:
            reason = f"Access contract '{contract.request_id}' was issued for '{contract.capability_id}', not '{capability_id}'."
            self._emit_audit(
                request_id=contract.request_id,
                actor=actor,
                application_id=retrieve_req.application_id or contract.application_id,
                capability_id=capability_id,
                action="DATA_RETRIEVAL",
                result="DENIED",
                reason=reason,
                trace_id=retrieve_req.trace_id,
                execution_id=retrieve_req.execution_id,
            )
            raise CapabilityAccessDeniedError(reason)

        # Always enforce grant capability_version against the actual capability version
        # being retrieved (even when capability_version is omitted on retrieve).
        if contract.capability_version != capability.capability_version:
            reason = (
                f"Access contract '{contract.request_id}' was issued for capability version "
                f"'{contract.capability_version}', not '{capability.capability_version}'."
            )
            self._emit_audit(
                request_id=contract.request_id,
                actor=actor,
                application_id=retrieve_req.application_id or contract.application_id,
                capability_id=capability_id,
                action="DATA_RETRIEVAL",
                result="DENIED",
                reason=reason,
                trace_id=retrieve_req.trace_id,
                execution_id=retrieve_req.execution_id,
            )
            raise CapabilityAccessDeniedError(reason)

        # Validate consumer/application binding
        if retrieve_req.application_id and retrieve_req.application_id != contract.application_id:
            reason = f"The access contract is not valid for this application: issued to '{contract.application_id}', not '{retrieve_req.application_id}'."
            self._emit_audit(
                request_id=contract.request_id,
                actor=actor,
                application_id=retrieve_req.application_id,
                capability_id=capability_id,
                action="DATA_RETRIEVAL",
                result="DENIED",
                reason=reason,
                trace_id=retrieve_req.trace_id,
                execution_id=retrieve_req.execution_id,
            )
            raise CapabilityAccessDeniedError(reason)

        # Validate actor binding
        grant_actor = (
            self._access_contract_actors.get(token_hash) if token_hash else None
        ) or self._access_contract_actors.get(contract.request_id)
        if not grant_actor and self.grant_store is not None:
            try:
                g_data = self.grant_store.load(contract.request_id)
                if g_data:
                    grant_actor = g_data.get("actor")
            except Exception:
                pass

        if grant_actor and actor != grant_actor:
            reason = f"Access contract '{contract.request_id}' is bound to actor '{grant_actor}', cannot be used by '{actor}'."
            self._emit_audit(
                request_id=contract.request_id,
                actor=actor,
                application_id=retrieve_req.application_id or contract.application_id,
                capability_id=capability_id,
                action="DATA_RETRIEVAL",
                result="DENIED",
                reason=reason,
                trace_id=retrieve_req.trace_id,
                execution_id=retrieve_req.execution_id,
            )
            raise CapabilityAccessDeniedError(reason)

        # Check grant expiry
        if contract.expires_at:
            try:
                exp_dt = datetime.fromisoformat(contract.expires_at)
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) >= exp_dt:
                    reason = f"Access contract '{contract.request_id}' has expired."
                    self._emit_audit(
                        request_id=contract.request_id,
                        actor=actor,
                        application_id=retrieve_req.application_id or contract.application_id,
                        capability_id=capability_id,
                        action="DATA_RETRIEVAL",
                        result="DENIED",
                        reason=reason,
                        trace_id=retrieve_req.trace_id,
                        execution_id=retrieve_req.execution_id,
                    )
                    raise CapabilityAccessDeniedError(reason)
            except (ValueError, TypeError) as exc:
                logger.warning("Could not parse expires_at timestamp: %s", exc)

        # Resolve requested dataset version and package deterministically BEFORE provenance lookup
        packages = self.package_registry.list_all()
        requested_dataset_version = (
            retrieve_req.dataset_version.strip()
            if retrieve_req.dataset_version is not None and retrieve_req.dataset_version.strip()
            else None
        )
        if retrieve_req.dataset_version is not None and requested_dataset_version is None:
            raise ValueError("dataset_version must be non-empty when provided.")
        try:
            package = DatasetRetrievalService._select_current_package(
                packages,
                capability.dataset_id,
                dataset_version=requested_dataset_version,
            )
        except PackageNotFoundError as exc:
            if requested_dataset_version is not None:
                reason = (
                    f"Dataset '{capability.dataset_id}' version '{requested_dataset_version}' "
                    f"not found for capability '{capability_id}'."
                )
                self._emit_audit(
                    request_id=contract.request_id,
                    actor=actor,
                    application_id=contract.application_id,
                    capability_id=capability_id,
                    action="DATA_RETRIEVAL",
                    result="NOT_FOUND",
                    reason=reason,
                    trace_id=retrieve_req.trace_id,
                    execution_id=retrieve_req.execution_id,
                )
                raise CapabilityNotFoundError(reason) from exc
            package = None

        # Fetch provenance bound to the exact selected/requested dataset version
        provenance = self.retrieval_service.get_dataset_provenance(
            capability.dataset_id,
            dataset_version=requested_dataset_version,
        )

        is_prod = _is_production_env()
        if package:
            is_demo_fixture = (not is_prod) and (
                "[DEMO]" in capability.capability_name or "Demo" in capability.description
            )
            is_registry_seeded_stub = (
                package.status == PackageStatus.REGISTERED
                and bool(package.history and package.history[0].actor == "capability_registry")
                and capability.status != CapabilityStatus.CERTIFIED
            )
            # Evaluate readiness for production/lifecycle-managed packages or deprecated packages
            if (not is_demo_fixture and not is_registry_seeded_stub) or package.status in (PackageStatus.DEPRECATED, PackageStatus.ARCHIVED):
                readiness = self.retrieval_service.retrieval_readiness_service.assess(package.package_id)
                if readiness.status == RetrievalStatus.NOT_RETRIEVABLE:
                    reason = f"Dataset '{capability.dataset_id}' for capability '{capability_id}' is NOT_RETRIEVABLE: {readiness.corrective_actions}"
                    self._emit_audit(
                        request_id=contract.request_id,
                        actor=actor,
                        application_id=contract.application_id,
                        capability_id=capability_id,
                        action="DATA_RETRIEVAL",
                        result="DENIED",
                        reason=reason,
                        trace_id=retrieve_req.trace_id,
                        execution_id=retrieve_req.execution_id,
                    )
                    raise CapabilityAccessDeniedError(reason)

        is_synthetic = False
        data_mode = "LIVE"
        provenance_warning: Optional[str] = None
        payload_data = None
        simulation_allowed = self._is_simulation_allowed(capability)

        is_earthquake_capability = (
            capability.capability_id == "cap-gev-earthquake-monitoring"
            or capability.dataset_id == "ds-gev-seismic-events"
        )
        if is_earthquake_capability:
            if self.earthquake_observation_service is None and not simulation_allowed:
                reason = (
                    f"Real observation store for capability '{capability.capability_id}' is not configured "
                    "and synthetic fallback is disabled."
                )
                self._emit_audit(
                    request_id=contract.request_id,
                    actor=actor,
                    application_id=contract.application_id,
                    capability_id=capability_id,
                    action="DATA_RETRIEVAL",
                    result="UNAVAILABLE",
                    reason=reason,
                    trace_id=retrieve_req.trace_id,
                    execution_id=retrieve_req.execution_id,
                )
                raise CapabilityDataUnavailableError(reason)
            payload_data = self._get_earthquake_payload(retrieve_req.query_params or {})
            if self.earthquake_observation_service is None:
                is_synthetic = True
                data_mode = "SIMULATION_SYNTHETIC"
                provenance_warning = "Simulated empty observation payload — live observation service not configured."
            else:
                is_synthetic = False
                data_mode = "LIVE"

        if payload_data is None and self.sql_store is not None:
            try:
                target_version = requested_dataset_version or (package.dataset_version if package else None)
                version_mismatch_detected = False
                for db_name in ("relational_db", "analytics_db", "document_db", "metadata_db"):
                    records = self.sql_store.list_target_records(
                        target_database=db_name,
                        dataset_id=capability.dataset_id,
                        limit=100,
                    )
                    if not records:
                        continue
                    summary_fn = getattr(self.sql_store, "get_target_dataset", None)
                    summary = summary_fn(target_database=db_name, dataset_id=capability.dataset_id) if callable(summary_fn) else None
                    stored_meta = summary.get("metadata") if isinstance(summary, dict) and isinstance(summary.get("metadata"), dict) else {}
                    stored_version = stored_meta.get("dataset_version")
                    if stored_version is not None:
                        if target_version is not None and str(stored_version).strip() != str(target_version).strip():
                            logger.warning(
                                "Skipping SQL target records for dataset '%s' in '%s': stored version '%s' != target version '%s'",
                                capability.dataset_id,
                                db_name,
                                stored_version,
                                target_version,
                            )
                            version_mismatch_detected = True
                            continue
                    elif requested_dataset_version is not None:
                        logger.warning(
                            "Skipping unversioned SQL target records for dataset '%s' in '%s' because explicit dataset_version '%s' was requested.",
                            capability.dataset_id,
                            db_name,
                            requested_dataset_version,
                        )
                        version_mismatch_detected = True
                        continue
                    payload_data = {"records": records, "record_count": len(records), "dataset_id": capability.dataset_id}
                    if stored_version is not None:
                        payload_data["dataset_version"] = str(stored_version).strip()
                    data_mode = "SQL_STORE"
                    break
                if payload_data is None and version_mismatch_detected and not simulation_allowed:
                    reason = (
                        f"SQL target records for dataset '{capability.dataset_id}' do not match requested version "
                        f"'{target_version}'."
                    )
                    self._emit_audit(
                        request_id=contract.request_id,
                        actor=actor,
                        application_id=contract.application_id,
                        capability_id=capability_id,
                        action="DATA_RETRIEVAL",
                        result="UNAVAILABLE",
                        reason=reason,
                        trace_id=retrieve_req.trace_id,
                        execution_id=retrieve_req.execution_id,
                    )
                    raise CapabilityDataUnavailableError(reason)
            except CapabilityDataUnavailableError:
                raise
            except Exception as exc:
                logger.warning("Could not query sql_store for target records: %s", exc)

        if payload_data is None and self.vana_client and self.vana_client.is_configured():
            vana_matched = False
            try:
                if (
                    capability.capability_id == "cap-vana-forest-cover"
                    or capability.dataset_id == "DS-FSI-ISFR-2023-FOREST-COVER"
                ):
                    vana_matched = True
                    payload_data = self.vana_client.get_forest_cover_records(retrieve_req.query_params)
                elif (
                    capability.capability_id == "cap-vana-thane-creek-carbon"
                    or capability.dataset_id == "DS-VANA-THANE-CREEK-BLUE-CARBON"
                ):
                    vana_matched = True
                    payload_data = self.vana_client.get_carbon_thane_creek()
                elif (
                    capability.capability_id == "cap-vana-spatial-layers"
                    or capability.dataset_id == "DS-VANA-SPATIAL-LAYERS"
                ):
                    vana_matched = True
                    layer_id = (retrieve_req.query_params or {}).get("layer_id", "sanctuary_boundary")
                    payload_data = self.vana_client.get_spatial_geojson(layer_id)
                elif capability.capability_id == "cap-mangrove-monitoring":
                    vana_matched = True
                    payload_data = self.vana_client.get_real_observations(retrieve_req.query_params)
                if vana_matched and payload_data is not None:
                    data_mode = "VANA_LIVE"
            except Exception as exc:
                reason = f"VANA live data retrieval failed for capability '{capability.capability_id}': {exc}"
                logger.warning(reason)
                self._emit_audit(
                    request_id=contract.request_id,
                    actor=actor,
                    application_id=contract.application_id,
                    capability_id=capability_id,
                    action="DATA_RETRIEVAL",
                    result="UNAVAILABLE",
                    reason=reason,
                    trace_id=retrieve_req.trace_id,
                    execution_id=retrieve_req.execution_id,
                )
                raise VanaUnavailableError(reason) from exc

        if payload_data is None and capability.domain.lower() == "marketing" and simulation_allowed:
            sample_payload = self._load_cmo_sample_payload(retrieve_req.query_params or {})
            if sample_payload is not None:
                payload_data = sample_payload
                is_synthetic = True
                data_mode = "FILE_FIXTURE"
                provenance_warning = "File-backed CMO sample dataset — not live BIQOS telemetry."

        if payload_data is None:
            if not simulation_allowed:
                reason = (
                    f"Real data for capability '{capability.capability_id}' (dataset '{capability.dataset_id}') "
                    "is currently unavailable. Synthetic fallback is disabled."
                )
                self._emit_audit(
                    request_id=contract.request_id,
                    actor=actor,
                    application_id=contract.application_id,
                    capability_id=capability_id,
                    action="DATA_RETRIEVAL",
                    result="UNAVAILABLE",
                    reason=reason,
                    trace_id=retrieve_req.trace_id,
                    execution_id=retrieve_req.execution_id,
                )
                raise CapabilityDataUnavailableError(reason)
            is_synthetic = True
            data_mode = "DEMO_FIXTURE" if "[DEMO]" in capability.capability_name else "SIMULATION_SYNTHETIC"
            provenance_warning = (
                "Simulated demo fixture payload — not live production data."
                if data_mode == "DEMO_FIXTURE"
                else "Simulated synthetic payload enabled via MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL — not live production data."
            )
            payload_data = self._generate_canonical_domain_payload(capability, retrieve_req.query_params)

        content_digest = hashlib.sha256(json.dumps(payload_data, sort_keys=True).encode()).hexdigest()

        provenance_payload: Dict[str, Any] = {
            "dataset_id": capability.dataset_id,
            "dataset_version": package.dataset_version if package else capability.capability_version,
            "package_id": package.package_id if package else None,
            "capability_id": capability.capability_id,
            "version": capability.capability_version,
            "retrieval_timestamp": datetime.now(timezone.utc).isoformat(),
            "content_digest_sha256": content_digest,
            "is_synthetic": is_synthetic,
            "data_mode": data_mode,
            "masterdb_lineage": provenance.get("masterdb_lineage"),
            "mdu_provenance": provenance.get("mdu_provenance"),
            "source": capability.provenance.get("source", "MASTERDB Canonical Data Layer"),
            "repository": capability.provenance.get("repository"),
            "commit": capability.provenance.get("commit"),
            "certification": capability.provenance.get("certification"),
        }
        if provenance_warning:
            provenance_payload["warning"] = provenance_warning

        response = CapabilityRetrieveResponse(
            data=payload_data,
            capability={
                "capability_id": capability.capability_id,
                "capability_name": capability.capability_name,
                "description": capability.description,
                "domain": capability.domain,
                "dataset_id": capability.dataset_id,
                "version": capability.capability_version,
            },
            contract_version=capability.contract_version,
            provenance=provenance_payload,
            content_digest_sha256=content_digest,
            request_id=contract.request_id,
            trace_id=retrieve_req.trace_id,
            execution_id=retrieve_req.execution_id,
            access_metadata={
                "application_id": contract.application_id,
                "purpose": contract.purpose,
                "access_token": "[REDACTED]",
                "authorization_status": "AUTHORIZED",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "expires_at": contract.expires_at,
            },
        )

        self._emit_audit(
            request_id=contract.request_id,
            actor=actor,
            application_id=contract.application_id,
            capability_id=capability.capability_id,
            action="DATA_RETRIEVAL",
            result="SUCCESS",
            reason=f"Data retrieved successfully via TANTRA access contract boundary (synthetic={is_synthetic}, mode={data_mode}).",
            trace_id=retrieve_req.trace_id,
            execution_id=retrieve_req.execution_id,
        )

        return response

    def _get_earthquake_payload(self, params: Dict[str, Any]) -> Dict[str, Any]:
        observations = (
            self.earthquake_observation_service.list(limit=None)
            if self.earthquake_observation_service is not None
            else []
        )

        min_magnitude = params.get("min_magnitude")
        max_magnitude = params.get("max_magnitude")
        try:
            if isinstance(min_magnitude, bool) or isinstance(max_magnitude, bool):
                raise ValueError("boolean is not a magnitude")
            minimum = float(min_magnitude) if min_magnitude is not None else None
            maximum = float(max_magnitude) if max_magnitude is not None else None
        except (TypeError, ValueError) as exc:
            raise ValueError("Query parameters `min_magnitude`/`max_magnitude` must be numeric") from exc
        if any(value is not None and (not math.isfinite(value) or not (-2 <= value <= 10)) for value in (minimum, maximum)):
            raise ValueError("magnitude filters must be between -2 and 10")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ValueError("min_magnitude must not exceed max_magnitude")
        if minimum is not None:
            observations = [
                item for item in observations
                if float(item.get("magnitude", float("-inf"))) >= minimum
            ]
        if maximum is not None:
            observations = [
                item for item in observations
                if float(item.get("magnitude", float("inf"))) <= maximum
            ]

        time_window = params.get("time_window")
        if time_window is not None:
            match = re.fullmatch(r"(\d+)([hd])", str(time_window).strip().lower())
            if not match or int(match.group(1)) < 1:
                raise ValueError("time_window must be specified in hours or days, such as '24h' or '7d'.")
            amount = int(match.group(1))
            window = timedelta(hours=amount) if match.group(2) == "h" else timedelta(days=amount)
            cutoff = datetime.now(timezone.utc) - window
            recent_observations = []
            for item in observations:
                event_time = datetime.fromisoformat(item["event_time_utc"].replace("Z", "+00:00"))
                if event_time.tzinfo is None:
                    event_time = event_time.replace(tzinfo=timezone.utc)
                if event_time >= cutoff:
                    recent_observations.append(item)
            observations = recent_observations

        raw_limit = params.get("limit", 100)
        all_observations = raw_limit is None or (isinstance(raw_limit, str) and raw_limit.strip().lower() == "all") or params.get("all") is True
        try:
            limit = len(observations) if all_observations else int(raw_limit)
            offset = int(params.get("offset", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("limit must be an integer from 1 to 1000 or 'all'; offset must be a non-negative integer") from exc
        if (not all_observations and not 1 <= limit <= 1000) or offset < 0:
            raise ValueError("limit must be an integer from 1 to 1000 or 'all'; offset must be a non-negative integer")
        filtered_count = len(observations)
        observations = observations[offset:offset + limit]
        return {
            "dataset_id": "ds-gev-seismic-events",
            "capability_id": "cap-gev-earthquake-monitoring",
            "count": filtered_count,
            "returned_count": len(observations),
            "limit": limit,
            "offset": offset,
            "observations": observations,
        }

    @staticmethod
    def _is_simulation_allowed(capability: Capability) -> bool:
        """Allow synthetic/fixture payloads only outside production when explicitly enabled or for [DEMO] fixtures."""
        if _is_production_env():
            return False
        env_flag = os.getenv("MASTERDB_ALLOW_SYNTHETIC_RETRIEVAL", "").strip().lower()
        if env_flag in ("1", "true", "yes"):
            return True
        return "[DEMO]" in (capability.capability_name or "")

    @staticmethod
    def _load_cmo_sample_payload(params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Load file-backed CMO sample records when present; return None if absent."""
        raw_path = Path(__file__).resolve().parent.parent / "datasets" / "cmo" / "cmo_marketing_sample_valid.json"
        if not raw_path.is_file():
            return None
        now = datetime.now(timezone.utc).isoformat()
        try:
            with open(raw_path, "r", encoding="utf-8") as fh:
                raw_data = json.load(fh)
            records = raw_data.get("records", [])
            ch = params.get("channel")
            st = params.get("status")
            if ch:
                records = [r for r in records if str(r.get("channel")).lower() == str(ch).lower()]
            if st:
                records = [r for r in records if str(r.get("status")).upper() == str(st).upper()]
            min_roas = params.get("min_roas")
            if min_roas is not None:
                records = [r for r in records if float(r.get("roas", 0)) >= float(min_roas)]
            lim = int(params.get("limit", 100))
            records = records[:lim]
            total_spend = sum(float(r.get("spend_usd", 0)) for r in records)
            total_rev = sum(float(r.get("revenue_usd", 0)) for r in records)
            overall_roas = round(total_rev / total_spend, 2) if total_spend > 0 else 0.0
            return {
                "dataset_id": "ds-cmo-marketing-001",
                "capability_id": "cap-cmo-marketing-intelligence",
                "record_count": len(records),
                "summary": {
                    "total_spend_usd": total_spend,
                    "total_revenue_usd": total_rev,
                    "overall_roas": overall_roas,
                },
                "records": records,
                "timestamp": now,
            }
        except Exception as exc:
            logger.warning("Error reading CMO sample records: %s", exc)
            return None

    def _generate_canonical_domain_payload(self, capability: Capability, params: Dict[str, Any]) -> Dict[str, Any]:
        """Generate domain payload proving generic capability model works for any domain."""
        domain = capability.domain.lower()
        now = datetime.now(timezone.utc).isoformat()
        
        if domain == "geospatial":
            if capability.capability_id == "cap-vana-forest-cover" or capability.dataset_id == "DS-FSI-ISFR-2023-FOREST-COVER":
                return {
                    "dataset_id": "DS-FSI-ISFR-2023-FOREST-COVER",
                    "authority": "Forest Survey of India (ISFR 2023)",
                    "records": [
                        {"district": "Thane", "very_dense_forest": 124.5, "moderately_dense_forest": 480.2, "open_forest": 512.8, "total_canopy": 1117.5},
                        {"district": "Mumbai Suburban", "very_dense_forest": 12.0, "moderately_dense_forest": 54.0, "open_forest": 98.0, "total_canopy": 164.0},
                    ],
                    "mangrove_cover_sq_km": 66.0,
                    "observation_timestamp": now,
                    "governance_status": "CANONICAL_ISFR_2023",
                }
            elif capability.capability_id == "cap-vana-thane-creek-carbon" or capability.dataset_id == "DS-VANA-THANE-CREEK-BLUE-CARBON":
                return {
                    "dataset_id": "DS-VANA-THANE-CREEK-BLUE-CARBON",
                    "authority": "VANA Carbon Quantification Engine",
                    "mangrove_blue_carbon_stock_tC": 184500.0,
                    "measured_vs_satellite_segregation": {
                        "measured_soil_organic_carbon_tC_per_ha": 142.3,
                        "aboveground_biomass_satellite_tC_per_ha": 68.7,
                        "validation_status": "CONVERGED",
                    },
                    "observation_timestamp": now,
                }
            elif capability.capability_id == "cap-vana-spatial-layers" or capability.dataset_id == "DS-VANA-SPATIAL-LAYERS":
                return {
                    "type": "FeatureCollection",
                    "layer_id": params.get("layer_id", "sanctuary_boundary"),
                    "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {
                                "type": "Polygon",
                                "coordinates": [[[72.93, 19.01], [72.99, 19.01], [72.99, 19.15], [72.93, 19.15], [72.93, 19.01]]],
                            },
                            "properties": {
                                "name": "Thane Creek Flamingo Sanctuary",
                                "area_sq_km": 16.9,
                                "boundary_classification": "OFFICIAL_WILDLIFE_SANCTUARY",
                            },
                        }
                    ],
                    "timestamp": now,
                }
            elif capability.capability_id == "cap-mangrove-monitoring" or capability.dataset_id == "ds-mangrove-001":
                return {
                    "dataset_type": "mangrove_cover_index",
                    "region": params.get("region", "Sundarbans-Zone-A"),
                    "canopy_density_pct": 84.5,
                    "biomass_index": 0.92,
                    "observation_timestamp": now,
                    "coordinates": {"lat": 21.9497, "lon": 88.9439},
                }
            return {
                "dataset_type": "geospatial_canonical_records",
                "dataset_id": capability.dataset_id,
                "domain": domain,
                "parameters": params,
                "record_count": 0,
                "records": [],
                "timestamp": now,
            }
        elif domain == "maritime":
            return {
                "dataset_type": "vessel_manifest_tracking",
                "vessel_id": params.get("vessel_id", "IMO-9823412"),
                "port_origin": "JNPT Navi Mumbai",
                "port_destination": "Port of Singapore",
                "status": "IN_TRANSIT",
                "cargo_weight_tonnes": 45000,
                "telemetry_timestamp": now,
            }
        elif domain == "finance":
            return {
                "dataset_type": "financial_market_index",
                "symbol": params.get("symbol", "BHIV-INDEX-30"),
                "value": 48291.50,
                "currency": "INR",
                "risk_rating": "AAA",
                "as_of": now,
            }
        elif domain == "infrastructure":
            return {
                "dataset_type": "highway_corridor_telemetry",
                "corridor_id": params.get("corridor_id", "NH-44-SECTOR-4"),
                "traffic_volume_vph": 3450,
                "pavement_quality_score": 9.1,
                "active_tolls": 12,
                "updated_at": now,
            }
        elif domain == "marketing":
            raw_path = Path(__file__).resolve().parent.parent / "datasets" / "cmo" / "cmo_marketing_sample_valid.json"
            if raw_path.is_file():
                try:
                    with open(raw_path, "r", encoding="utf-8") as fh:
                        raw_data = json.load(fh)
                    records = raw_data.get("records", [])
                    ch = params.get("channel")
                    st = params.get("status")
                    if ch:
                        records = [r for r in records if str(r.get("channel")).lower() == str(ch).lower()]
                    if st:
                        records = [r for r in records if str(r.get("status")).upper() == str(st).upper()]
                    min_roas = params.get("min_roas")
                    if min_roas is not None:
                        records = [r for r in records if float(r.get("roas", 0)) >= float(min_roas)]
                    lim = int(params.get("limit", 100))
                    records = records[:lim]
                    total_spend = sum(float(r.get("spend_usd", 0)) for r in records)
                    total_rev = sum(float(r.get("revenue_usd", 0)) for r in records)
                    overall_roas = round(total_rev / total_spend, 2) if total_spend > 0 else 0.0
                    return {
                        "dataset_id": "ds-cmo-marketing-001",
                        "capability_id": "cap-cmo-marketing-intelligence",
                        "record_count": len(records),
                        "summary": {
                            "total_spend_usd": total_spend,
                            "total_revenue_usd": total_rev,
                            "overall_roas": overall_roas,
                        },
                        "records": records,
                        "timestamp": now,
                    }
                except Exception as exc:
                    logger.warning("Error reading CMO sample records: %s", exc)
            return {
                "dataset_type": "marketing_intelligence_records",
                "campaign_id": params.get("campaign_id", "CMP-2026-Q4-001"),
                "channel": params.get("channel", "search"),
                "impressions": 125000,
                "clicks": 6250,
                "conversions": 450,
                "spend_usd": 7500.0,
                "revenue_usd": 33750.0,
                "roas": 4.5,
                "cac": 16.67,
                "status": "ACTIVE",
                "as_of": now,
            }
        else:
            return {
                "dataset_type": f"{domain}_canonical_records",
                "domain": domain,
                "parameters": params,
                "record_count": 100,
                "timestamp": now,
            }

    def _emit_audit(
        self,
        request_id: str,
        actor: str,
        application_id: str,
        capability_id: str,
        action: str,
        result: str,
        reason: Optional[str],
        trace_id: Optional[str] = None,
        execution_id: Optional[str] = None,
    ) -> None:
        payload = {
            "request_id": request_id,
            "application_id": application_id,
            "capability_id": capability_id,
            "action": action,
            "result": result,
            "reason": reason,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if trace_id:
            payload["trace_id"] = trace_id
        if execution_id:
            payload["execution_id"] = execution_id
        self.audit_emitter.emit(event_type=f"capability_{action.lower()}", actor=actor, payload=payload)
        logger.info(
            "capability_audit event=%s actor=%s app=%s cap=%s result=%s trace=%s exec=%s",
            action, actor, application_id, capability_id, result, trace_id, execution_id
        )
