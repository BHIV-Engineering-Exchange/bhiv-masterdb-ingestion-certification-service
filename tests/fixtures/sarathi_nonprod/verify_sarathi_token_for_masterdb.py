"""Verify a Sarathi capability token at MasterDB (Sarathi token consumer contract v1.5, aud "masterdb").

Requires PyJWT 2 with cryptography:  pip install "pyjwt[crypto]"

MasterDB pins Sarathi's public key; it never fetches keys from Sarathi at runtime.
The values below are the NON-PRODUCTION sample's (sarathi_masterdb_nonprod_samples.json).
For production, Hemanth sends the production key, issuer and go-live date separately.
"""
import base64
import time

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# kid -> pinned raw Ed25519 public key `x` (base64url). Keep a dict: a planned rotation adds the next key first.
PINNED = {
    "619dc8d117f5b6ceb94dd92594e17cb613e0f2a505bde77b53e0f5ca47c6f47c": "iwl2enov53bFAt2nanR7UoKgi-vvXeKf9nOuR80qmTU",
}
ISSUER = "https://sarathi.nonprod.invalid/authority"  # production: sent with the production key
AUDIENCE = "masterdb"
LEEWAY = 5  # seconds of clock leeway; keep clocks NTP-synced

# MasterDB's own table of the Sarathi callers it serves, keyed by sarathi:evaluator_id,
# with the policy references each may use. This is MasterDB's decision, not Sarathi's.
CALLERS = {
    "bhiv.sample.masterdb_client.nonprod.v1": {"policies": {"masterdb.read@v1"}},
}


def _key(x):
    return Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(x + "=" * (-len(x) % 4)))


def verify_sarathi_token(token, required_policy, now=None):
    """Return the token's claims if MasterDB may serve this request, else raise PermissionError.

    required_policy: the policy reference the requested MasterDB operation needs (e.g. "masterdb.read@v1").
    now: pass only in tests (the samples expire 60 s after they were minted).
    """
    header = jwt.get_unverified_header(token)
    if header.get("alg") != "EdDSA" or header.get("kid") not in PINNED:
        raise PermissionError("not signed with a pinned Sarathi key")
    claims = jwt.decode(
        token, _key(PINNED[header["kid"]]), algorithms=["EdDSA"], issuer=ISSUER, audience=AUDIENCE,
        leeway=LEEWAY,  # also covers PyJWT's own `iat` check
        options={"require": ["exp", "nbf", "iat", "iss", "aud", "jti", "sub"],
                 "verify_exp": False, "verify_nbf": False})  # checked below, against `now`
    now = time.time() if now is None else now
    if not (claims["nbf"] - LEEWAY <= now <= claims["exp"] + LEEWAY):
        raise PermissionError("token not valid at this time")
    if claims.get("sarathi:verdict") != "ALLOW":
        raise PermissionError("verdict is not exactly ALLOW")
    caller = CALLERS.get(claims.get("sarathi:evaluator_id"))
    if caller is None:
        raise PermissionError("this Sarathi caller is not entitled at MasterDB")
    policy = claims.get("sarathi:policy_reference")
    if policy != required_policy or policy not in caller["policies"]:
        raise PermissionError("the token's policy reference does not cover this operation for this caller")
    return claims
    # Next, before any side effect: record claims["jti"] as used with ONE atomic insert-if-absent in a store
    # shared by every MasterDB instance that survives restarts (a unique-key insert, or Redis SET NX with an
    # expiry on a persistent Redis); keep it until exp + leeway; reject the request if the insert fails.
    # For writes, also reject a repeated claims["sub"] (the decision id, compared in lowercase), kept with the record.
    # Log sarathi:evaluator_id, sarathi:trace_id, sarathi:execution_id, sub and jti with the request.
