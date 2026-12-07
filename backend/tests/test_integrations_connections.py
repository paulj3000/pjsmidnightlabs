"""Integration engine: Trello connections, credentials, containers, bindings, disconnect, isolation."""

from __future__ import annotations

import json

import boto3
import pytest
from fake_trello import (
    API_KEY,
    APP_SECRET,
    TOKEN,
    connect,
    integ,
    process,
    standard_board,
)
from work_helpers import create_project

from backend_helpers import dash, drain
from integrations import credentials
from shared.config import get_settings

SECRETS = (API_KEY, TOKEN, APP_SECRET, "d" * 64)


def _scan_all() -> str:
    client = boto3.client("dynamodb", region_name="us-west-1")
    out = []
    for name in client.list_tables()["TableNames"]:
        out.extend(client.scan(TableName=name)["Items"])
    return json.dumps(out, default=str)


def _count(body: dict) -> int:
    data = body["data"]
    return len(data["items"] if isinstance(data, dict) else data)


def _assert_no_secret(text: str) -> None:
    for secret in SECRETS:
        assert secret not in text


def _bind(cid: str, pid: str, setup: dict, sub: str = "user-a", **extra):
    body = {
        "container_id": setup["board"]["id"],
        "project_id": pid,
        "list_status_map": {
            setup["lists"]["Backlog"]["id"]: "backlog",
            setup["lists"]["Doing"]["id"]: "in_development",
            setup["lists"]["Review"]["id"]: "code_review",
        },
        "label_priority_map": {setup["labels"]["Urgent"]["id"]: "critical"},
        "label_type_map": {setup["labels"]["Bug"]["id"]: "bug", setup["labels"]["Feature"]["id"]: "feature"},
        "status_sync_policy": "import_only",
        **extra,
    }
    return integ("POST", "/{connectionId}/bindings", sub, params={"connectionId": cid}, body=body)


def test_connect_verifies_discovers_and_never_stores_or_returns_credentials(trello, aws, log_lines):
    conn = connect()
    assert conn["provider"] == "trello" and conn["status"] == "active"
    assert conn["external_account"] == {"id": trello.me["id"], "username": "pml-user"}
    assert conn["capabilities"] == ["read", "webhooks"]  # token without write scope
    assert conn["write_enabled"] is False and conn["write_permissions"] == []
    assert conn["webhooks_enabled"] is True
    _assert_no_secret(json.dumps(conn))
    # the secret is in Secrets Manager under the documented name, nowhere else
    sm = boto3.client("secretsmanager", region_name="us-west-1")
    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    name = f"pml-test/integrations/{account_id}/{conn['connection_id']}"
    stored = json.loads(sm.get_secret_value(SecretId=name)["SecretString"])
    assert stored == {"api_key": API_KEY, "token": TOKEN, "app_secret": APP_SECRET}
    _assert_no_secret(_scan_all())
    # credentials travel only in the Authorization header, never in query strings
    for _method, url, headers in trello.raw_requests:
        if "/tokens/" not in url:
            assert TOKEN not in url and API_KEY not in url
        assert headers["Authorization"].startswith('OAuth oauth_consumer_key="')
    status, listing = integ("GET", "")
    assert status == 200 and [c["connection_id"] for c in listing["data"]["items"]] == [conn["connection_id"]]
    _assert_no_secret(json.dumps(listing))
    status, one = integ("GET", "/{connectionId}", params={"connectionId": conn["connection_id"]})
    assert status == 200 and one["data"]["connection_id"] == conn["connection_id"]
    _assert_no_secret(json.dumps(one))
    assert log_lines
    _assert_no_secret("\n".join(log_lines))


def test_connect_with_write_scope_discovers_write_capabilities(trello, aws):
    trello.add_token("e" * 64, trello.me["id"], write=True, expires="2027-01-01T00:00:00.000Z")
    conn = connect(token="e" * 64, app_secret=None)
    assert conn["capabilities"] == ["read", "create_item", "update_item", "move_item", "comment"]
    assert conn["webhooks_enabled"] is False  # no app secret: deliveries could not be verified
    assert conn["token_expires_at"] == "2027-01-01T00:00:00.000Z"


