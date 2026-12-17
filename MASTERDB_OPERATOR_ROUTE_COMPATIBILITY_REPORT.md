# MasterDB Operator Route Compatibility Report

**Date:** 2026-12-17  
**Scope:** Enumeration of all **35** `Depends(require_admin_operator)` routes in MasterDB (`main.py`: 30, `api/pravah.py`: 3, `api/vajra.py`: 2), consumer dependency impact, and future least-privilege Sarathi policy mapping.

---

## 1. Complete Enumeration of All 35 `require_admin_operator` Routes

| # | Method | Path | Location & Handler | Functional Domain | Future Least-Privilege Sarathi Policy Scope |
|---|---|---|---|---|---|
| 1 | `POST` | `/pravah/pravah/events` | `api/pravah.py:69` (`ingest_event`) | Pravah Event Bus | `masterdb.pravah.write@v1` (proposed) |
| 2 | `POST` | `/pravah/pravah/replay` | `api/pravah.py:143` (`replay_events`) | Pravah Event Bus | `masterdb.pravah.write@v1` (proposed) |
| 3 | `POST` | `/pravah/pipeline/execute` | `api/pravah.py:204` (`execute_pipeline_route`) | Pravah Pipeline | `masterdb.pravah.write@v1` (proposed) |
| 4 | `GET` | `/vajra/users` | `api/vajra.py:232` (`list_vajra_users`) | VAJRA User Directory | `masterdb.vajra.read@v1` (`confirmed: False`) |
| 5 | `PATCH` | `/vajra/transactions/{tx_id}` | `api/vajra.py:322` (`update_vajra_transaction`) | VAJRA Transactions | `masterdb.vajra.write@v1` (`confirmed: False`) |
| 6 | `POST` | `/validate` | `main.py:1070` (`validate_dataset`) | Dataset Certification | `masterdb.certification.write@v1` (proposed) |
| 7 | `POST` | `/certify` | `main.py:1087` (`certify_dataset`) | Dataset Certification | `masterdb.certification.write@v1` (proposed) |
| 8 | `POST` | `/packages/register` | `main.py:1369` (`register_package`) | Package Registry | `masterdb.registry.write@v1` (proposed) |
| 9 | `POST` | `/packages/promote` | `main.py:1389` (`promote_package`) | Package Registry | `masterdb.registry.write@v1` (proposed) |
| 10 | `POST` | `/packages/deprecate` | `main.py:1414` (`deprecate_package`) | Package Registry | `masterdb.registry.write@v1` (proposed) |
| 11 | `POST` | `/packages/{package_id}/knowledge-object` | `main.py:1478` (`register_knowledge_object`) | Knowledge Objects | `masterdb.registry.write@v1` (proposed) |
| 12 | `POST` | `/tantra/datasets/register` | `main.py:1567` (`tantra_register_dataset`) | TANTRA Dataset Reg | `masterdb.tantra.write@v1` (proposed) |
| 13 | `POST` | `/shared/{service_name}/register` | `main.py:1688` (`register_shared_record`) | Shared Services | `masterdb.shared.write@v1` (proposed) |
| 14 | `PUT` | `/shared/{service_name}/{record_id}` | `main.py:1705` (`update_shared_record`) | Shared Services | `masterdb.shared.write@v1` (proposed) |
| 15 | `POST` | `/shared/{service_name}/{record_id}/deprecate` | `main.py:1724` (`deprecate_shared_record`) | Shared Services | `masterdb.shared.write@v1` (proposed) |
| 16 | `POST` | `/bcaes/convergence/{object_id}` | `main.py:2120` (`upsert_bcaes_convergence`) | BCAES Convergence | `masterdb.bcaes.write@v1` (proposed) |
| 17 | `POST` | `/connectors/geospatial/ingest` | `main.py:3070` (`geospatial_connector_ingest`) | Geospatial Ingest | `masterdb.ingest.write@v1` (proposed) |
| 18 | `POST` | `/earthquakes/usgs/ingest` | `main.py:3091` (`ingest_usgs_earthquakes`) | Geospatial Ingest | `masterdb.ingest.write@v1` (proposed) |
| 19 | `POST` | `/aisstream/ingest` | `main.py:3137` (`ingest_aisstream_positions`) | Maritime Ingest | `masterdb.ingest.write@v1` (proposed) |
| 20 | `POST` | `/aircraft/adsb/military/ingest` | `main.py:3192` (`ingest_military_aircraft`) | Aviation Ingest | `masterdb.ingest.write@v1` (proposed) |
| 21 | `POST` | `/wildfires/firms/ingest` | `main.py:3234` (`ingest_firms_active_fires`) | Wildfire Ingest | `masterdb.ingest.write@v1` (proposed) |
| 22 | `POST` | `/traffic/tomtom/ingest` | `main.py:3265` (`ingest_tomtom_traffic`) | Traffic Ingest | `masterdb.ingest.write@v1` (proposed) |
| 23 | `POST` | `/weather/wind/{model}/ingest` | `main.py:3315` (`ingest_wind_forecast`) | Weather Ingest | `masterdb.ingest.write@v1` (proposed) |
| 24 | `POST` | `/weather/open-meteo/ingest` | `main.py:3364` (`ingest_open_meteo_current`) | Weather Ingest | `masterdb.ingest.write@v1` (proposed) |
| 25 | `POST` | `/weather/radar/verify` | `main.py:3517` (`verify_noaa_radar`) | Weather Verify | `masterdb.ingest.write@v1` (proposed) |
| 26 | `POST` | `/weather/lightning/verify` | `main.py:3660` (`verify_lightning_density`) | Weather Verify | `masterdb.ingest.write@v1` (proposed) |
| 27 | `POST` | `/cyclones/nhc/ingest` | `main.py:3665` (`ingest_noaa_cyclones`) | Weather Ingest | `masterdb.ingest.write@v1` (proposed) |
| 28 | `POST` | `/weather/satellite/verify` | `main.py:3790` (`verify_satellite_cloud_product`) | Weather Verify | `masterdb.ingest.write@v1` (proposed) |
| 29 | `POST` | `/natural-earth/{dataset}/ingest` | `main.py:3819` (`ingest_natural_earth_dataset`) | Geospatial Ingest | `masterdb.ingest.write@v1` (proposed) |
| 30 | `POST` | `/dams/ingest` | `main.py:3894` (`ingest_gods_eye_view_dams`) | Dams Ingest | `masterdb.ingest.write@v1` (proposed) |
| 31 | `POST` | `/events/bhote-koshi/ingest` | `main.py:3986` (`ingest_bhote_koshi_event`) | Event Ingest | `masterdb.ingest.write@v1` (proposed) |
| 32 | `POST` | `/geospatial/3d-tiles/photorealistic/verify` | `main.py:4101` (`verify_photorealistic_tiles`) | Geospatial Verify | `masterdb.ingest.write@v1` (proposed) |
| 33 | `POST` | `/geospatial/satellite-imagery/verify` | `main.py:4180` (`verify_satellite_imagery_endpoint`) | Geospatial Verify | `masterdb.ingest.write@v1` (proposed) |
| 34 | `POST` | `/geospatial/terrain/verify` | `main.py:4228` (`verify_world_terrain_endpoint`) | Geospatial Verify | `masterdb.ingest.write@v1` (proposed) |
| 35 | `POST` | `/geospatial/vector-basemap/verify` | `main.py:4277` (`verify_vector_basemap_endpoint`) | Geospatial Verify | `masterdb.ingest.write@v1` (proposed) |

---

## 2. Production & Consumer Compatibility Findings

- **RS256 Production Restriction Impact:** PR #25 blocks legacy RS256 tokens carrying `ADMIN_ROLES | OPERATOR_ROLES` (including `FOREST_OFFICER` and mixed-case variants) in production. Any automated consumer or operator script calling the 35 routes above using legacy RS256 privileged tokens **will be rejected (`401`)** once PR #25 is deployed.
- **Confirmed Caller Dependencies:** `bhiv-cmo-agent-v111` (`MasterDBPersistenceAdapter`) targets `/pravah/*` and capability/registry endpoints. Production operator/ingestion callers must either use authorized human operator identities (non-service) or migrate to explicit, least-privilege, per-domain Sarathi v1.5 policies (never granting wildcard scopes or `ADMIN_ROLES`/`OPERATOR_ROLES` to Sarathi service callers).
- **Governance:** Zero unconfirmed policies were activated; all 8 unconfirmed policies remain `confirmed: False`.
