"""Loading of RS256 and pinned Sarathi Ed25519 public keys from configuration formats."""
import base64
import binascii
import hashlib
import json
import re
from typing import Dict, Optional, Union

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa


PublicKeyInput = Union[str, rsa.RSAPublicKey]
_SARATHI_KID_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def normalize_rsa_public_key_text(value: str) -> str:
    """Strip whitespace, matching outer quotes, and escaped newlines from env key text."""
    configured = value.strip()
    if len(configured) >= 2 and configured[0] == configured[-1] and configured[0] in ('"', "'"):
        configured = configured[1:-1].strip()
    return configured.replace("\\n", "\n").strip()


def load_rsa_public_key(value: PublicKeyInput) -> rsa.RSAPublicKey:
    """Load an RSA public key from PEM or a base64 DER SubjectPublicKeyInfo value."""
    if isinstance(value, rsa.RSAPublicKey):
        key = value
    elif not isinstance(value, str) or not value.strip():
        raise ValueError("RSA public key is empty.")
    else:
        configured = normalize_rsa_public_key_text(value)
        if not configured:
            raise ValueError("RSA public key is empty.")
        try:
            key = serialization.load_pem_public_key(configured.encode("utf-8"))
        except ValueError:
            encoded_der = re.sub(r"\s+", "", configured)
            try:
                der = base64.b64decode(encoded_der, validate=True)
                key = serialization.load_der_public_key(der)
            except (ValueError, binascii.Error) as exc:
                raise ValueError(
                    "RSA public key must be PEM or a base64 DER SubjectPublicKeyInfo value."
                ) from exc

    if not isinstance(key, rsa.RSAPublicKey):
        raise ValueError("Public key must be RSA for RS256 verification.")
    if key.key_size < 2048:
        raise ValueError("RSA public key must be at least 2048 bits.")
    return key


def validate_sarathi_kid(kid: str) -> str:
    """Validate that a Sarathi key ID is a 64-character hexadecimal RFC 7638 thumbprint."""
    if not isinstance(kid, str) or not _SARATHI_KID_RE.fullmatch(kid.strip()):
        raise ValueError("Sarathi kid must be a 64-character hexadecimal RFC 7638 thumbprint.")
    return kid.strip().lower()


def load_ed25519_public_key_from_x(x_b64u: str) -> ed25519.Ed25519PublicKey:
    """Load an Ed25519 public key from a base64url-encoded 32-byte raw `x` coordinate."""
    if not isinstance(x_b64u, str) or not x_b64u.strip():
        raise ValueError("Ed25519 public key `x` value is empty.")
    cleaned = x_b64u.strip()
    padded = cleaned + ("=" * (-len(cleaned) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, binascii.Error, UnicodeEncodeError) as exc:
        raise ValueError("Ed25519 public key `x` must be valid base64url.") from exc
    if len(raw) != 32:
        raise ValueError("Ed25519 public key `x` must decode to exactly 32 bytes.")
    return ed25519.Ed25519PublicKey.from_public_bytes(raw)


def compute_rfc7638_ed25519_thumbprint(x_b64u: str) -> str:
    """Compute the 64-hex RFC 7638 JWK SHA-256 thumbprint for an Ed25519 `x` value."""
    load_ed25519_public_key_from_x(x_b64u)
    canonical = json.dumps(
        {"crv": "Ed25519", "kty": "OKP", "x": x_b64u.strip()},
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest().lower()


def parse_pinned_ed25519_keys(raw: Optional[str]) -> Dict[str, ed25519.Ed25519PublicKey]:
    """Parse pinned Sarathi Ed25519 `kid -> x` mappings from JSON or `kid=x,...` text."""
    if raw is None or not str(raw).strip():
        return {}

    text = normalize_rsa_public_key_text(str(raw))
    if not text:
        return {}

    entries: Dict[str, str] = {}
    if text.startswith("{") or text.startswith("["):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in pinned Sarathi keys: {exc}") from exc

        if isinstance(parsed, dict) and "keys" in parsed and isinstance(parsed["keys"], list):
            parsed = parsed["keys"]

        if isinstance(parsed, dict):
            for kid, x_val in parsed.items():
                norm_kid = validate_sarathi_kid(str(kid))
                if not isinstance(x_val, str):
                    raise ValueError(f"Pinned key value for {norm_kid} must be a base64url string.")
                entries[norm_kid] = x_val.strip()
        elif isinstance(parsed, list):
            for item in parsed:
                if not isinstance(item, dict):
                    raise ValueError("Pinned Sarathi key list entries must be JSON objects.")
                if item.get("kty") and item.get("kty") != "OKP":
                    raise ValueError("Sarathi pinned JWK must have kty='OKP'.")
                if item.get("crv") and item.get("crv") != "Ed25519":
                    raise ValueError("Sarathi pinned JWK must have crv='Ed25519'.")
                if item.get("alg") and item.get("alg") != "EdDSA":
                    raise ValueError("Sarathi pinned JWK must have alg='EdDSA'.")
                if item.get("use") and item.get("use") != "sig":
                    raise ValueError("Sarathi pinned JWK must have use='sig'.")
                norm_kid = validate_sarathi_kid(str(item.get("kid", "")))
                x_val = item.get("x")
                if not isinstance(x_val, str):
                    raise ValueError(f"Pinned key {norm_kid} is missing string 'x'.")
                entries[norm_kid] = x_val.strip()
        else:
            raise ValueError("Pinned Sarathi keys JSON must be an object or list.")
    else:
        for pair in text.split(","):
            item = pair.strip()
            if not item:
                continue
            if "=" not in item:
                raise ValueError("Pinned Sarathi key entries must use `kid=x` format.")
            kid, x_val = item.split("=", 1)
            norm_kid = validate_sarathi_kid(kid)
            if norm_kid in entries and entries[norm_kid] != x_val.strip():
                raise ValueError(f"Conflicting pinned key entries for kid {norm_kid}.")
            entries[norm_kid] = x_val.strip()

    verified: Dict[str, object] = {}
    for kid, x_val in entries.items():
        pub_key = load_ed25519_public_key_from_x(x_val)
        expected_kid = compute_rfc7638_ed25519_thumbprint(x_val)
        if kid != expected_kid:
            raise ValueError(
                f"Pinned Sarathi key kid '{kid}' does not match RFC 7638 thumbprint '{expected_kid}'."
            )
        verified[kid] = pub_key
    return verified
