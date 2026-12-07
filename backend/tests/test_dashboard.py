import json
from datetime import UTC, datetime, timedelta

import pytest

from backend_helpers import api_event, body, drain_queue, report_event, sqs_event
from dashboard import handler as dashboard
from ingestion import handler as ingestion
from processor import handler as processor
from shared.ids import ulid
from shared.pagination import encode_cursor
from test_processor import envelope, record


def call(route, sub="user-a", **kw):
    resp = dashboard.handler(api_event(route, sub, **kw), None)
    return resp["statusCode"], body(resp)


def new_key(sub="user-a", name="Key"):
    status, data = call("POST /v1/api-keys", sub, body={"name": name})
    assert status == 201
    return data["data"]


def report(api_key, agent, message, data=None):
    payload = {"agent": agent, "message": message}
    if data is not None:
        payload["data"] = data
    resp = ingestion.handler(report_event(payload, api_key), None)
    assert resp["statusCode"] == 202, resp["body"]
    return body(resp)["message_id"]


def flush(aws):
    assert processor.handler(sqs_event(drain_queue(aws)), None) == {"batchItemFailures": []}


def test_requires_authentication(aws):
    resp = dashboard.handler(api_event("GET /v1/account", None), None)
    assert resp["statusCode"] == 401


@pytest.mark.parametrize(
    "overrides,code",
    [
        ({"token_use": "id"}, "invalid_token"),
        ({"client_id": "someone-else"}, "invalid_token"),
        ({"iss": "https://evil.example.com"}, "invalid_token"),
        ({"exp": "1000"}, "token_expired"),
        ({"exp": "soon"}, "invalid_token"),
        ({"sub": ""}, "invalid_token"),
    ],
)
def test_claims_validation(aws, overrides, code):
    resp = dashboard.handler(api_event("GET /v1/account", "user-a", claim_overrides=overrides), None)
    assert resp["statusCode"] == 401
    assert body(resp)["error"]["code"] == code


def test_unknown_route(aws):
    assert dashboard.handler(api_event("GET /v1/nope", "user-a"), None)["statusCode"] == 404


def test_account_lazy_provisioning_and_patch(aws):
    status, data = call("GET /v1/account")
    assert status == 200 and data["success"] is True
    account_id = data["data"]["account_id"]
    assert call("GET /v1/account")[1]["data"]["account_id"] == account_id
    status, data = call("PATCH /v1/account", body={"display_name": "Paul", "preferences": {"freshness_minutes": 5}})
    assert status == 200 and data["data"]["display_name"] == "Paul"
    assert call("PATCH /v1/account", body={"status": "admin"})[0] == 422
    assert call("PATCH /v1/account", body="{bad")[0] == 400


def test_full_flow_and_dashboard(aws):
    key = new_key(name="LAI Orchestrator")
    assert key["api_key"].startswith("pml_live_")
    report(key["api_key"], "LAI-15", "Agent started", {"project": "Learning Adventure Island", "status": "running"})
    report(
        key["api_key"],
        "LAI-15",
        "Platforming QA completed",
        {"project": "Learning Adventure Island", "ticket": "LAI-JMP-06", "status": "released", "steps": 107},
    )
    report(key["api_key"], "Stocks-03", "Paper trading analysis completed", {"symbols_analyzed": 150})
    flush(aws)

    status, data = call("GET /v1/dashboard")
    assert status == 200
    d = data["data"]
    assert d["totals"]["agents"] == 2
    assert d["totals"]["recently_reporting"] == 2
    assert d["totals"]["messages_today"] == 3
    assert d["totals"]["messages_last_24h"] == 3
    assert d["totals"]["active_api_keys"] == 1
    assert len(d["recent_messages"]) == 3
    lai = next(a for a in d["agents"] if a["agent_name"] == "LAI-15")
    assert lai["latest_status"] == "released"
    assert lai["latest_project"] == "Learning Adventure Island"
    assert lai["message_count"] == 2
    assert lai["latest_data"]["ticket"] == "LAI-JMP-06"
    assert lai["freshness"] == "recent"

    status, data = call("GET /v1/agents")
    assert status == 200 and len(data["data"]["items"]) == 2
    assert data["data"]["facets"]["projects"] == ["Learning Adventure Island"]
    agent_id = lai["agent_id"]

    status, data = call("GET /v1/agents/{agentId}", path_params={"agentId": agent_id})
    assert status == 200 and data["data"]["agent_name"] == "LAI-15"

    status, data = call("GET /v1/agents/{agentId}/messages", path_params={"agentId": agent_id})
    items = data["data"]["items"]
    assert [m["message"] for m in items] == ["Platforming QA completed", "Agent started"]
    assert items[0]["data"]["steps"] == 107

    status, data = call("GET /v1/messages/{messageId}", path_params={"messageId": items[0]["message_id"]})
    assert status == 200 and data["data"]["agent_name"] == "LAI-15"


