"""
Backend-driven dataset availability classification helpers.

Distinguishes strictly between:
- DATA_AVAILABLE: Actual retrievable records or verified live tile/imagery streams exist.
- METADATA_ONLY: Dataset metadata/manifest exists, but actual records are not stored/available here.
- ACCESS_RESTRICTED: Caller is authenticated but not permitted to retrieve the dataset records.
- RETRIEVAL_UNAVAILABLE: Backend retrieval is blocked, pending, unverified, or upstream-unavailable.

Never fabricates previews, sample records, or availability claims from registry presence alone.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

AVAILABILITY_DATA_AVAILABLE = "DATA_AVAILABLE"
AVAILABILITY_METADATA_ONLY = "METADATA_ONLY"
AVAILABILITY_ACCESS_RESTRICTED = "ACCESS_RESTRICTED"
AVAILABILITY_RETRIEVAL_UNAVAILABLE = "RETRIEVAL_UNAVAILABLE"

AVAILABILITY_LABELS: Dict[str, str] = {
    AVAILABILITY_DATA_AVAILABLE: "Data available",
    AVAILABILITY_METADATA_ONLY: "Metadata only",
    AVAILABILITY_ACCESS_RESTRICTED: "Access restricted",
    AVAILABILITY_RETRIEVAL_UNAVAILABLE: "Retrieval unavailable",
}

_UNAVAILABLE_STATUSES = frozenset({"UNAVAILABLE", "BLOCKED", "PENDING", "UNVERIFIED", "CONFIGURED"})


def classify_live_dataset(entry: Dict[str, Any], *, is_restricted: bool = False) -> Dict[str, Any]:
    """Compute additive availability fields for a `/live-datasets` registry entry."""
    status = str(entry.get("status") or "").upper()
    data_mode = str(entry.get("data_mode") or "").upper()
    media_mode = str(entry.get("media_mode") or "").upper()
    record_count = int(entry.get("record_count") or 0)
    tiles_loaded = bool(entry.get("tiles_loaded"))
    has_data_endpoint = bool(
        entry.get("observation_endpoint")
        or entry.get("feature_endpoint")
        or entry.get("attribute_endpoint")
        or entry.get("event_endpoint")
    )
    has_manifest_only = bool(entry.get("manifest_endpoint")) and not has_data_endpoint
    is_tile_service = "TILE" in data_mode or "IMAGERY" in data_mode
    is_streamable = bool(entry.get("tile_endpoint") or entry.get("image_endpoint"))

    if is_restricted:
        availability_status = AVAILABILITY_ACCESS_RESTRICTED
    elif status in _UNAVAILABLE_STATUSES:
        # Even if a feed is currently stale/blocked, distinguish stored records from empty feeds.
        if record_count > 0 and has_data_endpoint:
            availability_status = AVAILABILITY_DATA_AVAILABLE
        elif has_manifest_only or media_mode == "EXTERNAL_LINK_METADATA_ONLY":
            availability_status = AVAILABILITY_METADATA_ONLY
        else:
            availability_status = AVAILABILITY_RETRIEVAL_UNAVAILABLE
    elif record_count > 0 and has_data_endpoint:
        availability_status = AVAILABILITY_DATA_AVAILABLE
    elif is_tile_service and (tiles_loaded or (status == "LIVE_VERIFIED" and (entry.get("image_endpoint") or entry.get("manifest_endpoint")))):
        availability_status = AVAILABILITY_DATA_AVAILABLE
    elif media_mode == "EXTERNAL_LINK_METADATA_ONLY" or has_manifest_only or record_count == 0:
        availability_status = AVAILABILITY_METADATA_ONLY
    else:
        availability_status = AVAILABILITY_RETRIEVAL_UNAVAILABLE

    can_retrieve = availability_status == AVAILABILITY_DATA_AVAILABLE and not is_restricted
    return {
        "availability_status": availability_status,
        "availability_label": AVAILABILITY_LABELS[availability_status],
        "can_preview": can_retrieve and (has_data_endpoint or is_tile_service),
        "can_query": can_retrieve and has_data_endpoint,
        "can_download": can_retrieve and has_data_endpoint,
        "can_stream": can_retrieve and is_streamable,
    }


def classify_package_availability(
    package_status: str,
    retrieval_status: Optional[str] = None,
    allowed_operations: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Compute additive availability fields for a `DatasetRetrievalService` package."""
    pkg = str(package_status or "").upper()
    ret = str(retrieval_status or "").upper()
    ops = set(allowed_operations or [])

    if pkg in ("DEPRECATED", "ARCHIVED"):
        availability_status = AVAILABILITY_RETRIEVAL_UNAVAILABLE
    elif ret in ("CERTIFIED_RETRIEVABLE", "RETRIEVABLE", "PARTIALLY_RETRIEVABLE"):
        availability_status = AVAILABILITY_DATA_AVAILABLE
    elif pkg in ("CERTIFIED", "RETRIEVAL_READY") and not ret:
        # Without fresh retrieval evidence, report metadata-only rather than claiming data availability.
        availability_status = AVAILABILITY_METADATA_ONLY
    elif ret == "NOT_RETRIEVABLE":
        availability_status = AVAILABILITY_METADATA_ONLY if ops == {"reference"} else AVAILABILITY_RETRIEVAL_UNAVAILABLE
    else:
        availability_status = AVAILABILITY_METADATA_ONLY

    return {
        "availability_status": availability_status,
        "availability_label": AVAILABILITY_LABELS[availability_status],
        "can_preview": availability_status == AVAILABILITY_DATA_AVAILABLE and ("query" in ops or not ops),
        "can_query": availability_status == AVAILABILITY_DATA_AVAILABLE and ("query" in ops or not ops),
        "can_download": availability_status == AVAILABILITY_DATA_AVAILABLE and ("export" in ops or not ops),
        "can_stream": availability_status == AVAILABILITY_DATA_AVAILABLE and ("stream" in ops or not ops),
    }