def test_connect_rejects_invalid_credentials_and_bad_input(trello, aws, log_lines):
    status, body = dash("POST /v1/integrations/trello", body={"name": "x", "api_key": API_KEY, "token": "f" * 64})
    assert status == 400 and body["error"]["code"] == "invalid_credentials"
    _assert_no_secret(json.dumps(body))
    status, body = dash("POST /v1/integrations/trello", body={"name": "x", "api_key": "bad key!", "token": TOKEN})
    assert status == 422
    assert "bad key" not in json.dumps(body) and TOKEN not in json.dumps(body)
    status, body = dash("POST /v1/integrations/trello", body={"name": "x", "token": TOKEN, "extra": 1})
    assert status == 422
    assert integ("GET", "")[1]["data"]["items"] == []
    assert log_lines
    _assert_no_secret("\n".join(log_lines))


def test_rate_limited_connect_is_503_with_retry_after(trello, aws):
    trello.rate_limited = 1
    status, body = dash(
        "POST /v1/integrations/trello", body={"name": "x", "api_key": API_KEY, "token": TOKEN, "app_secret": APP_SECRET}
    )
    assert status == 503 and body["error"]["code"] == "provider_rate_limited"


def test_patch_connection_write_flags_are_validated_and_audited(trello, aws):
    conn = connect()
    cid = conn["connection_id"]
    status, body = integ(
        "PATCH", "/{connectionId}", params={"connectionId": cid}, body={"write_permissions": ["comment"]}
    )
    assert status == 422  # not a discovered capability of this token
    status, body = integ(
        "PATCH", "/{connectionId}", params={"connectionId": cid}, body={"write_permissions": ["delete_item"]}
    )
    assert status == 422
    status, body = integ(
        "PATCH", "/{connectionId}", params={"connectionId": cid}, body={"write_enabled": True, "expected_version": 1}
    )
    assert status == 200 and body["data"]["write_enabled"] is True and body["data"]["version"] == 2
    status, body = integ(
        "PATCH", "/{connectionId}", params={"connectionId": cid}, body={"name": "Renamed", "expected_version": 1}
    )
    assert status == 409 and body["error"]["code"] == "version_conflict"
    status, audit = dash("GET /v1/audit")
    assert any(e["action"] == "integration.settings_changed" for e in audit["data"]["items"])


def test_auto_sync_toggles_reconciler_index(trello, aws):
    from integrations import processor

    conn = connect()
    assert processor.active_connections() == []
    integ("PATCH", "/{connectionId}", params={"connectionId": conn["connection_id"]}, body={"auto_sync": True})
    active = processor.active_connections()
    assert [a["gsi1sk"] for a in active] == [conn["connection_id"]]
    result = processor.reconcile_handler({}, None)
    assert result == {"connections": 1}
    records = drain(aws, "integration_queue_url")
    assert [json.loads(r["body"])["type"] for r in records] == ["reconcile"]
    integ("PATCH", "/{connectionId}", params={"connectionId": conn["connection_id"]}, body={"auto_sync": False})
    assert processor.active_connections() == []


def test_rotate_credentials_verifies_first_and_keeps_secret_out_of_storage(trello, aws, log_lines):
    conn = connect()
    cid = conn["connection_id"]
    new_token = "d" * 64
    status, body = integ("POST", "/{connectionId}/credentials", params={"connectionId": cid}, body={"token": new_token})
    assert status == 400 and body["error"]["code"] == "invalid_credentials"  # unknown token: nothing changes
    other = trello.add_member("someone-else")
    trello.add_token(new_token, other["id"], write=True)
    status, body = integ("POST", "/{connectionId}/credentials", params={"connectionId": cid}, body={"token": new_token})
    assert status == 409 and body["error"]["code"] == "account_mismatch"
    trello.tokens[new_token]["member"] = trello.me["id"]
    status, body = integ("POST", "/{connectionId}/credentials", params={"connectionId": cid}, body={"token": new_token})
    assert status == 200, body
    assert "comment" in body["data"]["capabilities"]
    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    assert credentials.read(account_id, cid, fresh=True)["token"] == new_token
    _assert_no_secret(json.dumps(body))
    _assert_no_secret(_scan_all())
    assert log_lines
    _assert_no_secret("\n".join(log_lines))


