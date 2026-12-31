"""Build a national rural village/Gram Panchayat GIS CSV from NWDP GeoJSON ZIPs."""

from __future__ import annotations

import argparse
import csv
import io
import os
import tempfile
import time
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin

import geopandas as gpd


SOURCE_PAGE = "https://nwdp.nwic.gov.in/dataset/village-boundary"
HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "final_data" / "nwdp_rural_village_gp_boundaries_india.csv"
TEMP_OUTPUT = OUTPUT.with_suffix(".csv.partial")
CHUNK_BYTES = 8 * 1024 * 1024
FIELDS = [
    "state_name", "state_lgd_code", "district_name", "district_lgd_code",
    "subdistrict_name", "subdistrict_lgd_code", "block_name", "block_lgd_code",
    "village_name", "village_lgd_code", "gram_panchayat_name", "gram_panchayat_code",
    "urban_rural_status", "total_households", "total_population", "male_population",
    "female_population", "average_household_size", "geographical_area",
    "centroid_latitude", "centroid_longitude", "geometry_wkt", "geometry_crs",
    "source_dataset_name", "source_agency", "source_url", "source_component_count",
]


class GeoJsonDownloads(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        if "/download/" in href.lower() and "geojson" in href.lower() and href.lower().endswith(".zip"):
            self.urls.append(href)


def clean(value: object) -> str:
    if value is None:
        return ""
    try:
        if value != value:
            return ""
    except Exception:
        pass
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).replace("\r", " ").replace("\n", " ").split())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--page", default=SOURCE_PAGE)
    options = parser.parse_args()
    request = urllib.request.Request(options.page, headers={"User-Agent": "Mozilla/5.0 (compatible; NWDP-village-export/1.0)"})
    with urllib.request.urlopen(request, timeout=90) as response:
        page_html = response.read().decode("utf-8", errors="replace")
    links = GeoJsonDownloads()
    links.feed(page_html)
    urls = list(dict.fromkeys(quote(urljoin(options.page, href), safe=":/%") for href in links.urls))
    if not urls:
        raise RuntimeError("No NWDP GeoJSON ZIP downloads found on dataset page")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with TEMP_OUTPUT.open("w", newline="", encoding="utf-8-sig") as target:
        writer = csv.DictWriter(target, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for index, url in enumerate(urls, 1):
            print(f"[{index}/{len(urls)}] {url}", flush=True)
            data = download(url)
            with zipfile.ZipFile(io.BytesIO(data)) as archive, tempfile.TemporaryDirectory() as folder:
                archive.extractall(folder)
                source_files = [p for p in Path(folder).rglob("*") if p.suffix.lower() in (".geojson", ".json")]
                for source_file in source_files:
                    frame = gpd.read_file(source_file)
                    if frame.crs is None:
                        raise RuntimeError(f"Missing source CRS in {source_file.name}")
                    frame = frame.to_crs("EPSG:4326")
                    columns = {str(column).strip().lower(): column for column in frame.columns if column != frame.geometry.name}

                    def col(*names: str) -> str | None:
                        return next((columns[name] for name in names if name in columns), None)

                    rural_col = col("total_urban_rural", "urban_rural", "vill_cat")
                    if rural_col:
                        frame = frame[frame[rural_col].map(clean).str.upper().eq("RURAL")].copy()
                    else:
                        continue
                    if frame.empty:
                        continue
                    village_code_col = col("vlcode", "village_lgd_code", "village_code")
                    state_col = col("state_name", "state")
                    frame["__key"] = [
                        f"{clean(row.get(state_col))}|{clean(row.get(village_code_col))}" if village_code_col and clean(row.get(village_code_col)) else f"row:{i}"
                        for i, (_, row) in enumerate(frame.iterrows())
                    ]
                    frame["__component_count"] = frame.groupby("__key")["__key"].transform("size")
                    frame = frame.dissolve(by="__key", as_index=False, aggfunc="first")
                    centroids = frame.geometry.to_crs("EPSG:6933").centroid.to_crs("EPSG:4326")

                    mappings = {
                        "state_name": ("state_name",), "state_lgd_code": ("stcode", "state_lgd_code"),
                        "district_name": ("district",), "district_lgd_code": ("dtcode", "district_lgd_code"),
                        "subdistrict_name": ("subdistric", "subdistrict", "sub_dist"),
                        "subdistrict_lgd_code": ("sdcode", "subdistrict_lgd_code"),
                        "block_name": ("block",), "block_lgd_code": ("bkcode", "block_code"),
                        "village_name": ("village", "vill_name"), "village_lgd_code": ("vlcode", "village_lgd_code", "village_code"),
                        "gram_panchayat_name": ("gram_panchayat_name",), "gram_panchayat_code": ("gram_panchayat_code", "gram_panchayat_lgd_code"),
                        "urban_rural_status": ("total_urban_rural", "urban_rural", "vill_cat"),
                        "total_households": ("total_households",), "total_population": ("total_population_village", "total_population"),
                        "male_population": ("total_male_population_village", "male_population"),
                        "female_population": ("total_female_population_village", "female_population"),
                        "average_household_size": ("avg_household",), "geographical_area": ("total_geographical_area",),
                        "source_dataset_name": ("ds_name",), "source_agency": ("src_agency",),
                    }
                    for i, (_, row) in enumerate(frame.iterrows()):
                        out = {}
                        for output_name, source_names in mappings.items():
                            source_column = col(*source_names)
                            out[output_name] = clean(row.get(source_column)) if source_column else ""
                        out.update({
                            "urban_rural_status": "RURAL",
                            "centroid_latitude": round(float(centroids.iloc[i].y), 7),
                            "centroid_longitude": round(float(centroids.iloc[i].x), 7),
                            "geometry_wkt": row.geometry.wkt,
                            "geometry_crs": "EPSG:4326",
                            "source_url": url,
                            "source_component_count": int(row["__component_count"]),
                        })
                        writer.writerow(out)
                        total += 1
            print(f"  cumulative rural village/GP features: {total}", flush=True)
    os.replace(TEMP_OUTPUT, OUTPUT)
    print(f"Saved {total} features from {len(urls)} GeoJSON archives to {OUTPUT}")


def download(url: str) -> bytes:
    headers = {"User-Agent": "Mozilla/5.0 (compatible; NWDP-village-export/1.0)"}
    head = urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"})
    with urllib.request.urlopen(head, timeout=60) as response:
        content_range = response.headers.get("Content-Range", "")
        if response.status != 206 or "/" not in content_range:
            raise RuntimeError(f"NWDP server did not honor Range requests for {url}")
        total_size = int(content_range.rsplit("/", 1)[1])
    result = bytearray()
    for start in range(0, total_size, CHUNK_BYTES):
        end = min(start + CHUNK_BYTES - 1, total_size - 1)
        for attempt in range(1, 6):
            request = urllib.request.Request(url, headers={**headers, "Range": f"bytes={start}-{end}"})
            try:
                with urllib.request.urlopen(request, timeout=180) as response:
                    block = response.read()
                expected = end - start + 1
                if response.status != 206 or len(block) != expected:
                    raise IOError(f"Expected {expected} bytes, received {len(block)}")
                result.extend(block)
                break
            except Exception as exc:
                if attempt == 5:
                    raise RuntimeError(f"Failed range {start}-{end} for {url}") from exc
                print(f"  retry range {start}-{end} {attempt}/5 ({type(exc).__name__})", flush=True)
                time.sleep(attempt)
        print(f"  downloaded {min(end + 1, total_size)}/{total_size} bytes", flush=True)
    return bytes(result)


if __name__ == "__main__":
    main()
