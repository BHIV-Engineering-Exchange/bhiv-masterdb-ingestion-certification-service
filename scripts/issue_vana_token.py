#!/usr/bin/env python3
"""
scripts/issue_vana_token.py — Administrative CLI for issuing scoped VANA Bearer Tokens.

Generates a secure, least-privilege, read-only JWT token for VANA Catalog Access.
Requires authoritative signing keys/secrets from environment variables or secure key files.
Never hardcodes secrets and never logs the issued token in application log streams.

Usage:
  # In production (RS256 with private key):
  python scripts/issue_vana_token.py --private-key-path /secrets/masterdb_rs256.key --actor vana-service --expiry-minutes 1440

  # In staging/dev (HS256 with environment secret):
  python scripts/issue_vana_token.py --actor vana-service --expiry-minutes 60
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
import sys
import uuid

import jwt


def issue_token(
    actor: str,
    scope: str = "masterdb:capabilities:read",
    roles: str = "vana-service",
    expiry_minutes: int = 60,
    issuer: str = "masterdb",
    audience: str = "masterdb",
    private_key_path: str = None,
    secret_key: str = None,
    algorithm: str = None,
) -> str:
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=expiry_minutes)
    token_jti = uuid.uuid4().hex

    parsed_scopes = [s.strip() for s in scope.split(",") if s.strip()]
    parsed_roles = [r.strip() for r in roles.split(",") if r.strip()]

    payload = {
        "sub": str(actor).strip(),
        "roles": parsed_roles,
        "scopes": parsed_scopes,
        "iss": issuer,
        "aud": audience,
        "exp": expires_at,
        "iat": now,
        "nbf": now - timedelta(seconds=2),
        "jti": token_jti,
    }

    env_mode = (
        os.environ.get("ENVIRONMENT")
        or os.environ.get("APP_ENV")
        or os.environ.get("MASTERDB_ENV")
        or ""
    ).strip().lower()
    is_production = env_mode in ("production", "prod")

    # Determine algorithm and signing key
    if private_key_path or is_production or algorithm == "RS256":
        key_path = private_key_path or os.environ.get("AUTH_JWT_PRIVATE_KEY_PATH")
        pem_key = None
        if key_path and os.path.exists(key_path):
            with open(key_path, "r", encoding="utf-8") as fh:
                pem_key = fh.read()
        elif os.environ.get("AUTH_JWT_PRIVATE_KEY"):
            pem_key = os.environ.get("AUTH_JWT_PRIVATE_KEY").replace("\\n", "\n")

        if not pem_key:
            raise RuntimeError(
                "RS256 signing requires an authoritative private key. "
                "Specify --private-key-path or configure AUTH_JWT_PRIVATE_KEY_PATH / AUTH_JWT_PRIVATE_KEY."
            )
        token = jwt.encode(payload, pem_key, algorithm="RS256")
    else:
        # Development / Staging fallback (HS256)
        secret = secret_key or os.environ.get("AUTH_JWT_SECRET") or os.environ.get("JWT_SECRET")
        if not secret:
            raise RuntimeError(
                "HS256 signing requires AUTH_JWT_SECRET or --secret. "
                "Refusing to generate token without configured secret."
            )
        token = jwt.encode(payload, secret, algorithm="HS256")

    return token, token_jti, expires_at.isoformat()


def main():
    parser = argparse.ArgumentParser(description="Issue scoped Bearer token for VANA Catalog Access")
    parser.add_argument("--actor", default="vana-service", help="VANA service identity (default: vana-service)")
    parser.add_argument(
        "--scope",
        default="masterdb:capabilities:read",
        help="Comma-separated scopes (default: masterdb:capabilities:read)",
    )
    parser.add_argument(
        "--roles",
        default="vana-service",
        help="Comma-separated roles (default: vana-service)",
    )
    parser.add_argument(
        "--expiry-minutes",
        type=int,
        default=60,
        help="Token lifetime in minutes (default: 60)",
    )
    parser.add_argument("--issuer", default="masterdb", help="Token issuer (default: masterdb)")
    parser.add_argument("--audience", default="masterdb", help="Token audience (default: masterdb)")
    parser.add_argument("--private-key-path", default=None, help="Path to RS256 private key PEM file")
    parser.add_argument("--secret", default=None, help="Secret for HS256 (non-production only)")
    parser.add_argument("--algorithm", default=None, choices=["RS256", "HS256"], help="JWT signing algorithm")
    parser.add_argument("--out", default=None, help="Optional output file to write token to securely")

    args = parser.parse_args()

    try:
        token, jti, exp = issue_token(
            actor=args.actor,
            scope=args.scope,
            roles=args.roles,
            expiry_minutes=args.expiry_minutes,
            issuer=args.issuer,
            audience=args.audience,
            private_key_path=args.private_key_path,
            secret_key=args.secret,
            algorithm=args.algorithm,
        )

        output_metadata = {
            "actor": args.actor,
            "scopes": [s.strip() for s in args.scope.split(",") if s.strip()],
            "jti": jti,
            "expires_at": exp,
            "token_type": "Bearer",
        }

        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(token.strip())
            print(f"Token successfully generated and saved to {args.out}")
            print(f"Metadata: {json.dumps(output_metadata, indent=2)}")
        else:
            print("--- TOKEN METADATA ---")
            print(json.dumps(output_metadata, indent=2))
            print("--- TOKEN (BEARER) ---")
            print(token)
    except Exception as exc:
        print(f"Error issuing token: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