def test_containers_and_container_detail(trello, aws):
    setup = standard_board(trello)
    trello.add_board("Someone else's board")["_members"].clear()
    conn = connect()
    cid = conn["connection_id"]
    status, body = integ("GET", "/{connectionId}/containers", params={"connectionId": cid})
    assert status == 200
    assert [b["name"] for b in body["data"]["items"]] == ["Product Board"]
    params = {"connectionId": cid, "containerId": setup["board"]["id"]}
    status, body = integ("GET", "/{connectionId}/containers/{containerId}", params=params)
    assert status == 200
    detail = body["data"]
    assert [lst["name"] for lst in detail["lists"]] == ["Backlog", "Doing", "Review", "Done"]
    assert {lbl["name"] for lbl in detail["labels"]} == {"Bug", "Urgent", "Feature"}
    assert {m["username"] for m in detail["members"]} == {"pml-user", "dana"}
    assert detail["custom_fields"] == [{"id": setup["field"]["id"], "name": "Estimate", "type": "number"}]
    status, _ = integ("GET", "/{connectionId}/containers/{containerId}", params={**params, "containerId": "nope!"})
    assert status == 404


def test_binding_validation_and_crud(trello, aws):
    setup = standard_board(trello)
    pid = create_project()
    cid = connect()["connection_id"]
    status, body = _bind(cid, pid, setup, list_status_map={setup["lists"]["Done"]["id"]: "completed"})
    assert status == 422  # a sync can never complete a task
    status, body = _bind(cid, pid, setup, label_priority_map={"ffffffffffffffffffffffff": "high"})
    assert status == 422
    status, body = _bind(cid, pid, setup, completion_lists=[setup["lists"]["Done"]["id"]])
    assert status == 422  # completion lists must also be allowed move lists
    status, body = _bind(cid, pid, setup)
    assert status == 201, body
    binding = body["data"]
    assert binding["container_name"] == "Product Board" and binding["webhook_id"]
    assert binding["field_ownership"]["title"] == "external" and binding["last_sync"]["status"] == "queued"
    assert trello.webhooks[binding["webhook_id"]]["callbackURL"].endswith(f"/v1/integrations/trello/webhooks/{cid}")
    status, body = _bind(cid, pid, setup)
    assert status == 409 and body["error"]["code"] == "already_bound"
    params = {"connectionId": cid, "bindingId": binding["binding_id"]}
    status, body = integ(
        "PATCH",
        "/{connectionId}/bindings/{bindingId}",
        params=params,
        body={"field_ownership": {"title": "shared"}, "expected_version": 1},
    )
    assert status == 200 and body["data"]["field_ownership"]["title"] == "shared" and body["data"]["version"] == 2
    status, body = integ("GET", "/{connectionId}/bindings", params={"connectionId": cid})
    assert [b["binding_id"] for b in body["data"]["items"]] == [binding["binding_id"]]
    status, body = integ("POST", "/{connectionId}/bindings/{bindingId}/sync", params=params)
    assert status == 202 and body["data"]["type"] == "manual" and body["data"]["status"] == "queued"
    process(aws)
    status, body = integ("GET", "/{connectionId}/sync-runs", params={"connectionId": cid})
    runs = body["data"]["items"]
    assert {r["type"] for r in runs} == {"initial", "manual"}, runs
    assert all(r["status"] == "succeeded" for r in runs), json.dumps(runs)
    status, body = integ("DELETE", "/{connectionId}/bindings/{bindingId}", params=params)
    assert status == 200 and body["data"] == {"deleted": True}
    assert trello.webhooks == {}
    # the imported tasks stay
    status, tasks = dash("GET /v1/projects/{projectId}/tasks", path_params={"projectId": pid})
    assert _count(tasks) == 2


