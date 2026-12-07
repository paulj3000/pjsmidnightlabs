"""Secure host enrollment: tokens, registration, single use, expiry, isolation, no stored secrets."""

from __future__ import annotations

from datetime import timedelta

import pytest
from boto3.dynamodb.conditions import Key
from orch_helpers import (
    ORCH,
    account_id_for,
    create_enrollment_token,
    create_project,
    host_facts,
    orch,
    register_host,
)

from backend_helpers import dash

REGISTER = f"POST {ORCH}/register"


def _all_items():
    from shared import db

    return db.platform_table().scan()["Items"]  # test-only full read


def test_create_token_once_and_list_without_secret(aws):
    created = create_enrollment_token(name="Laptop", ttl_seconds=600)
    assert created["token"].startswith(f"pmle_{created['token_id']}_")
    assert "--token-stdin" in created["install_command"]
    assert created["token"] not in created["install_command"]
    assert "http" not in created["install_command"]
    status, listed = dash("GET /v1/hosts/enrollment-tokens")
    assert status == 200
    [item] = listed["data"]["items"]
    assert item["token_id"] == created["token_id"] and item["name"] == "Laptop"
    assert "token" not in item and "token_hash" not in str(listed)
    # Nothing stored contains the plaintext token.
    assert created["token"] not in str(_all_items())


def test_token_validation(aws):
    assert dash("POST /v1/hosts/enrollment-tokens", body={"ttl_seconds": 10})[0] == 422
    assert dash("POST /v1/hosts/enrollment-tokens", body={"ttl_seconds": 999999})[0] == 422
    assert dash("POST /v1/hosts/enrollment-tokens", body={"project_ids": ["prj_" + "0" * 26]})[0] == 422
    assert dash("POST /v1/hosts/enrollment-tokens", body={"secret": "x"})[0] == 422


def test_register_creates_host_with_execution_disabled(aws):
    created = create_enrollment_token()
    status, data = orch(REGISTER, created["token"], body=host_facts())
    assert status == 201, data
    result = data["data"]
    assert result["credential"].startswith("pmlh_")
    assert result["config"]["execution_enabled"] is False
    assert result["config"]["execution_allowed"] is False
    assert result["config"]["min_orchestrator_version"] == "0.5.0"
    status, host = dash("GET /v1/hosts/{hostId}", path_params={"hostId": result["host_id"]})
    assert status == 200
    host = host["data"]
    assert host["execution_enabled"] is False and host["enabled"] is True
    assert host["status"] == "unknown"
    assert host["hostname"] == "build-01" and host["version_compatible"] is True
    # Credential plaintext and token plaintext are never stored.
    items = str(_all_items())
    assert result["credential"] not in items and created["token"] not in items
    # Audit + host audit + activity.
    status, audit = dash("GET /v1/hosts/{hostId}/audit", path_params={"hostId": result["host_id"]})
    assert status == 200 and audit["data"]["items"][0]["action"] == "host.enrolled"
    status, activity = dash("GET /v1/activity", query={"type": "host.registered"})
    assert status == 200 and activity["data"]["items"]
    # The token is no longer listed as active.
    status, listed = dash("GET /v1/hosts/enrollment-tokens")
    assert listed["data"]["items"] == []


def test_token_is_single_use(aws):
    token = create_enrollment_token()["token"]
    assert orch(REGISTER, token, body=host_facts())[0] == 201
    status, data = orch(REGISTER, token, body=host_facts(hostname="other"))
    assert status == 401 and data["error"]["code"] == "enrollment_token_used"


def test_token_single_use_under_race(aws, monkeypatch):
    """Two concurrent registrations that both pass the read check: the conditional write lets one win."""
    from hosts import enrollment

    token = create_enrollment_token()["token"]
    token_id = token.split("_")[1] + "_" + token.split("_")[2]
    stale = enrollment.load_lookup(token_id)
    assert orch(REGISTER, token, body=host_facts())[0] == 201
    # The second request read the lookup before the first one committed.
    monkeypatch.setattr(enrollment, "load_lookup", lambda _tid: dict(stale))
    status, data = orch(REGISTER, token, body=host_facts(hostname="racer"))
    assert status == 401 and data["error"]["code"] == "enrollment_token_used"
    status, hosts = dash("GET /v1/hosts")
    assert len(hosts["data"]["items"]) == 1


def test_expired_token_rejected(aws, monkeypatch):
    from hosts import enrollment
    from shared.timeutil import now

    token = create_enrollment_token(ttl_seconds=300)["token"]
    later = now() + timedelta(seconds=301)
    monkeypatch.setattr(enrollment, "now", lambda: later)
    status, data = orch(REGISTER, token, body=host_facts())
    assert status == 401 and data["error"]["code"] == "enrollment_token_expired"


