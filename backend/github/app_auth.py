"""GitHub App authentication without third-party packages.

GitHub Apps authenticate with an RS256-signed JWT (``iss`` = the app's client
id or app id, lifetime ≤ 10 minutes) which is exchanged for a short-lived
installation access token. The Lambda runtime ships no crypto library, so the
RSASSA-PKCS1-v1_5 / SHA-256 signature is implemented here with Python's big
integers. The private key is read from AWS Secrets Manager at runtime and is
never logged or returned to clients. Signing uses RSA blinding so the timing of
the modular exponentiation does not depend on the message.

Supported key formats: PKCS#1 (``BEGIN RSA PRIVATE KEY`` — what GitHub
generates) and unencrypted PKCS#8 (``BEGIN PRIVATE KEY``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import secrets
import time
from dataclasses import dataclass

_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
_RSA_OID = bytes.fromhex("2a864886f70d010101")


class KeyFormatError(ValueError):
    """The configured private key could not be parsed (details are never echoed)."""


@dataclass(frozen=True)
class RsaKey:
    n: int
    e: int
    d: int

    @property
    def size_bytes(self) -> int:
        return (self.n.bit_length() + 7) // 8


def _read_der(data: bytes, pos: int) -> tuple[int, bytes, int]:
    """Return (tag, value, next_position) of the DER element at ``pos``."""
    if pos + 2 > len(data):
        raise KeyFormatError("truncated DER")
    tag = data[pos]
    length = data[pos + 1]
    pos += 2
    if length & 0x80:
        count = length & 0x7F
        if count == 0 or count > 4 or pos + count > len(data):
            raise KeyFormatError("bad DER length")
        length = int.from_bytes(data[pos : pos + count], "big")
        pos += count
    end = pos + length
    if end > len(data):
        raise KeyFormatError("truncated DER")
    return tag, data[pos:end], end


def _sequence(data: bytes) -> list[tuple[int, bytes]]:
    tag, body, _ = _read_der(data, 0)
    if tag != 0x30:
        raise KeyFormatError("expected SEQUENCE")
    out = []
    pos = 0
    while pos < len(body):
        t, value, pos = _read_der(body, pos)
        out.append((t, value))
    return out


def _pkcs1(der: bytes) -> RsaKey:
    parts = _sequence(der)
    if len(parts) < 9 or any(t != 0x02 for t, _ in parts[:9]):
        raise KeyFormatError("not an RSA private key")
    ints = [int.from_bytes(v, "big") for _, v in parts[:9]]
    _version, n, e, d = ints[:4]
    if n.bit_length() < 2048:
        raise KeyFormatError("RSA key must be at least 2048 bits")
    return RsaKey(n=n, e=e, d=d)


def load_private_key(pem: str) -> RsaKey:
    if not isinstance(pem, str) or "-----BEGIN" not in pem:
        raise KeyFormatError("missing PEM header")
    lines = [ln.strip() for ln in pem.strip().replace("\\n", "\n").splitlines()]
    header = next((ln for ln in lines if ln.startswith("-----BEGIN")), "")
    body = "".join(ln for ln in lines if ln and not ln.startswith("-----"))
    try:
        der = base64.b64decode(body, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise KeyFormatError("invalid base64") from exc
    if "RSA PRIVATE KEY" in header:
        return _pkcs1(der)
    if "BEGIN PRIVATE KEY" in header:
        parts = _sequence(der)
        if len(parts) < 3 or parts[1][0] != 0x30 or parts[2][0] != 0x04:
            raise KeyFormatError("not a PKCS#8 key")
        algorithm = _sequence(bytes([0x30, len(parts[1][1])]) + parts[1][1]) if len(parts[1][1]) < 128 else []
        if not algorithm or algorithm[0][1] != _RSA_OID:
            raise KeyFormatError("not an RSA key")
        return _pkcs1(parts[2][1])
    raise KeyFormatError("unsupported key type")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign_rs256(key: RsaKey, message: bytes) -> bytes:
    k = key.size_bytes
    digest_info = _SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    if k < len(digest_info) + 11:
        raise KeyFormatError("key too small")
    encoded = b"\x00\x01" + b"\xff" * (k - len(digest_info) - 3) + b"\x00" + digest_info
    m = int.from_bytes(encoded, "big")
    # RSA blinding: s = (m * r^e)^d * r^-1 mod n
    while True:
        r = secrets.randbelow(key.n - 2) + 2
        if math.gcd(r, key.n) == 1:
            break
    blinded = (m * pow(r, key.e, key.n)) % key.n
    s = (pow(blinded, key.d, key.n) * pow(r, -1, key.n)) % key.n
    signature = s.to_bytes(k, "big")
    if pow(s, key.e, key.n) != m:  # fault check: never emit a bad signature
        raise KeyFormatError("signature verification failed")
    return signature


def app_jwt(issuer: str, key: RsaKey, now: float | None = None) -> str:
    """JWT for authenticating as the GitHub App (valid 9 minutes, backdated 60s for clock drift)."""
    issued = int(now if now is not None else time.time()) - 60
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = {"iat": issued, "exp": issued + 600, "iss": str(issuer)}
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode()
    return f"{header}.{payload}.{_b64url(sign_rs256(key, signing_input))}"
