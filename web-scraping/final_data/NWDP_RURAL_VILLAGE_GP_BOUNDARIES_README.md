# NWDP rural village and Gram Panchayat GIS export

**Output:** `nwdp_rural_village_gp_boundaries_india.csv`

**Source:** [NWDP — Village Boundary](https://nwdp.nwic.gov.in/dataset/village-boundary)
**Source metadata update:** 2 May 2025

## Coverage

The export contains **641,421 rural village polygon features** from all **36 state/UT GeoJSON archives** linked on NWDP. It filters `total_urban_rural` to Rural, transforms the source geometry to EPSG:4326, and dissolves repeated village LGD codes into one feature per state/code. `source_component_count` records how many source features were combined.

NWDP includes Gram Panchayat attributes, but they are incomplete: GP name is populated on **404,860** village rows (63.1%) and GP code on **181,417** rows (28.3%), representing 6,705 distinct state/code pairs. The source names the attribute `gram_panchayat_code`; the export does not assume that every value is an LGD code. Blank GP values stay blank. The CSV contains village polygons with GP attributes; it does not contain a complete authoritative set of GP boundary polygons. A GP overlay can be styled or dissolved from rows with a GP code, with the understanding that unassigned villages are absent from those groups.

## GIS use

`geometry_wkt` stores Polygon/MultiPolygon geometry in **EPSG:4326**. `centroid_latitude` and `centroid_longitude` are WGS84 label/search points. Load the CSV in QGIS as a delimited text layer, choose **WKT** geometry and **EPSG:4326**, then style by `gram_panchayat_lgd_code` or `gram_panchayat_name`. Filter out blank GP codes when rendering GP groups; the remaining village features still provide complete rural village coverage.

The file is about 1.45 GB because it includes every village polygon as WKT text. For repeated map rendering, import it into a GeoPackage or spatial database.

## Main fields

- `state_name`, `state_lgd_code`, `district_name`, `district_lgd_code`, `subdistrict_name`, `subdistrict_lgd_code`, `block_name`, `block_lgd_code`
- `village_name`, `village_lgd_code`, `gram_panchayat_name`, `gram_panchayat_code`
- `urban_rural_status`, `total_households`, `total_population`, `male_population`, `female_population`, `average_household_size`, `geographical_area`
- `centroid_latitude`, `centroid_longitude`, `geometry_wkt`, `geometry_crs`
- `source_dataset_name`, `source_agency`, `source_url`, `source_component_count`

## Rebuild

Run `python web-scraping/build_nwdp_rural_village_gp_csv.py`. The builder discovers GeoJSON ZIP links from the NWDP page, downloads and extracts each archive, retains rural rows, normalizes fields, and writes the national CSV. It requires `geopandas` and `shapely`.
