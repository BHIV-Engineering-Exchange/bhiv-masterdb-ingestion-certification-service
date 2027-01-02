"""MasterDB-controlled Sarathi caller authorization registry & Policy Reference Matrix."""
from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from auth.models import find_privileged_roles


# Proposed Policy Reference Matrix (awaiting final Hemanth caller confirmation for live rollout).
POLICY_OPERATION_MAP: Dict[str, Dict[str, object]] = {
    "masterdb.vajra.read@v1": {"operation": "vajra:read", "is_write": False, "confirmed": False},
    "masterdb.vajra.write@v1": {"operation": "vajra:write", "is_write": True, "confirmed": False},
    "masterdb.vajra.audit.read@v1": {"operation": "vajra:audit:read", "is_write": False, "confirmed": False},
    "masterdb.vajra.audit.write@v1": {"operation": "vajra:audit:write", "is_write": True, "confirmed": False},
    "masterdb.vajra.permissions.read@v1": {
        "operation": "vajra:permissions:read", "is_write": False, "confirmed": False
    },
    "masterdb.vajra.permissions.write@v1": {
        "operation": "vajra:permissions:write", "is_write": True, "confirmed": False
    },
    "masterdb.tantra.access.request@v1": {
        "operation": "tantra:access:request", "is_write": True, "confirmed": False
    },
    "masterdb.tantra.retrieve@v1": {"operation": "tantra:retrieve", "is_write": False, "confirmed": False},
    "masterdb.capabilities.read@v1": {"operation": "capabilities:read", "is_write": False, "confirmed": False},
    "masterdb.read@v1": {"operation": "masterdb:read", "is_write": False, "confirmed": True},
    # Proposed CMO & Pravah policies (awaiting MasterDB & Sarathi owner confirmation before production activation).
    "masterdb.cmo.workflows.read@v1": {"operation": "cmo:workflows:read", "is_write": False, "confirmed": False},
    "masterdb.cmo.workflows.write@v1": {"operation": "cmo:workflows:write", "is_write": True, "confirmed": False},
    "masterdb.pravah.events.write@v1": {"operation": "pravah:events:write", "is_write": True, "confirmed": False},
    "masterdb.pravah.ledger.read@v1": {"operation": "pravah:ledger:read", "is_write": False, "confirmed": False},
}


class SarathiAuthorizationError(Exception):
    """Raised when a Sarathi caller or policy reference is not authorized at MasterDB."""


def _validate_caller_policy(caller: "SarathiCallerPolicy") -> None:
    disallowed = find_privileged_roles(caller.roles, include_rs256_extras=True)
    if disallowed:
        raise SarathiAuthorizationError(
            f"Sarathi caller '{caller.evaluator_id}' holds disallowed privileged role(s): {sorted(disallowed)}."
        )
    for scope in (caller.scopes or []):
        if isinstance(scope, str) and "*" in scope:
            raise SarathiAuthorizationError(
                f"Sarathi caller '{caller.evaluator_id}' holds disallowed wildcard scope: '{scope}'."
            )


class SarathiCallerPolicy(BaseModel):
    evaluator_id: str = Field(..., min_length=1)
    enabled: bool = True
    roles: List[str] = Field(default_factory=list)
    scopes: List[str] = Field(default_factory=list)
    entitlements: List[str] = Field(default_factory=list)
    allowed_policies: List[str] = Field(default_factory=list)
    allowed_operations: List[str] = Field(default_factory=list)
    allowed_topics: List[str] = Field(default_factory=list)
    allowed_entity_types: List[str] = Field(default_factory=list)


class SarathiCallerRegistry:
    """Fail-closed authorization registry keyed by `sarathi:evaluator_id`."""

    def __init__(
        self,
        callers: Optional[Dict[str, SarathiCallerPolicy]] = None,
        *,
        allow_unconfirmed_policies: bool = False,
    ) -> None:
        self._callers: Dict[str, SarathiCallerPolicy] = callers or {}
        self._allow_unconfirmed_policies = allow_unconfirmed_policies

    @classmethod
    def from_env(cls) -> "SarathiCallerRegistry":
        raw = (os.environ.get("AUTH_SARATHI_CALLERS_JSON") or "").strip()
        if not raw:
            path = (os.environ.get("AUTH_SARATHI_CALLERS_PATH") or "").strip()
            if path:
                if not os.path.exists(path):
                    raise ValueError(f"AUTH_SARATHI_CALLERS_PATH file does not exist: {path}")
                with open(path, "r", encoding="utf-8") as fh:
                    raw = fh.read().strip()
        if not raw:
            return cls({})
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in AUTH_SARATHI_CALLERS_JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("AUTH_SARATHI_CALLERS_JSON must be a JSON object keyed by evaluator_id.")

        parsed: Dict[str, SarathiCallerPolicy] = {}
        for eval_id, cfg in data.items():
            if not isinstance(cfg, dict):
                raise ValueError(f"Caller entry for '{eval_id}' must be a JSON object.")
            entry = dict(cfg)
            entry.setdefault("evaluator_id", str(eval_id))
            policy_obj = SarathiCallerPolicy(**entry)
            try:
                _validate_caller_policy(policy_obj)
            except SarathiAuthorizationError as exc:
                raise ValueError(str(exc)) from exc
            parsed[str(eval_id)] = policy_obj
        from services.vajra.schema import is_production_env
        allow_unconfirmed = (
            not is_production_env()
            and os.environ.get("AUTH_SARATHI_ALLOW_UNCONFIRMED_POLICIES", "false").strip().lower() in ("true", "1", "yes")
        )
        return cls(parsed, allow_unconfirmed_policies=allow_unconfirmed)

    def get_caller(self, evaluator_id: str) -> Optional[SarathiCallerPolicy]:
        return self._callers.get(evaluator_id)

    def authorize_caller(
        self,
        evaluator_id: str,
        policy_reference: Optional[str],
        required_policy: Optional[str] = None,
        required_operation: Optional[str] = None,
    ) -> SarathiCallerPolicy:
        if not evaluator_id or not isinstance(evaluator_id, str) or not evaluator_id.strip():
            raise SarathiAuthorizationError("Token is missing required sarathi:evaluator_id.")
        caller = self._callers.get(evaluator_id.strip())
        if caller is None or not caller.enabled:
            raise SarathiAuthorizationError(f"Sarathi caller '{evaluator_id}' is not registered or is disabled.")

        if not policy_reference or not isinstance(policy_reference, str) or not policy_reference.strip():
            raise SarathiAuthorizationError("Token is missing required sarathi:policy_reference.")
        policy = policy_reference.strip()

        if policy not in caller.allowed_policies:
            raise SarathiAuthorizationError(
                f"Policy reference '{policy}' is not permitted for caller '{caller.evaluator_id}'."
            )
        policy_meta = POLICY_OPERATION_MAP.get(policy)
        if policy_meta is None:
            raise SarathiAuthorizationError(
                f"Policy reference '{policy}' is not in the approved Policy Reference Matrix."
            )
        if not self._allow_unconfirmed_policies and not bool(policy_meta.get("confirmed", False)):
            raise SarathiAuthorizationError(
                f"Policy reference '{policy}' is unconfirmed and disabled until approved."
            )
        if required_policy and policy != required_policy:
            raise SarathiAuthorizationError(
                f"Operation requires policy '{required_policy}', got '{policy}'."
            )
        if required_operation and required_operation not in caller.allowed_operations:
            raise SarathiAuthorizationError(
                f"Operation '{required_operation}' is not permitted for caller '{caller.evaluator_id}'."
            )
        _validate_caller_policy(caller)
        return caller
