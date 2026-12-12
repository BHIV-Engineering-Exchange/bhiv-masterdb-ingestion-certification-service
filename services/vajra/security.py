"""
Security primitives for the VAJRA MasterDB namespace:
- Memory-hard password hashing (Argon2id when argon2-cffi is available,
  otherwise OpenSSL/stdlib hashlib.scrypt with per-user 16-byte random salt).
- Constant-time password verification.
- Private key leakage prevention in wallet metadata.
- Zero raw PII enforcement and evidence_ref validation for permissions_optout.
- SHA-256 content digests and chained entry_hash computation for audit_and_provenance.
"""
import hashlib
import hmac
import json
import re
import secrets
from typing import Any, Dict, Optional, Tuple

try:
    from argon2 import PasswordHasher as _Argon2Hasher  # type: ignore
    from argon2.exceptions import VerifyMismatchError as _Argon2VerifyError  # type: ignore

    _HAS_ARGON2 = True
    _ARGON2_HASHER = _Argon2Hasher()
except ImportError:  # pragma: no cover - exercised when argon2-cffi is absent
    _HAS_ARGON2 = False
    _ARGON2_HASHER = None
    _Argon2VerifyError = Exception


_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

_PRIVATE_KEY_MARKERS = (
    "BEGIN PRIVATE KEY",
    "BEGIN RSA PRIVATE KEY",
    "BEGIN EC PRIVATE KEY",
    "BEGIN OPENSSH PRIVATE KEY",
    "BEGIN PGP PRIVATE KEY",
)
_FORBIDDEN_KEY_FIELDS = {"private_key", "priv_key", "secret_key", "mnemonic", "seed_phrase"}
_EMAIL_IN_TEXT_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
_PHONE_IN_TEXT_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)")
_EVIDENCE_REF_RE = re.compile(
    r"^(?:sha256:[a-fA-F0-9]{64}|[a-fA-F0-9]{64}|urn:[a-zA-Z0-9][a-zA-Z0-9._:/-]{5,}|ipfs://[a-zA-Z0-9._/-]{8,})$"
)


def hash_password(password: str) -> Tuple[str, str]:
    """Hash a password and return (password_hash, password_salt).

    Uses Argon2id if argon2-cffi is installed, otherwise hashlib.scrypt.
    """
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    salt = secrets.token_hex(16)
    if _HAS_ARGON2 and _ARGON2_HASHER is not None:
        digest = _ARGON2_HASHER.hash(f"{salt}:{password}")
        return digest, salt
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt),
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${derived.hex()}", salt


def verify_password(password: str, stored_hash: str, stored_salt: str) -> bool:
    """Verify a plaintext password against stored hash and salt in constant time."""
    if not password or not stored_hash or not stored_salt:
        return False
    if stored_hash.startswith("$argon2") and _HAS_ARGON2 and _ARGON2_HASHER is not None:
        try:
            return bool(_ARGON2_HASHER.verify(stored_hash, f"{stored_salt}:{password}"))
        except _Argon2VerifyError:
            return False
    if stored_hash.startswith("scrypt$"):
        parts = stored_hash.split("$")
        if len(parts) != 5:
            return False
        _, n_s, r_s, p_s, hex_digest = parts
        try:
            derived = hashlib.scrypt(
                password.encode("utf-8"),
                salt=bytes.fromhex(stored_salt),
                n=int(n_s),
                r=int(r_s),
                p=int(p_s),
                dklen=len(bytes.fromhex(hex_digest)),
            )
        except (ValueError, TypeError):
            return False
        return hmac.compare_digest(derived.hex(), hex_digest)
    return False


def validate_no_plaintext_private_key(
    public_key: str,
    encrypted_key_meta: Optional[str] = None,
) -> None:
    """Reject any plaintext private key or seed material in wallet payloads."""
    for text_val in (public_key, encrypted_key_meta or ""):
        upper = text_val.upper()
        for marker in _PRIVATE_KEY_MARKERS:
            if marker in upper:
                raise ValueError("Plaintext private key material is forbidden.")
    if encrypted_key_meta:
        try:
            parsed = json.loads(encrypted_key_meta)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            lowered_keys = {str(k).strip().lower() for k in parsed.keys()}
            forbidden = lowered_keys & _FORBIDDEN_KEY_FIELDS
            if forbidden:
                raise ValueError(
                    f"Plaintext private key fields {sorted(forbidden)} are forbidden in encrypted_key_meta."
                )


def pseudonymize_subject(raw_subject: str) -> str:
    """Return a deterministic SHA-256 pseudonymous subject reference."""
    return f"subj_{hashlib.sha256(raw_subject.strip().encode('utf-8')).hexdigest()}"


def validate_no_raw_pii(subject: str, reason: Optional[str] = None) -> None:
    """Enforce zero raw PII (emails, phone numbers) in permissions_optout."""
    for field_name, val in (("subject", subject), ("reason", reason or "")):
        if _EMAIL_IN_TEXT_RE.search(val):
            raise ValueError(f"Raw PII (email) is not permitted in permissions_optout.{field_name}.")
        if _PHONE_IN_TEXT_RE.search(val):
            raise ValueError(f"Raw PII (phone number) is not permitted in permissions_optout.{field_name}.")


def validate_evidence_ref(evidence_ref: str) -> None:
    """Ensure evidence_ref is a hash-based or cryptographic URI reference."""
    if not _EVIDENCE_REF_RE.match(evidence_ref.strip()):
        raise ValueError(
            "evidence_ref must be a cryptographic hash or URI reference "
            "(e.g., sha256:<64hex>, 64-char hex, urn:..., or ipfs://...)."
        )


def compute_content_digest(payload: Any) -> str:
    """Compute canonical SHA-256 hex digest of a payload."""
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def compute_audit_entry_hash(
    *,
    previous_hash: str,
    trace_id: str,
    request_id: str,
    capability_id: str,
    dataset_id: str,
    action: str,
    actor: str,
    content_digest: str,
    record_count: int,
    status: str,
    created_at_iso: str,
) -> str:
    """Compute chained SHA-256 entry_hash for audit_and_provenance."""
    material = {
        "previous_hash": previous_hash,
        "trace_id": trace_id,
        "request_id": request_id,
        "capability_id": capability_id,
        "dataset_id": dataset_id,
        "action": action,
        "actor": actor,
        "content_digest": content_digest,
        "record_count": record_count,
        "status": status,
        "created_at": created_at_iso,
    }
    return compute_content_digest(material)
