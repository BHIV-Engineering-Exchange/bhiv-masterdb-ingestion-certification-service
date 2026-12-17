from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$")


def _validate_safe_segment(value: str, label: str = "identifier") -> str:
    """Validate that an artifact key or path segment is safe and cannot traverse directories."""
    if not isinstance(value, str):
        raise ValueError(f"Invalid {label}: must be a string.")
    cleaned = value.strip()
    if (
        not cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or ":" in cleaned
        or "\x00" in cleaned
        or not _SAFE_SEGMENT_RE.match(cleaned)
    ):
        raise ValueError(f"Invalid {label}: unsafe characters or path traversal pattern.")
    return cleaned


class ArtifactStore:
    def __init__(self, reports_dir: str = "reports") -> None:
        self.reports_dir = Path(reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self._base_resolved = self.reports_dir.resolve()

    def _resolve_contained_path(self, *segments: str) -> Path:
        """Resolve a path strictly inside self.reports_dir, blocking traversal and symlinks."""
        candidate = self.reports_dir
        for seg in segments:
            candidate = candidate / seg
            if candidate.is_symlink():
                raise ValueError("Unsafe symlink detected in ArtifactStore path.")
        resolved = candidate.resolve(strict=False)
        base = self.reports_dir.resolve()
        try:
            resolved.relative_to(base)
        except ValueError as exc:
            raise ValueError("Path escapes ArtifactStore root directory.") from exc
        if resolved == base:
            raise ValueError("Resolved path must target a file inside ArtifactStore.")
        return resolved

    def ping(self) -> bool:
        """Verifies the storage directory is accessible and writable."""
        if not self.reports_dir.exists():
            self.reports_dir.mkdir(parents=True, exist_ok=True)
        probe_path = self.reports_dir / ".probe_check"
        probe_path.write_text("ok", encoding="utf-8")
        probe_path.unlink()
        return True

    def report_path(self, dataset_id: str) -> Path:
        safe_id = _validate_safe_segment(dataset_id, "dataset_id")
        return self._resolve_contained_path(f"{safe_id}.json")

    def save(self, dataset_id: str, report: Dict[str, Any]) -> Dict[str, Any]:
        path = self.report_path(dataset_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=4)
        return report

    def create_if_absent(self, dataset_id: str, report: Dict[str, Any]) -> bool:
        """Atomically create a new artifact only if it does not already exist."""
        path = self.report_path(dataset_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(report, indent=4)
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        return True

    def load(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        path = self.report_path(dataset_id)
        if not path.exists():
            return None
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def delete(self, dataset_id: str) -> bool:
        """Returns True if a record existed and was removed, False if there
        was nothing to delete. Added so callers (bcaes_registry/store.py)
        don't reach into Path.unlink() directly — that coupled them to this
        being file-backed, which stopped being true once SqlArtifactStore
        (services/sql_artifact_store.py) existed as an alternative backend."""
        path = self.report_path(dataset_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def list_all(self, exclude_prefixes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """
        Load every record in this store. Used by discovery/query surfaces
        that need to scan-and-filter rather than point-lookup by key.

        `exclude_prefixes` skips convenience index keys (e.g. a secondary
        "by-package-*" index) so callers don't double-count a record stored
        under two keys.

        Deterministic ordering: results are sorted by filename so repeated
        calls against the same on-disk state always return the same order,
        which matters for replayable discovery responses.
        """
        exclude_prefixes = exclude_prefixes or []
        records: List[Dict[str, Any]] = []
        for path in sorted(self.reports_dir.glob("*.json")):
            key = path.stem
            if any(key.startswith(prefix) for prefix in exclude_prefixes):
                continue
            if not path.exists():
                continue
            try:
                with path.open("r", encoding="utf-8") as handle:
                    records.append(json.load(handle))
            except (FileNotFoundError, json.JSONDecodeError):
                continue
        return records

    def persist_target_dataset(
        self,
        target_database: str,
        dataset_id: str,
        source_format: str,
        records: List[Dict[str, Any]],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Persist target dataset records into the file store."""
        safe_db = _validate_safe_segment(target_database, "target_database")
        safe_ds = _validate_safe_segment(dataset_id, "dataset_id")
        target_dir = self._resolve_contained_path("target_data", safe_db)
        target_dir.mkdir(parents=True, exist_ok=True)
        dataset_file = self._resolve_contained_path("target_data", safe_db, f"{safe_ds}.json")
        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "target_database": target_database,
            "dataset_id": dataset_id,
            "record_count": len(records),
            "source_format": source_format,
            "status": "PERSISTED",
            "metadata": metadata or {},
            "records": records,
            "created_at": now,
            "updated_at": now,
        }
        with dataset_file.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

        return {
            "target_database": target_database,
            "dataset_id": dataset_id,
            "record_count": len(records),
            "status": "PERSISTED",
            "target_reference": f"{target_database}/{dataset_id}",
        }

    def get_target_dataset(self, target_database: str, dataset_id: str) -> Optional[Dict[str, Any]]:
        safe_db = _validate_safe_segment(target_database, "target_database")
        safe_ds = _validate_safe_segment(dataset_id, "dataset_id")
        dataset_file = self._resolve_contained_path("target_data", safe_db, f"{safe_ds}.json")
        if not dataset_file.exists():
            return None
        with dataset_file.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return {k: v for k, v in data.items() if k != "records"}

    def list_target_records(
        self, target_database: str, dataset_id: str, limit: int = 100, offset: int = 0
    ) -> List[Dict[str, Any]]:
        safe_db = _validate_safe_segment(target_database, "target_database")
        safe_ds = _validate_safe_segment(dataset_id, "dataset_id")
        dataset_file = self._resolve_contained_path("target_data", safe_db, f"{safe_ds}.json")
        if not dataset_file.exists():
            return []
        with dataset_file.open("r", encoding="utf-8") as f:
            data = json.load(f)
        records = data.get("records", [])
        return records[offset : offset + limit]


