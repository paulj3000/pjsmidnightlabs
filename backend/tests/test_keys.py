import re

from api_keys.keys import KEY_PATTERN, generate_key, hash_key, parse_key, verify_key


def test_generated_key_format_and_hash():
    key = generate_key()
    assert KEY_PATTERN.match(key.plaintext)
    assert key.plaintext.startswith(f"pml_live_{key.key_id}_")
    assert re.fullmatch(r"[0-9a-f]{64}", key.key_hash)
    assert key.key_hash == hash_key(key.plaintext)
    assert key.plaintext not in key.display_prefix
    assert key.display_prefix.startswith(f"pml_live_{key.key_id}")


def test_keys_are_unique():
    keys = {generate_key().plaintext for _ in range(200)}
    assert len(keys) == 200


def test_parse_key_rejects_malformed():
    key = generate_key()
    assert parse_key(key.plaintext) == key.key_id
    for bad in [None, "", "pml_live_", "pml_test_abc_def", key.plaintext + "x", key.plaintext[:-1], "x" * 500]:
        assert parse_key(bad) is None


def test_verify_key_constant_time_compare():
    key = generate_key()
    assert verify_key(key.plaintext, key.key_hash)
    other = generate_key()
    assert not verify_key(other.plaintext, key.key_hash)
    assert not verify_key(key.plaintext, "")


def test_pepper_changes_hash(monkeypatch):
    key = generate_key()
    plain_hash = hash_key(key.plaintext)
    monkeypatch.setenv("API_KEY_PEPPER", "pepper")
    assert hash_key(key.plaintext) != plain_hash
