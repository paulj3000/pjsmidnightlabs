from __future__ import annotations

from pml_orchestrator.redact import mask, redact, redact_text

SAMPLES = [
    "Authorization: Bearer abcdefghijklmnop1234",
    "curl -H 'authorization: token ghp_" + "A" * 36 + "'",
    "key pml_live_" + "k" * 30,
    "host pmlh_abcd_" + "h" * 30,
    "enroll pmle_abcd_" + "e" * 30,
    "aws AKIA" + "B" * 16,
    "aws_secret_access_key = " + "x" * 40,
    "github_pat_" + "Z" * 40,
    "sk-ant-" + "q" * 40,
    "password=hunter2hunter2",
]


def test_known_secret_formats_are_redacted():
    for sample in SAMPLES:
        out = redact_text(sample)
        assert "[REDACTED" in out, sample
    assert "hunter2" not in redact_text("password=hunter2hunter2")
    assert "ghp_" not in redact_text(SAMPLES[1])


def test_private_key_blocks_redacted():
    text = "before\n-----BEGIN OPENSSH PRIVATE KEY-----\nabc\ndef\n-----END OPENSSH PRIVATE KEY-----\nafter"
    out = redact_text(text)
    assert "abc" not in out and "before" in out and "after" in out
    assert "xyz" not in redact_text("-----BEGIN RSA PRIVATE KEY-----\nxyz")


def test_nested_and_plain_text_untouched():
    assert redact({"a": ["Bearer abcdefghijklmnop"], "b": 1}) == {"a": ["Bearer [REDACTED]"], "b": 1}
    assert redact_text("all tests passed in 3.2s") == "all tests passed in 3.2s"
    assert mask("pmlh_abcd1234_secret") == "pmlh_abcd…"
