import json
from datetime import timedelta

import boto3
import pytest

from api_keys.keys import hash_key
from api_keys.service import create_key, list_keys, revoke_key, rotate_key
from authorizer.api_key import authenticate
from backend_helpers import make_account, make_key
from shared.errors import ApiError
from shared.timeutil import iso, now


def raw_items():
    return boto3.client("dynamodb").scan(TableName="pml-api-keys")["Items"]


def test_create_returns_plaintext_once_and_stores_only_hash(aws):
    acct = make_account()
    created = make_key(acct["account_id"], "Grayskull WSL")
    plaintext = created["api_key"]
    assert plaintext.startswith("pml_live_")
    assert created["status"] == "active"
    dump = json.dumps(raw_items())
    assert plaintext not in dump
    assert hash_key(plaintext) in dump
    listed = list_keys(acct["account_id"])
    assert len(listed) == 1
    assert "api_key" not in listed[0] and "key_hash" not in listed[0]
    assert listed[0]["name"] == "Grayskull WSL"


def test_validation(aws):
    acct = make_account()
    for payload in [
        {},
        {"name": ""},
        {"name": "x" * 101},
        {"name": "ok", "extra": 1},
        {"name": "ok", "expires_at": "yesterday"},
        {"name": "ok", "expires_at": iso(now())},
    ]:
        with pytest.raises(ApiError) as exc:
            create_key(acct["account_id"], payload, "t", 25)
        assert exc.value.status == 422


def test_key_limit(aws):
    acct = make_account()
    for i in range(2):
        create_key(acct["account_id"], {"name": f"k{i}"}, "t", 2)
    with pytest.raises(ApiError) as exc:
        create_key(acct["account_id"], {"name": "k3"}, "t", 2)
    assert exc.value.status == 409


def test_authenticate_and_revoke_immediately(aws):
    acct = make_account()
    created = make_key(acct["account_id"])
    ctx = authenticate(created["api_key"])
    assert ctx.account_id == acct["account_id"]
    assert ctx.key_id == created["key_id"]
    revoked = revoke_key(acct["account_id"], created["key_id"], "t")
    assert revoked["status"] == "revoked"
    with pytest.raises(ApiError) as exc:
        authenticate(created["api_key"])
    assert exc.value.code == "api_key_revoked"
    # Revoking twice is idempotent.
    assert revoke_key(acct["account_id"], created["key_id"], "t")["status"] == "revoked"


def test_wrong_secret_rejected(aws):
    acct = make_account()
    created = make_key(acct["account_id"])
    tampered = created["api_key"][:-4] + ("AAAA" if not created["api_key"].endswith("AAAA") else "BBBB")
    with pytest.raises(ApiError) as exc:
        authenticate(tampered)
    assert exc.value.code == "invalid_api_key"


def test_expired_key_rejected(aws):
    acct = make_account()
    created = make_key(acct["account_id"], expires_at=iso(now() + timedelta(days=1)))
    boto3.resource("dynamodb").Table("pml-api-keys").update_item(
        Key={"key_id": created["key_id"]},
        UpdateExpression="SET expires_at = :e",
        ExpressionAttributeValues={":e": iso(now() - timedelta(seconds=1))},
    )
    with pytest.raises(ApiError) as exc:
        authenticate(created["api_key"])
    assert exc.value.code == "api_key_expired"
    assert list_keys(acct["account_id"])[0]["status"] == "expired"


def test_last_used_updated(aws):
    acct = make_account()
    created = make_key(acct["account_id"])
    assert list_keys(acct["account_id"])[0]["last_used_at"] is None
    authenticate(created["api_key"])
    assert list_keys(acct["account_id"])[0]["last_used_at"] is not None


def test_rotate_immediate(aws):
    acct = make_account()
    old = make_key(acct["account_id"], "CI")
    new = rotate_key(acct["account_id"], old["key_id"], {}, "t")
    assert new["api_key"] != old["api_key"]
    assert new["name"] == "CI" and new["rotated_from"] == old["key_id"]
    assert new["previous_key"]["status"] == "revoked"
    assert authenticate(new["api_key"]).key_id == new["key_id"]
    with pytest.raises(ApiError):
        authenticate(old["api_key"])
    # A revoked key cannot be rotated again.
    with pytest.raises(ApiError) as exc:
        rotate_key(acct["account_id"], old["key_id"], {}, "t")
    assert exc.value.status == 409


def test_rotate_with_grace_period(aws):
    acct = make_account()
    old = make_key(acct["account_id"])
    new = rotate_key(acct["account_id"], old["key_id"], {"grace_period_minutes": 60}, "t")
    assert authenticate(old["api_key"]).key_id == old["key_id"]
    assert authenticate(new["api_key"]).key_id == new["key_id"]
    assert new["previous_key"]["expires_at"] is not None


def test_rotate_validation(aws):
    acct = make_account()
    old = make_key(acct["account_id"])
    for payload in [{"grace_period_minutes": -1}, {"grace_period_minutes": 99999}, {"bogus": 1}, []]:
        with pytest.raises(ApiError):
            rotate_key(acct["account_id"], old["key_id"], payload, "t")


def test_cross_account_key_management_denied(aws):
    a = make_account("a")
    b = make_account("b", "b@example.com")
    key = make_key(a["account_id"])
    for action in (
        lambda: revoke_key(b["account_id"], key["key_id"], "t"),
        lambda: rotate_key(b["account_id"], key["key_id"], {}, "t"),
    ):
        with pytest.raises(ApiError) as exc:
            action()
        assert exc.value.status == 404
    assert list_keys(b["account_id"]) == []
    assert authenticate(key["api_key"]).account_id == a["account_id"]


def test_unknown_key_id_format_is_not_found(aws):
    acct = make_account()
    with pytest.raises(ApiError) as exc:
        revoke_key(acct["account_id"], "../../etc", "t")
    assert exc.value.status == 404
