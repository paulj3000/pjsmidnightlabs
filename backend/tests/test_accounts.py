from unittest import mock

import boto3
import pytest

from accounts import post_confirmation
from accounts.service import (
    find_account_id_for_user,
    get_account,
    provision_account,
    public_account,
    update_account,
)
from shared.errors import ApiError


def test_provision_is_idempotent(aws):
    a = provision_account("sub-1", email="u@example.com")
    b = provision_account("sub-1", email="u@example.com")
    assert a["account_id"] == b["account_id"]
    assert a["account_id"].startswith("acct_")
    assert find_account_id_for_user("sub-1") == a["account_id"]
    items = boto3.client("dynamodb").scan(TableName="pml-accounts")["Items"]
    assert len([i for i in items if i["pk"]["S"].startswith("ACCOUNT#")]) == 1


def test_concurrent_provisioning_returns_winner(aws):
    winner = provision_account("sub-race", email="r@example.com")
    # Simulate a racing invocation that did not see the USER# item on its first read.
    import accounts.service as svc

    real = svc.find_account_id_for_user
    calls = {"n": 0}

    def flaky(sub):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(sub)

    with mock.patch.object(svc, "find_account_id_for_user", side_effect=flaky):
        again = provision_account("sub-race", email="r@example.com")
    assert again["account_id"] == winner["account_id"]


def test_distinct_users_get_distinct_accounts(aws):
    assert provision_account("a")["account_id"] != provision_account("b")["account_id"]


def test_post_confirmation_trigger(aws):
    event = {
        "triggerSource": "PostConfirmation_ConfirmSignUp",
        "request": {"userAttributes": {"sub": "sub-trigger", "email": "t@example.com"}},
    }
    assert post_confirmation.handler(event, None) is event
    assert post_confirmation.handler(event, None) is event
    account_id = find_account_id_for_user("sub-trigger")
    assert get_account(account_id)["email"] == "t@example.com"


def test_post_confirmation_ignores_password_reset(aws):
    event = {
        "triggerSource": "PostConfirmation_ConfirmForgotPassword",
        "request": {"userAttributes": {"sub": "sub-pw"}},
    }
    post_confirmation.handler(event, None)
    assert find_account_id_for_user("sub-pw") is None


def test_update_account(aws):
    acct = provision_account("sub-u")
    updated = update_account(
        acct["account_id"], {"display_name": " New name ", "preferences": {"freshness_minutes": 30}}
    )
    pub = public_account(updated)
    assert pub["display_name"] == "New name"
    assert pub["preferences"]["freshness_minutes"] == 30
    assert pub["preferences"]["timezone"] == "local"
    assert pub["usage_limits"]["rate_limit_per_minute"] == 600


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "suspended"},
        {"account_id": "acct_other"},
        {"usage_limits": {"daily_message_quota": 10**9}},
        {"display_name": ""},
        {"display_name": "x" * 101},
        {"preferences": {"freshness_minutes": 0}},
        {"preferences": {"freshness_minutes": True}},
        {"preferences": {"unknown": 1}},
        {"preferences": {"timezone": "<script>"}},
        {"preferences": {"date_format": "weird"}},
        [],
    ],
)
def test_update_account_rejects_privileged_or_invalid_fields(aws, payload):
    acct = provision_account("sub-v")
    with pytest.raises(ApiError) as exc:
        update_account(acct["account_id"], payload)
    assert exc.value.status == 422


def test_heartbeat_offline_threshold_must_not_be_below_warning(aws):
    acct = provision_account("sub-hb")
    aid = acct["account_id"]
    both = {"heartbeat_warning_minutes": 20, "heartbeat_offline_minutes": 10}
    with pytest.raises(ApiError) as exc:
        update_account(aid, {"preferences": both})
    assert exc.value.status == 422
    # Only one value given: checked against the stored (default 15) offline threshold.
    with pytest.raises(ApiError):
        update_account(aid, {"preferences": {"heartbeat_warning_minutes": 30}})
    ok = update_account(aid, {"preferences": {"heartbeat_warning_minutes": 10, "heartbeat_offline_minutes": 40}})
    assert public_account(ok)["preferences"]["heartbeat_offline_minutes"] == 40
    update_account(aid, {"preferences": {"heartbeat_warning_minutes": 30}})