def test_agents_filtering_and_sorting(aws):
    key = new_key()
    report(key["api_key"], "Alpha", "a1", {"project": "P1", "status": "ok"})
    report(key["api_key"], "Beta", "b1", {"project": "P2", "status": "failed"})
    report(key["api_key"], "Beta", "b2", {"project": "P2", "status": "failed"})
    report(key["api_key"], "Gamma", "g1")
    flush(aws)
    names = lambda d: [a["agent_name"] for a in d["data"]["items"]]  # noqa: E731
    assert names(call("GET /v1/agents", query={"q": "alp"})[1]) == ["Alpha"]
    assert names(call("GET /v1/agents", query={"project": "P2"})[1]) == ["Beta"]
    assert names(call("GET /v1/agents", query={"status": "ok"})[1]) == ["Alpha"]
    assert names(call("GET /v1/agents", query={"sort": "message_count"})[1])[0] == "Beta"
    assert names(call("GET /v1/agents", query={"sort": "name"})[1]) == ["Alpha", "Beta", "Gamma"]
    assert names(call("GET /v1/agents", query={"sort": "name", "order": "desc"})[1]) == ["Gamma", "Beta", "Alpha"]
    assert call("GET /v1/agents", query={"sort": "evil"})[0] == 400

    page1 = call("GET /v1/agents", query={"sort": "name", "limit": "2"})[1]
    assert names(page1) == ["Alpha", "Beta"] and page1["pagination"]["total"] == 3
    page2 = call("GET /v1/agents", query={"sort": "name", "limit": "2", "cursor": page1["pagination"]["next_cursor"]})
    assert names(page2[1]) == ["Gamma"] and page2[1]["pagination"]["next_cursor"] is None


def test_messages_pagination_filters_and_dates(aws):
    acct = call("GET /v1/account")[1]["data"]
    key = new_key()
    base = datetime(2026, 3, 1, tzinfo=UTC)
    recs = []
    for i in range(12):
        env = envelope(
            acct["account_id"],
            key["key_id"],
            agent="A" if i % 2 else "B",
            message=f"Message {i}",
            data={"project": "even" if i % 2 == 0 else "odd"},
            at=base + timedelta(hours=i),
        )
        recs.append(record(env))
    processor.handler(sqs_event(recs), None)

    seen = []
    cursor = None
    while True:
        query = {"limit": "5"}
        if cursor:
            query["cursor"] = cursor
        data = call("GET /v1/messages", query=query)[1]
        seen.extend(m["message"] for m in data["data"]["items"])
        cursor = data["pagination"]["next_cursor"]
        if not cursor:
            break
    assert seen == [f"Message {i}" for i in range(11, -1, -1)]

    asc = call("GET /v1/messages", query={"order": "asc", "limit": "3"})[1]
    assert [m["message"] for m in asc["data"]["items"]] == ["Message 0", "Message 1", "Message 2"]

    ranged = call(
        "GET /v1/messages",
        query={
            "from": (base + timedelta(hours=2)).isoformat(),
            "to": (base + timedelta(hours=4, minutes=1)).isoformat(),
        },
    )[1]
    assert sorted(m["message"] for m in ranged["data"]["items"]) == ["Message 2", "Message 3", "Message 4"]

    text = call("GET /v1/messages", query={"q": "MESSAGE 1"})[1]
    assert sorted(m["message"] for m in text["data"]["items"]) == ["Message 1", "Message 10", "Message 11"]
    assert text["pagination"]["search_scope"] == "server"

    project = call("GET /v1/messages", query={"project": "odd", "limit": "100"})[1]
    assert len(project["data"]["items"]) == 6

    agent_a = call("GET /v1/agents", query={"q": "a"})[1]["data"]["items"]
    agent_a_id = next(a["agent_id"] for a in agent_a if a["agent_name"] == "A")
    by_agent = call("GET /v1/messages", query={"agent_id": agent_a_id, "limit": "100"})[1]
    assert len(by_agent["data"]["items"]) == 6

    # Filtered pagination across pages.
    page = call("GET /v1/messages", query={"project": "even", "limit": "4"})[1]
    assert len(page["data"]["items"]) == 4
    rest = call(
        "GET /v1/messages", query={"project": "even", "limit": "4", "cursor": page["pagination"]["next_cursor"]}
    )[1]
    assert len(rest["data"]["items"]) == 2

    for bad in [
        {"from": "nope"},
        {"order": "sideways"},
        {"cursor": "garbage!"},
        {"limit": "1000"},
        {"from": base.isoformat(), "to": (base - timedelta(days=1)).isoformat()},
        {"agent_id": "x"},
    ]:
        assert call("GET /v1/messages", query=bad)[0] == 400


