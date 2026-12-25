"""Automated tests for scripts/build_production_env.py (deploy-production.yml DB env builder)."""
from __future__ import annotations

import collections
from pathlib import Path
import urllib.parse

import pytest

from scripts.build_production_env import build_and_validate_env

BASE_ENV = "\n".join([
    "ENVIRONMENT=production",
    "JWT_ALGORITHM=RS256",
    "AUTH_JWT_SECRET=test-secret-value",
    "AUTH_ISSUER=tantra-sarathi",
    "AUTH_JWT_AUDIENCE=masterdb",
    "AUTH_JWT_PUBLIC_KEY=test-pub-key",
    "MDU_BASE_URL=https://parakosha.blackholeinfiverse.com",
    "AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA",
])


def _keys(rendered: str) -> list[str]:
    return [
        line.split("=", 1)[0].strip()
        for line in rendered.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def test_deduplicates_matching_managed_db_keys_and_url_encodes_special_chars(tmp_path: Path) -> None:
    special_pw = "p@ss:w/ord?#%20&!"
    encoded_pw = urllib.parse.quote(special_pw, safe="")
    env_with_dups = "\n".join([
        BASE_ENV,
        "POSTGRES_DB=masterdb",
        "POSTGRES_USER=masterdb",
        f"POSTGRES_PASSWORD={special_pw}",
        f"MASTERDB_DATABASE_URL=postgresql://masterdb:{encoded_pw}@postgres:5432/masterdb",
    ])
    out = tmp_path / ".env"
    rendered = build_and_validate_env(env_with_dups, special_pw, output_path=out)
    counts = collections.Counter(_keys(rendered))
    for k in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "MASTERDB_DATABASE_URL"):
        assert counts[k] == 1
    assert f"MASTERDB_DATABASE_URL=postgresql://masterdb:{encoded_pw}@postgres:5432/masterdb" in rendered
    assert out.exists()


def test_rejects_missing_secrets_and_required_auth_vars() -> None:
    with pytest.raises(ValueError, match="MASTERDB_ENV_FILE is empty"):
        build_and_validate_env("", "pw")
    with pytest.raises(ValueError, match="POSTGRES_PASSWORD secret is empty"):
        build_and_validate_env(BASE_ENV, "")
    with pytest.raises(ValueError, match="AUTH_JWT_SECRET is missing"):
        build_and_validate_env(BASE_ENV.replace("AUTH_JWT_SECRET=test-secret-value", ""), "pw")


def test_rejects_duplicate_non_db_keys() -> None:
    dup_env = BASE_ENV + "\nMDU_BASE_URL=https://parakosha.blackholeinfiverse.com\n"
    with pytest.raises(ValueError, match="Duplicate definition for 'MDU_BASE_URL'"):
        build_and_validate_env(dup_env, "pw")


def test_rejects_conflicting_database_url_and_password_mismatch() -> None:
    external_env = BASE_ENV + "\nMASTERDB_DATABASE_URL=postgresql://u:pw@dpg-external/masterdb_db\n"
    with pytest.raises(ValueError, match="expected internal postgres:5432/masterdb"):
        build_and_validate_env(external_env, "pw")

    wrong_pw_env = BASE_ENV + "\nPOSTGRES_PASSWORD=different_pw\n"
    with pytest.raises(ValueError, match="Conflicting POSTGRES_PASSWORD"):
        build_and_validate_env(wrong_pw_env, "pw")

    wrong_url_pw = BASE_ENV + "\nMASTERDB_DATABASE_URL=postgresql://masterdb:other@postgres:5432/masterdb\n"
    with pytest.raises(ValueError, match="Conflicting credentials"):
        build_and_validate_env(wrong_url_pw, "pw")
