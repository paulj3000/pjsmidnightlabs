"""Orchestrator API authentication: host credentials, replay protection, rotation, revocation."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from backend_helpers import dash, make_key, send_report
from orch_helpers import ORCH, account_id_for, heartbeat, orch, orch_event, register_host

CONFIG = f"GET {ORCH}/config"
HEARTBEAT = f"POST {ORCH}/heartbeat"
ROTATE = f"POST {ORCH}/credentials/rotate"


def test_config_with_host_credential(aws):
    host = register_host()
    status, data = orch(CONFIG, host["credential"])
    assert status == 200
    assert data["data"]["host_id"] == host["host_id"]
    assert data["data"]["execution_allowed"] is False
    assert data["data"]["config_version"] == host["config"]["config_version"]


@pytest.mark.parametrize(
    "credential,code",
    [
        (None, "missing_host_credential"),
        ("pmlh_short", "invalid_host_credential"),
        ("pmlh_" + "a" * 20 + "_" + "B" * 43, "invalid_host_credential"),
        ("eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2ln", "invalid_host_credential"),
    ],
)
def test_bad_credentials(aws, credential, code):
    register_host()
    status, data = orch(CONFIG, credential)
    assert status == 401 and data["error"]["code"] == code


def test_tampered_secret_rejected(aws):
    credential = register_host()["credential"]
    tampered = credential[:-1] + ("A" if credential[-1] != "A" else "B")
    assert orch(CONFIG, tampered)[0] == 401


def test_reporting_key_rejected_on_host_api(aws):
    register_host()
    key = make_key(account_id_for())["api_key"]
    status, data = orch(CONFIG, key)
    assert status == 401 and data["error"]["code"] == "reporting_key_rejected"
    status, data = orch(CONFIG, None, headers={"x-api-key": key})
    assert status == 401


def test_enrollment_token_rejected_on_host_routes(aws):
    from orch_helpers import create_enrollment_token

    token = create_enrollment_token()["token"]
    assert orch(CONFIG, token)[0] == 401


def test_cognito_claims_rejected(aws):
    from backend_helpers import claims
    from orchestrator_api import handler

    credential = register_host()["credential"]
    event = orch_event(CONFIG, credential)
    event["requestContext"]["authorizer"] = {"jwt": {"claims": claims("user-a"), "scopes": None}}
    assert handler.handler(event, None)["statusCode"] == 401
    event = orch_event(CONFIG, None)
    event["requestContext"]["authorizer"] = {"jwt": {"claims": claims("user-a"), "scopes": None}}
    assert handler.handler(event, None)["statusCode"] == 401


def test_host_credential_rejected_by_report_endpoint(aws):
    credential = register_host()["credential"]
    result = send_report(credential, {"agent": "a", "message": "hi"})
    assert result["http_status"] == 401
    # Also when sent as a bearer token.
    result = send_report(None, {"agent": "a", "message": "hi"}, headers={"authorization": f"Bearer {credential}"})
    assert result["http_status"] == 401


def test_replay_duplicate_request_id(aws):
    credential = register_host()["credential"]
    rid = str(uuid.uuid4())
    assert orch(HEARTBEAT, credential, body={}, request_id=rid)[0] == 200
    status, data = orch(HEARTBEAT, credential, body={}, request_id=rid)
    assert status == 409 and data["error"]["code"] == "duplicate_request"


def test_request_ids_are_per_host(aws):
    first = register_host()["credential"]
    second = register_host(hostname="build-02")["credential"]
    rid = str(uuid.uuid4())
    assert orch(HEARTBEAT, first, body={}, request_id=rid)[0] == 200
    assert orch(HEARTBEAT, second, body={}, request_id=rid)[0] == 200


@pytest.mark.parametrize("skew", [-301, 301, -3600])
def test_stale_timestamp_rejected(aws, skew):
    credential = register_host()["credential"]
    status, data = orch(HEARTBEAT, credential, body={}, skew_seconds=skew)
    assert status == 401 and data["error"]["code"] == "stale_request"


def test_missing_or_invalid_replay_headers(aws):
    credential = register_host()["credential"]
    status, data = orch(HEARTBEAT, credential, body={}, headers={"x-pml-request-id": ""})
    assert status == 400 and data["error"]["code"] == "missing_request_id"
    status, data = orch(HEARTBEAT, credential, body={}, request_id="not-a-uuid")
    assert status == 400 and data["error"]["code"] == "invalid_request_id"
    status, data = orch(HEARTBEAT, credential, body={}, timestamp="yesterday")
    assert status == 400 and data["error"]["code"] == "invalid_timestamp"
    status, data = orch(HEARTBEAT, credential, body={}, headers={"x-pml-timestamp": ""})
    assert status == 400 and data["error"]["code"] == "missing_timestamp"


def test_check_request_idempotent_mode_and_double_call(aws):
    from orchestrator_api import auth

    host = register_host()
    ctx = auth.HostContext(account_id=account_id_for(), host_id=host["host_id"], key_id="k")
    event = orch_event(HEARTBEAT, host["credential"])
    rid = auth.check_request(event, ctx)
    assert auth.check_request(event, ctx) == rid  # same event: no-op
    again = orch_event(HEARTBEAT, host["credential"], request_id=rid)
    assert auth.check_request(again, ctx, idempotent=True) == rid
    with pytest.raises(auth.ApiError) as err:
        auth.check_request(orch_event(HEARTBEAT, host["credential"], request_id=rid), ctx)
    assert err.value.status == 409


def test_revoked_credentials(aws):
    host = register_host()
    status, _ = dash("POST /v1/hosts/{hostId}/revoke-credentials", path_params={"hostId": host["host_id"]})
    assert status == 200
    status, data = orch(CONFIG, host["credential"])
    assert status == 401 and data["error"]["code"] == "host_credential_revoked"


def test_rotation_grace_period(aws, monkeypatch):
    from hosts import credentials
    from orchestrator_api import auth

    host = register_host()
    old = host["credential"]
    status, data = orch(ROTATE, old)
    assert status == 200
    new = data["data"]["credential"]
    assert new.startswith("pmlh_") and new != old
    assert data["data"]["expires_previous_at"]
    # Both work during the grace period.
    assert orch(CONFIG, old)[0] == 200
    assert orch(CONFIG, new)[0] == 200
    # The superseded key cannot rotate again.
    status, data = orch(ROTATE, old)
    assert status == 409 and data["error"]["code"] == "credential_superseded"
    # After 15 minutes the old key stops working; the new one keeps working.
    later = credentials.now() + timedelta(seconds=901)
    monkeypatch.setattr(credentials, "now", lambda: later)
    monkeypatch.setattr(auth, "now", lambda: later)
    status, data = orch(CONFIG, old, skew_seconds=901)
    assert status == 401 and data["error"]["code"] == "host_credential_expired"
    assert orch(CONFIG, new, skew_seconds=901)[0] == 200
    # Plaintexts are never stored.
    from shared import db

    stored = str(db.platform_table().scan()["Items"])
    assert old not in stored and new not in stored


def test_rotation_audited(aws):
    host = register_host()
    orch(ROTATE, host["credential"])
    _status, audit = dash("GET /v1/hosts/{hostId}/audit", path_params={"hostId": host["host_id"]})
    assert "host.credential_rotated" in [a["action"] for a in audit["data"]["items"]]
    assert host["credential"] not in str(audit)


def test_unregister_revokes(aws):
    host = register_host()
    status, data = orch(f"POST {ORCH}/unregister", host["credential"], body={})
    assert status == 200 and data["data"]["status"] == "deregistered"
    assert orch(CONFIG, host["credential"])[0] == 401
    detail = dash("GET /v1/hosts/{hostId}", path_params={"hostId": host["host_id"]})[1]["data"]
    assert detail["status"] == "disabled" and detail["enabled"] is False


def test_host_only_acts_on_itself_and_account(aws):
    a = register_host("user-a")
    b = register_host("user-b")
    assert orch(CONFIG, a["credential"])[1]["data"]["host_id"] == a["host_id"]
    assert orch(CONFIG, b["credential"])[1]["data"]["host_id"] == b["host_id"]
    heartbeat(a["credential"], cpu_percent=55.0)
    assert dash("GET /v1/hosts/{hostId}", "user-b", path_params={"hostId": a["host_id"]})[0] == 404
    detail_b = dash("GET /v1/hosts/{hostId}", "user-b", path_params={"hostId": b["host_id"]})[1]["data"]
    assert detail_b["utilization"]["cpu_percent"] is None


def test_disabled_host_cannot_claim_but_can_heartbeat(aws, monkeypatch):
    from backend_helpers import body as response_body
    from orchestrator_api import handler

    calls = []
    monkeypatch.setitem(handler.ROUTES, f"POST {ORCH}/jobs/claim", lambda event, ctx: calls.append(ctx) or {})
    host = register_host()
    dash("PATCH /v1/hosts/{hostId}", path_params={"hostId": host["host_id"]}, body={"enabled": False})
    assert heartbeat(host["credential"])[0] == 200
    resp = handler.handler(orch_event(f"POST {ORCH}/jobs/claim", host["credential"], body={"max_jobs": 1}), None)
    assert resp["statusCode"] == 403 and response_body(resp)["error"]["code"] == "host_disabled"
    assert calls == []


def test_body_size_cap(aws):
    credential = register_host()["credential"]
    status, _data = orch(HEARTBEAT, credential, body="{" + " " * (70 * 1024) + "}")
    assert status == 413


def test_unknown_route(aws):
    assert orch(f"POST {ORCH}/shell", None)[0] == 404


def test_authorization_never_logged(aws, capsys, caplog):
    host = register_host()
    orch(CONFIG, host["credential"])
    orch(CONFIG, host["credential"][:-2] + "zz")
    orch(HEARTBEAT, host["credential"], body={"bogus": True})
    output = capsys.readouterr().out + capsys.readouterr().err + caplog.text
    secret = host["credential"].split("_", 2)[2]
    assert secret not in output and secret[:-2] not in output