def test_webhook_registration_uses_head_check(trello, aws):
    from fake_trello import webhook_event

    from integrations import webhook

    setup = standard_board(trello)
    pid = create_project()
    cid = connect()["connection_id"]
    seen = []

    def head(url):
        seen.append(url)
        resp = webhook.handler(webhook_event(url.rsplit("/", 1)[1], method="HEAD"), None)
        return resp["statusCode"]

    trello.head_check = head
    status, body = _bind(cid, pid, setup)
    assert status == 201 and body["data"]["webhook_id"]
    assert seen == [f"https://hooks.pml.test/v1/integrations/trello/webhooks/{cid}"]


def test_disconnect_removes_webhooks_schedules_secret_deletion_and_keeps_tasks(trello, aws):
    setup = standard_board(trello)
    pid = create_project()
    cid = connect()["connection_id"]
    assert _bind(cid, pid, setup)[0] == 201
    process(aws)
    assert len(trello.webhooks) == 1
    status, body = integ("POST", "/{connectionId}/disconnect", params={"connectionId": cid})
    assert status == 200 and body["data"]["status"] == "disconnected"
    assert body["data"]["write_enabled"] is False and body["data"]["auto_sync"] is False
    assert trello.webhooks == {}
    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    sm = boto3.client("secretsmanager", region_name="us-west-1")
    described = sm.describe_secret(SecretId=f"pml-test/integrations/{account_id}/{cid}")
    assert described.get("DeletedDate") is not None
    with pytest.raises(credentials.CredentialsUnavailable):
        credentials.read(account_id, cid, fresh=True)
    status, tasks = dash("GET /v1/projects/{projectId}/tasks", path_params={"projectId": pid})
    assert _count(tasks) == 2
    # a disconnected connection cannot sync or be re-enabled
    status, body = integ("GET", "/{connectionId}/containers", params={"connectionId": cid})
    assert status == 409 and body["error"]["code"] == "connection_disconnected"
    status, body = integ("PATCH", "/{connectionId}", params={"connectionId": cid}, body={"write_enabled": True})
    assert status == 409
    status, audit = dash("GET /v1/audit")
    assert any(e["action"] == "integration.disconnected" for e in audit["data"]["items"])


def test_cross_account_isolation_on_every_route(trello, aws):
    setup = standard_board(trello)
    pid = create_project()
    conn = connect()
    cid = conn["connection_id"]
    status, body = _bind(cid, pid, setup)
    bid = body["data"]["binding_id"]
    process(aws)
    create_project("user-b", "B project")
    params = {"connectionId": cid, "bindingId": bid, "containerId": setup["board"]["id"]}
    routes = [
        ("GET", "/{connectionId}", None),
        ("PATCH", "/{connectionId}", {"write_enabled": True}),
        ("POST", "/{connectionId}/credentials", {"token": TOKEN}),
        ("POST", "/{connectionId}/disconnect", {}),
        ("GET", "/{connectionId}/containers", None),
        ("GET", "/{connectionId}/containers/{containerId}", None),
        ("GET", "/{connectionId}/bindings", None),
        ("POST", "/{connectionId}/bindings", {"container_id": setup["board"]["id"], "project_id": pid}),
        ("GET", "/{connectionId}/bindings/{bindingId}", None),
        ("PATCH", "/{connectionId}/bindings/{bindingId}", {"import_comments": False}),
        ("DELETE", "/{connectionId}/bindings/{bindingId}", None),
        ("POST", "/{connectionId}/bindings/{bindingId}/sync", {}),
        ("GET", "/{connectionId}/sync-runs", None),
    ]
    for method, path, payload in routes:
        kwargs = {"body": payload} if payload is not None else {}
        status, body = integ(method, path, "user-b", params=params, **kwargs)
        assert status == 404, (method, path, body)
    assert integ("GET", "", "user-b")[1]["data"]["items"] == []
    # user-b cannot bind user-a's project either, even through their own connection
    trello.add_token("9" * 64, trello.me["id"])
    cid_b = connect("user-b", token="9" * 64)["connection_id"]
    status, _ = _bind(cid_b, pid, setup, sub="user-b")
    assert status == 404
    # user-a's data is untouched
    assert integ("GET", "/{connectionId}", params={"connectionId": cid})[1]["data"]["status"] == "active"


def test_settings_defaults():
    settings = get_settings()
    assert settings.integration_secret_prefix in ("pml", "pml-test")
