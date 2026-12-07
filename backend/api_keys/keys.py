"""API key generation, parsing and hashing.

Format: ``pml_live_<key-id>_<secret>``

* ``key-id``  – 20 lowercase base36 characters (~103 bits), the lookup key.
* ``secret``  – 43 base62 characters (~256 bits) from ``secrets``.

Only the SHA-256 hash of the complete key is stored. Because the secret has
256 bits of entropy, a fast hash is not brute-forceable; an optional
server-side pepper (``API_KEY_PEPPER``) turns it into an HMAC.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import string
from dataclasses import dataclass

KEY_PREFIX = "pml_live_"
_ID_ALPHABET = string.digits + string.ascii_lowercase
_SECRET_ALPHABET = string.digits + string.ascii_letters
KEY_ID_LENGTH = 20
SECRET_LENGTH = 43
KEY_PATTERN = re.compile(r"^pml_live_([0-9a-z]{20})_([0-9A-Za-z]{43})$")


@dataclass(frozen=True)
class GeneratedKey:
    key_id: str
    plaintext: str
    key_hash: str
    display_prefix: str


def _random_string(alphabet: str, length: int) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(length))


def hash_key(plaintext: str) -> str:
    pepper = os.environ.get("API_KEY_PEPPER", "")
    if pepper:
        return hmac.new(pepper.encode(), plaintext.encode(), hashlib.sha256).hexdigest()
    return hashlib.sha256(plaintext.encode()).hexdigest()


def display_prefix(key_id: str) -> str:
    return f"{KEY_PREFIX}{key_id}_…"


def generate_key() -> GeneratedKey:
    key_id = _random_string(_ID_ALPHABET, KEY_ID_LENGTH)
    secret = _random_string(_SECRET_ALPHABET, SECRET_LENGTH)
    plaintext = f"{KEY_PREFIX}{key_id}_{secret}"
    return GeneratedKey(key_id, plaintext, hash_key(plaintext), display_prefix(key_id))


def parse_key(raw: str | None) -> str | None:
    """Return the key id if ``raw`` is a syntactically valid key, otherwise ``None``."""
    if not isinstance(raw, str) or len(raw) > 128:
        return None
    match = KEY_PATTERN.match(raw.strip())
    return match.group(1) if match else None


def verify_key(raw: str, stored_hash: str) -> bool:
    if not isinstance(stored_hash, str) or not stored_hash:
        return False
    return hmac.compare_digest(hash_key(raw.strip()), stored_hash)
