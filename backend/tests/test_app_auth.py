"""GitHub App JWT signing (pure-Python RS256) checked against the `cryptography` reference implementation."""

from __future__ import annotations

import base64
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from github.app_auth import KeyFormatError, app_jwt, load_private_key, sign_rs256


def _b64d(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def test_signature_matches_reference(rsa_private_key):
    key = load_private_key(rsa_private_key)
    ref = serialization.load_pem_private_key(rsa_private_key.encode(), None)
    message = b"hello world"
    assert sign_rs256(key, message) == ref.sign(message, padding.PKCS1v15(), hashes.SHA256())


def test_pkcs8_keys_are_supported():
    ref = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = ref.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    key = load_private_key(pem)
    assert sign_rs256(key, b"x") == ref.sign(b"x", padding.PKCS1v15(), hashes.SHA256())


def test_app_jwt_claims_and_verification(rsa_private_key):
    key = load_private_key(rsa_private_key)
    token = app_jwt("424242", key, now=1_800_000_000)
    header, payload, signature = token.split(".")
    assert json.loads(_b64d(header)) == {"alg": "RS256", "typ": "JWT"}
    claims = json.loads(_b64d(payload))
    assert claims == {"iat": 1_800_000_000 - 60, "exp": 1_800_000_000 - 60 + 600, "iss": "424242"}
    public = serialization.load_pem_private_key(rsa_private_key.encode(), None).public_key()
    public.verify(_b64d(signature), f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())


@pytest.mark.parametrize(
    "pem",
    [
        "",
        "not a key",
        "-----BEGIN RSA PRIVATE KEY-----\nAAAA\n-----END RSA PRIVATE KEY-----",
        "-----BEGIN EC PRIVATE KEY-----\nMHcCAQEE\n-----END EC PRIVATE KEY-----",
    ],
)
def test_invalid_keys(pem):
    with pytest.raises(KeyFormatError):
        load_private_key(pem)


def test_small_keys_rejected():
    ref = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    pem = ref.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    ).decode()
    with pytest.raises(KeyFormatError):
        load_private_key(pem)
