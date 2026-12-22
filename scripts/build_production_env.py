"""Build and validate a deduplicated MasterDB production .env file.

Guarantees:
- Exactly one definition each of POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD,
  and MASTERDB_DATABASE_URL (internal postgres:5432/masterdb).
- Proper URL encoding of POSTGRES_PASSWORD special characters.
- Fails closed on duplicate unrelated keys, conflicting DB keys/credentials,
  missing required secrets/auth variables, or non-internal DB targets.
- Never prints secret values or connection strings.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import urllib.parse

DB_DB = "masterdb"
DB_USER = "masterdb"
DB_HOST = "postgres"
DB_PORT = 5432
MANAGED_DB_KEYS = {"POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "MASTERDB_DATABASE_URL"}


def build_and_validate_env(
    masterdb_env_file_content: str,
    postgres_password: str,
    output_path: Path | None = None,
) -> str:
    if not masterdb_env_file_content or not masterdb_env_file_content.strip():
        raise ValueError("MASTERDB_ENV_FILE is empty.")
    if not postgres_password:
        raise ValueError("POSTGRES_PASSWORD secret is empty.")

    expected_url = (
        f"postgresql://{DB_USER}:{urllib.parse.quote(postgres_password, safe='')}@{DB_HOST}:{DB_PORT}/{DB_DB}"
    )

    kept_lines: list[str] = []
    seen_non_db: dict[str, str] = {}
    seen_db: dict[str, list[str]] = {k: [] for k in MANAGED_DB_KEYS}

    for line_no, line in enumerate(masterdb_env_file_content.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            kept_lines.append(line)
            continue
        if "=" not in stripped:
            raise ValueError(f"Invalid .env syntax at line {line_no}: missing '='.")
        key, raw_val = stripped.split("=", 1)
        key = key.strip()
        val = raw_val.strip().strip('"').strip("'")

        if key in MANAGED_DB_KEYS:
            seen_db[key].append(val)
            # Strip existing managed DB lines; emit canonical single definitions below.
            continue

        if key in seen_non_db:
            if seen_non_db[key] != val:
                raise ValueError(f"Conflicting duplicate definition for '{key}' at line {line_no}.")
            # Identical duplicate non-DB key is rejected to keep config strictly deduplicated.
            raise ValueError(f"Duplicate definition for '{key}' at line {line_no}.")
        seen_non_db[key] = val
        kept_lines.append(line)

    # Validate any pre-existing managed DB keys for ambiguity/conflicts (never log values).
    if any(v != DB_DB for v in seen_db["POSTGRES_DB"]):
        raise ValueError("Conflicting POSTGRES_DB value in MASTERDB_ENV_FILE; expected 'masterdb'.")
    if any(v != DB_USER for v in seen_db["POSTGRES_USER"]):
        raise ValueError("Conflicting POSTGRES_USER value in MASTERDB_ENV_FILE; expected 'masterdb'.")
    if any(v != postgres_password for v in seen_db["POSTGRES_PASSWORD"]):
        raise ValueError("Conflicting POSTGRES_PASSWORD between MASTERDB_ENV_FILE and secret.")
    for existing_url in seen_db["MASTERDB_DATABASE_URL"]:
        parsed = urllib.parse.urlparse(existing_url)
        if (
            parsed.scheme not in ("postgresql", "postgres")
            or parsed.hostname != DB_HOST
            or (parsed.port or DB_PORT) != DB_PORT
            or parsed.path.lstrip("/") != DB_DB
        ):
            raise ValueError(
                "Conflicting MASTERDB_DATABASE_URL target in MASTERDB_ENV_FILE; expected internal postgres:5432/masterdb."
            )
        decoded_user = urllib.parse.unquote(parsed.username or "")
        decoded_pass = urllib.parse.unquote(parsed.password or "")
        if decoded_user != DB_USER or decoded_pass != postgres_password:
            raise ValueError("Conflicting credentials in MASTERDB_DATABASE_URL vs. POSTGRES_* secrets.")

    # Validate required production auth configuration.
    errors: list[str] = []
    for req_key in ("ENVIRONMENT", "JWT_ALGORITHM", "AUTH_JWT_SECRET", "AUTH_ISSUER", "AUTH_JWT_AUDIENCE"):
        if not seen_non_db.get(req_key):
            errors.append(f"{req_key} is missing")
    if seen_non_db.get("ENVIRONMENT", "").lower() != "production":
        errors.append("ENVIRONMENT must be production")
    algs = {a.strip().upper() for a in seen_non_db.get("JWT_ALGORITHM", "").split(",") if a.strip()}
    if not algs or not algs.issubset({"RS256", "EDDSA"}):
        errors.append("JWT_ALGORITHM must be RS256, EdDSA, or RS256,EdDSA")
    if "RS256" in algs and not (
        seen_non_db.get("AUTH_JWT_PUBLIC_KEY") or seen_non_db.get("AUTH_JWT_PUBLIC_KEY_PATH")
    ):
        errors.append("RS256 public key configuration is missing")
    if "EDDSA" in algs and not (
        seen_non_db.get("AUTH_SARATHI_PINNED_KEYS") or seen_non_db.get("AUTH_SARATHI_PINNED_KEYS_PATH")
    ):
        errors.append("Sarathi EdDSA pinned key configuration is missing")
    if errors:
        raise ValueError("; ".join(errors))

    while kept_lines and not kept_lines[-1].strip():
        kept_lines.pop()

    final_lines = kept_lines + [
        "",
        f"POSTGRES_DB={DB_DB}",
        f"POSTGRES_USER={DB_USER}",
        f"POSTGRES_PASSWORD={postgres_password}",
        f"MASTERDB_DATABASE_URL={expected_url}",
    ]
    rendered = "\n".join(final_lines) + "\n"

    if output_path is not None:
        output_path.write_text(rendered, encoding="utf-8")
        try:
            os.chmod(output_path, 0o600)
        except OSError:
            pass
    return rendered


def main() -> int:
    env_content = os.environ.get("MASTERDB_ENV_FILE", "")
    pg_password = os.environ.get("POSTGRES_PASSWORD", "")
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".env")
    try:
        build_and_validate_env(env_content, pg_password, output_path=out)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print("Production .env built, deduplicated, and validated successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
