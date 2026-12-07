import pytest

from shared.config import get_settings
from shared.errors import ApiError
from shared.validation import ensure_size, extract_scalar, json_depth, parse_json_body, validate_report


def settings():
    return get_settings()


def test_minimal_report():
    r = validate_report({"agent": "LAI-15", "message": "Agent started"}, settings())
    assert r.agent == "LAI-15" and r.message == "Agent started" and r.data is None


def test_arbitrary_data_supported():
    data = {
        "project": "Learning Adventure Island",
        "steps": 107,
        "ratio": 0.5,
        "ok": True,
        "none": None,
        "tags": ["a", 1, {"b": [None, False]}],
        "nested": {"x": {"y": {"z": 1}}},
    }
    r = validate_report({"agent": "a", "message": "m", "data": data}, settings())
    assert r.data == data


def test_top_level_status():
    r = validate_report(
        {"agent": "LAI-15", "message": "Agent started", "status": " running ", "data": {"key": "value"}}, settings()
    )
    assert r.status == "running" and r.data == {"key": "value"}


def test_status_is_optional():
    assert validate_report({"agent": "a", "message": "m"}, settings()).status is None


def test_agent_is_trimmed():
    assert validate_report({"agent": "  LAI-15 ", "message": "x"}, settings()).agent == "LAI-15"


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"message": "m"}, "agent"),
        ({"agent": "", "message": "m"}, "agent"),
        ({"agent": 5, "message": "m"}, "agent"),
        ({"agent": "a" * 129, "message": "m"}, "agent"),
        ({"agent": "a\x00b", "message": "m"}, "agent"),
        ({"agent": "a"}, "message"),
        ({"agent": "a", "message": "   "}, "message"),
        ({"agent": "a", "message": "m" * 8193}, "message"),
        ({"agent": "a", "message": "m", "data": [1, 2]}, "data"),
        ({"agent": "a", "message": "m", "data": "str"}, "data"),
        ({"agent": "a", "message": "m", "account_id": "acct_x"}, "account_id"),
        ({"agent": "a", "message": "m", "status": ""}, "status"),
        ({"agent": "a", "message": "m", "status": "  "}, "status"),
        ({"agent": "a", "message": "m", "status": 5}, "status"),
        ({"agent": "a", "message": "m", "status": {"x": 1}}, "status"),
        ({"agent": "a", "message": "m", "status": "s" * 65}, "status"),
        ({"agent": "a", "message": "m", "status": "a\nb"}, "status"),
    ],
)
def test_invalid_reports(payload, field):
    with pytest.raises(ApiError) as exc:
        validate_report(payload, settings())
    assert exc.value.status == 422
    assert any(field in d["field"] for d in exc.value.details)


def test_body_must_be_object():
    with pytest.raises(ApiError) as exc:
        validate_report([1], settings())
    assert exc.value.status == 422


def test_depth_limit():
    ok = {}
    node = ok
    for _ in range(9):
        node["n"] = {}
        node = node["n"]
    assert json_depth(ok, 10) == 10
    validate_report({"agent": "a", "message": "m", "data": ok}, settings())
    node["n"] = {}
    with pytest.raises(ApiError):
        validate_report({"agent": "a", "message": "m", "data": ok}, settings())


def test_limits_are_configurable(monkeypatch):
    monkeypatch.setenv("MAX_AGENT_NAME_LENGTH", "4")
    monkeypatch.setenv("MAX_DATA_DEPTH", "2")
    with pytest.raises(ApiError):
        validate_report({"agent": "abcde", "message": "m"}, get_settings())
    with pytest.raises(ApiError):
        validate_report({"agent": "a", "message": "m", "data": {"a": {"b": {}}}}, get_settings())


def test_non_finite_numbers_rejected():
    with pytest.raises(ApiError) as exc:
        parse_json_body('{"agent":"a","message":"m","data":{"x":NaN}}')
    assert exc.value.code == "invalid_json"
    with pytest.raises(ApiError):
        validate_report({"agent": "a", "message": "m", "data": {"x": float("inf")}}, settings())


def test_malformed_json():
    with pytest.raises(ApiError) as exc:
        parse_json_body("{not json")
    assert exc.value.status == 400


def test_size_limit():
    ensure_size(b"x" * 32768, settings())
    with pytest.raises(ApiError) as exc:
        ensure_size(b"x" * 32769, settings())
    assert exc.value.status == 413


def test_extract_scalar():
    assert extract_scalar({"status": "released"}, "status") == "released"
    assert extract_scalar({"status": 3}, "status") == "3"
    assert extract_scalar({"status": True}, "status") == "true"
    assert extract_scalar({"status": {"a": 1}}, "status") is None
    assert extract_scalar(None, "status") is None
    assert extract_scalar({"status": "  "}, "status") is None
