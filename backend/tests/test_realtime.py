"""Real-time change hints: single-use tickets, account-bound connections, best-effort publishing."""

from __future__ import annotations

import json
import time

import pytest
from botocore.exceptions import ClientError

from accounts.service import find_account_id_for_user
from activity.service import record_activity
from backend_helpers import dash
from realtime import service as rt
from shared import db


class FakeManagement:
    def __init__(self, gone: set[str] | None = None):
        self.posts: list[tuple[str, dict]] = []
        self.gone = gone or set()

    def post_to_connection(self, ConnectionId, Data):
        if ConnectionId in self.gone:
            raise ClientError(
                {"Error": {"Code": "GoneException"}, "ResponseMetadata": {"HTTPStatusCode": 410}}, "PostToConnection"
            )
        self.posts.append((ConnectionId, json.loads(Data)))


@pytest.fixture
def management(monkeypatch):
    fake = FakeManagement()
    monkeypatch.setenv("REALTIME_ENDPOINT", "https://ws.example.test/prod")
    monkeypatch.setattr(rt, "_management_client", lambda endpoint: fake)
    return fake


def connect(ticket: str, connection_id: str) -> int:
    event = {"requestContext": {"routeKey": "$connect", "connectionId": connection_id}}
    event["queryStringParameters"] = {"ticket": ticket}
    return rt.ws_handler(event, None)["statusCode"]


def ticket_for(sub: str = "user-a") -> str:
    status, body = dash("POST /v1/realtime/ticket", sub)
    assert status == 201
    assert body["data"]["expires_in"] == rt.TICKET_TTL_SECONDS
    return body["data"]["ticket"]


def test_ticket_is_single_use_and_binds_the_account(aws, management):
    ticket = ticket_for()
    account_id = find_account_id_for_user("user-a")
    assert connect(ticket, "conn-1") == 200
    assert connect(ticket, "conn-2") == 401  # already used
    assert connect("not-a-real-ticket-0000000000", "conn-3") == 401
    assert rt._connections(account_id) == ["conn-1"]
    # The ticket itself is never stored, only its hash.
    item = db.platform_table().get_item(Key={"pk": "WSCONN#conn-1", "sk": "CONN"})["Item"]
    assert item["account_id"] == account_id and ticket not in json.dumps(item, default=str)


def test_expired_ticket_is_rejected(aws, management, monkeypatch):
    ticket = ticket_for()
    real = time.time
    monkeypatch.setattr(rt.time, "time", lambda: real() + rt.TICKET_TTL_SECONDS + 5)
    assert connect(ticket, "conn-late") == 401


def test_activity_publishes_hints_only_to_the_owning_account(aws, management):
    assert connect(ticket_for("user-a"), "conn-a") == 200
    assert connect(ticket_for("user-b"), "conn-b") == 200
    account_a = find_account_id_for_user("user-a")
    record_activity(account_a, type="agent.message", title="Builder: hello")
    assert [c for c, _ in management.posts] == ["conn-a"]
    hint = management.posts[0][1]
    assert hint["type"] == "changed"
    assert {"activity", "agents", "dashboard"} <= set(hint["topics"])
    # Hints carry no customer data.
    assert "hello" not in json.dumps(hint) and "Builder" not in json.dumps(hint)


def test_gone_connections_are_removed(aws, management):
    assert connect(ticket_for(), "conn-gone") == 200
    account_id = find_account_id_for_user("user-a")
    management.gone.add("conn-gone")
    assert rt.publish(account_id, {"qa"}) == 0
    assert rt._connections(account_id) == []


def test_disconnect_removes_the_connection(aws, management):
    assert connect(ticket_for(), "conn-x") == 200
    account_id = find_account_id_for_user("user-a")
    rt.ws_handler({"requestContext": {"routeKey": "$disconnect", "connectionId": "conn-x"}}, None)
    assert rt._connections(account_id) == []


def test_publish_is_a_no_op_without_an_endpoint(aws, monkeypatch):
    monkeypatch.delenv("REALTIME_ENDPOINT", raising=False)
    dash("GET /v1/account")
    assert rt.publish(find_account_id_for_user("user-a"), {"agents"}) == 0


def test_publish_failures_never_break_writes(aws, management, monkeypatch):
    def boom(account_id):
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "Query")

    monkeypatch.setattr(rt, "_connections", boom)
    dash("GET /v1/account")
    assert record_activity(find_account_id_for_user("user-a"), type="project.updated", title="x")


def test_unknown_topics_are_ignored(aws, management):
    assert connect(ticket_for(), "conn-t") == 200
    assert rt.publish(find_account_id_for_user("user-a"), {"evil"}) == 0
    assert management.posts == []
