import json
import logging
from datetime import UTC, datetime

import pytest

from shared.errors import ApiError
from shared.ids import agent_id_for, deterministic_ulid, is_ulid, ulid, ulid_time_bound, ulid_timestamp_ms
from shared.logs import get_logger, log, redact
from shared.pagination import (
    decode_cursor,
    decode_message_cursor,
    decode_offset_cursor,
    encode_cursor,
    parse_limit,
)


def test_ulid_sorts_by_time():
    a = ulid(datetime(2024, 1, 1, tzinfo=UTC))
    b = ulid(datetime(2025, 1, 1, tzinfo=UTC))
    assert is_ulid(a) and is_ulid(b) and a < b
    assert ulid_timestamp_ms(a) == int(datetime(2024, 1, 1, tzinfo=UTC).timestamp() * 1000)


def test_ulid_bounds():
    t = datetime(2025, 6, 1, tzinfo=UTC)
    mid = ulid(t)
    assert ulid_time_bound(t, False) <= mid <= ulid_time_bound(t, True)


def test_deterministic_ulid_stable():
    t = datetime(2025, 6, 1, tzinfo=UTC)
    assert deterministic_ulid(t, "seed") == deterministic_ulid(t, "seed")
    assert deterministic_ulid(t, "seed") != deterministic_ulid(t, "other")


def test_agent_id_stable_and_case_sensitive():
    assert agent_id_for("LAI-15") == agent_id_for("LAI-15")
    assert agent_id_for("LAI-15") != agent_id_for("lai-15")


def test_cursor_round_trip_and_tamper():
    mid = ulid()
    assert decode_message_cursor(encode_cursor("msg", mid)) == mid
    assert decode_offset_cursor(encode_cursor("off", 50), 100) == 50
    for bad in ["@@@", encode_cursor("off", 5), encode_cursor("msg", "acct_x#1"), "x" * 600]:
        with pytest.raises(ApiError):
            decode_message_cursor(bad)
    for bad in [encode_cursor("off", -1), encode_cursor("off", 10**9), encode_cursor("off", "5")]:
        with pytest.raises(ApiError):
            decode_offset_cursor(bad, 100)
    assert decode_cursor(None, "msg") is None


def test_parse_limit():
    assert parse_limit(None) == 25
    assert parse_limit("10") == 10
    for bad in ["0", "101", "abc"]:
        with pytest.raises(ApiError):
            parse_limit(bad)


def test_redaction_of_credentials():
    key = "pml_live_abcdefghij0123456789_" + "A" * 43
    jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.c2lnbmF0dXJl"
    data = {
        "headers": {"x-api-key": key},
        "Authorization": f"Bearer {jwt}",
        "note": f"key={key} token={jwt}",
        "nested": [{"password": "p"}],
    }
    out = json.dumps(redact(data))
    assert key not in out and jwt not in out and '"p"' not in out


def test_logger_redacts(capsys):
    logger = get_logger("test_redact")
    key = "pml_live_abcdefghij0123456789_" + "B" * 43
    log(logger, logging.INFO, f"saw {key}", api_key=key, extra_info={"x-api-key": key})
    captured = capsys.readouterr().out
    assert key not in captured
    assert "[REDACTED]" in captured