def test_expired_token_rejected_by_conditional_write(aws, monkeypatch):
    """Even if the read check is bypassed, the transaction refuses an expired token."""
    from hosts import enrollment
    from shared import db

    token = create_enrollment_token(ttl_seconds=300)["token"]
    token_id = "_".join(token.split("_")[1:3])
    db.platform_table().update_item(
        Key={"pk": f"ENROLLKEY#{token_id}", "sk": "LOOKUP"},
        UpdateExpression="SET expires_at_iso = :past",
        ExpressionAttributeValues={":past": "2000-01-01T00:00:00.000Z"},
    )
    fresh = enrollment.load_lookup(token_id)
    monkeypatch.setattr(enrollment, "load_lookup", lambda _tid: {**fresh, "expires_at_iso": "2999-01-01T00:00:00.000Z"})
    status, _data = orch(REGISTER, token, body=host_facts())
    assert status == 401


def test_invalid_and_wrong_tokens(aws):
    token = create_enrollment_token()["token"]
    tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
    assert orch(REGISTER, tampered, body=host_facts())[1]["error"]["code"] == "invalid_enrollment_token"
    assert orch(REGISTER, "garbage", body=host_facts())[0] == 401
    assert orch(REGISTER, None, body=host_facts())[0] == 401
    # A host credential cannot register another host.
    host = register_host()
    assert orch(REGISTER, host["credential"], body=host_facts())[0] == 401


def test_reporting_key_cannot_register(aws):
    from backend_helpers import make_key

    key = make_key(account_id_for())["api_key"]
    status, data = orch(REGISTER, key, body=host_facts())
    assert status == 401 and data["error"]["code"] == "reporting_key_rejected"


def test_invalid_facts_do_not_consume_token(aws):
    token = create_enrollment_token()["token"]
    assert orch(REGISTER, token, body=host_facts(home_directory="/home/alice"))[0] == 422
    assert orch(REGISTER, token, body=host_facts(os="beos"))[0] == 422
    assert orch(REGISTER, token, body=host_facts(environment={"AWS_SECRET_ACCESS_KEY": "x"}))[0] == 422
    assert orch(REGISTER, token, body=host_facts())[0] == 201


def test_register_requires_fresh_timestamp(aws):
    token = create_enrollment_token()["token"]
    status, data = orch(REGISTER, token, body=host_facts(), skew_seconds=-900)
    assert status == 401 and data["error"]["code"] == "stale_request"
    assert orch(REGISTER, token, body=host_facts())[0] == 201


def test_revoke_unused_token(aws):
    created = create_enrollment_token()
    status, data = dash("DELETE /v1/hosts/enrollment-tokens/{tokenId}", path_params={"tokenId": created["token_id"]})
    assert status == 200 and data["data"]["deleted"] is True
    status, data = orch(REGISTER, created["token"], body=host_facts())
    assert status == 401 and data["error"]["code"] == "enrollment_token_revoked"


def test_revoke_used_token_conflicts(aws):
    created = create_enrollment_token()
    register_host(token=created["token"])
    status, _data = dash("DELETE /v1/hosts/enrollment-tokens/{tokenId}", path_params={"tokenId": created["token_id"]})
    assert status == 409


def test_token_project_restriction(aws):
    project_a = create_project(name="A")
    project_b = create_project(name="B")
    token = create_enrollment_token(project_ids=[project_a])["token"]
    host = register_host(token=token)
    assert host["config"]["supported_project_ids"] == [project_a]
    status, _data = dash(
        "PATCH /v1/hosts/{hostId}", path_params={"hostId": host["host_id"]}, body={"supported_project_ids": [project_b]}
    )
    assert status == 422


def test_cross_account_token_routes(aws):
    created = create_enrollment_token("user-a")
    status, data = dash("GET /v1/hosts/enrollment-tokens", "user-b")
    assert data["data"]["items"] == []
    status, data = dash(
        "DELETE /v1/hosts/enrollment-tokens/{tokenId}", "user-b", path_params={"tokenId": created["token_id"]}
    )
    assert status == 404
    status, data = dash("DELETE /v1/hosts/enrollment-tokens/{tokenId}", "user-b", path_params={"tokenId": "bogus"})
    assert status == 404
    # Project ids of another account cannot be put on a token.
    project_a = create_project("user-a")
    assert dash("POST /v1/hosts/enrollment-tokens", "user-b", body={"project_ids": [project_a]})[0] == 422
    # The host registered with user-a's token belongs to user-a only.
    host = register_host(token=created["token"])
    assert dash("GET /v1/hosts/{hostId}", "user-b", path_params={"hostId": host["host_id"]})[0] == 404
    assert dash("GET /v1/hosts", "user-b")[1]["data"]["items"] == []


def test_lookup_is_hashed(aws):
    from shared import db

    created = create_enrollment_token()
    item = db.platform_table().query(KeyConditionExpression=Key("pk").eq(f"ENROLLKEY#{created['token_id']}"))["Items"][
        0
    ]
    assert item["token_hash"] != created["token"] and len(item["token_hash"]) == 64


@pytest.mark.parametrize("version,compatible", [("0.4.9", False), ("0.5.0", True), ("1.0.0-beta.1", True)])
def test_version_compatibility(aws, version, compatible):
    host = register_host(orchestrator_version=version)
    assert host["config"]["version_compatible"] is compatible