def test_account_isolation(aws):
    key_a = new_key("user-a")
    key_b = new_key("user-b")
    report(key_a["api_key"], "Secret-Agent", "classified")
    report(key_b["api_key"], "B-Agent", "hello")
    flush(aws)

    a_agents = call("GET /v1/agents", "user-a")[1]["data"]["items"]
    b_agents = call("GET /v1/agents", "user-b")[1]["data"]["items"]
    assert [x["agent_name"] for x in a_agents] == ["Secret-Agent"]
    assert [x["agent_name"] for x in b_agents] == ["B-Agent"]
    a_agent_id = a_agents[0]["agent_id"]
    a_msg_id = call("GET /v1/messages", "user-a")[1]["data"]["items"][0]["message_id"]

    # User B cannot read A's agent, messages, or keys by ID.
    assert call("GET /v1/agents/{agentId}", "user-b", path_params={"agentId": a_agent_id})[0] == 404
    assert call("GET /v1/agents/{agentId}/messages", "user-b", path_params={"agentId": a_agent_id})[0] == 404
    assert call("GET /v1/messages/{messageId}", "user-b", path_params={"messageId": a_msg_id})[0] == 404
    assert call("GET /v1/messages", "user-b", query={"agent_id": a_agent_id})[1]["data"]["items"] == []
    assert call("DELETE /v1/api-keys/{keyId}", "user-b", path_params={"keyId": key_a["key_id"]})[0] == 404
    assert call("POST /v1/api-keys/{keyId}/rotate", "user-b", path_params={"keyId": key_a["key_id"]})[0] == 404
    b_keys = call("GET /v1/api-keys", "user-b")[1]["data"]["items"]
    assert [k["key_id"] for k in b_keys] == [key_b["key_id"]]

    # A cursor built from A's message cannot expose A's data to B.
    forged = encode_cursor("msg", ulid(datetime(2099, 1, 1, tzinfo=UTC)))
    resp = call("GET /v1/messages", "user-b", query={"cursor": forged})[1]
    assert all(m["agent_name"] != "Secret-Agent" for m in resp["data"]["items"])
    dash_b = json.dumps(call("GET /v1/dashboard", "user-b")[1])
    assert "Secret-Agent" not in dash_b and "classified" not in dash_b


def test_api_key_routes(aws):
    created = new_key(name="GitHub CI Pipeline")
    listed = call("GET /v1/api-keys")[1]["data"]["items"]
    assert listed[0]["name"] == "GitHub CI Pipeline" and "api_key" not in listed[0]
    status, rotated = call("POST /v1/api-keys/{keyId}/rotate", path_params={"keyId": created["key_id"]})
    assert status == 200 and rotated["data"]["api_key"] != created["api_key"]
    status, revoked = call("DELETE /v1/api-keys/{keyId}", path_params={"keyId": rotated["data"]["key_id"]})
    assert status == 200 and revoked["data"]["status"] == "revoked"
    assert call("POST /v1/api-keys", body={"name": ""})[0] == 422
    assert call("POST /v1/api-keys", body="x" * 20000)[0] == 413


def test_suspended_account_cannot_create_keys(aws):
    import boto3

    acct = call("GET /v1/account")[1]["data"]
    boto3.resource("dynamodb").Table("pml-accounts").update_item(
        Key={"pk": f"ACCOUNT#{acct['account_id']}"},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "suspended"},
    )
    assert call("POST /v1/api-keys", body={"name": "x"})[0] == 403


def test_dashboard_freshness_override(aws):
    acct = call("GET /v1/account")[1]["data"]
    key = new_key()
    old = envelope(acct["account_id"], key["key_id"], agent="Old", at=datetime.now(UTC) - timedelta(hours=3))
    processor.handler(sqs_event([record(old)]), None)
    d = call("GET /v1/dashboard", query={"freshness_minutes": "60"})[1]["data"]
    assert d["totals"]["not_recently_reporting"] == 1
    d = call("GET /v1/dashboard", query={"freshness_minutes": "600"})[1]["data"]
    assert d["totals"]["recently_reporting"] == 1
    assert call("GET /v1/dashboard", query={"freshness_minutes": "0"})[0] == 400
    assert call("GET /v1/dashboard", query={"freshness_minutes": "x"})[0] == 400
