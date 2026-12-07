"""Real-time change notifications over an API Gateway WebSocket API.

The socket carries *hints only*: ``{"type": "changed", "topics": [...], "at": ...}``. Browsers react
by re-fetching through the normal Cognito-authenticated REST API, so no customer data ever travels
over the socket and authorization stays in one place.

Connecting: the signed-in browser calls ``POST /v1/realtime/ticket`` (JWT) and receives a random,
single-use ticket valid for ``TICKET_TTL_SECONDS``; it then opens ``wss://…?ticket=<ticket>``. The
``$connect`` handler consumes the ticket atomically (conditional delete) and binds the connection
to the ticket's account. Access tokens never appear in WebSocket URLs (which can end up in logs).

Keys (pml-platform):

=====================================  ==========================  ================================
pk                                     sk                          item
=====================================  ==========================  ================================
WSTICKET#<sha256(ticket)>              TICKET                      pending ticket -> account (TTL)
ACCT#<account_id>#WS                   CONN#<connection_id>        live connection (TTL)
WSCONN#<connection_id>                 CONN                        connection -> account (TTL)
=====================================  ==========================  ================================

Publishing is best-effort: a failure never affects the write that triggered it. When the
``REALTIME_ENDPOINT`` environment variable is not set (local development, tests) it is a no-op.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import time
from functools import lru_cache
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from shared import db
from shared.logs import get_logger, log
from shared.timeutil import now_iso

logger = get_logger("realtime")

TICKET_TTL_SECONDS = 60
CONNECTION_TTL_SECONDS = 2 * 3600 + 600  # API Gateway closes WebSocket connections after 2 hours
MAX_CONNECTIONS_PER_ACCOUNT = 50
TOPICS = frozenset(
    {"activity", "agents", "messages", "projects", "github", "qa", "notifications", "dashboard", "account"}
)
# Activity category -> topics whose views should refresh.
CATEGORY_TOPICS: dict[str, tuple[str, ...]] = {
    "agent": ("agents", "messages", "dashboard", "notifications"),
    "github": ("github", "dashboard", "notifications"),
    "project": ("projects", "dashboard"),
    "qa": ("qa", "dashboard"),
}


def _ticket_pk(ticket: str) -> str:
    return "WSTICKET#" + hashlib.sha256(ticket.encode("utf-8")).hexdigest()


def _conn_partition(account_id: str) -> str:
    return f"ACCT#{account_id}#WS"


# ---------------------------------------------------------------- tickets and connections


def issue_ticket(account_id: str) -> dict[str, Any]:
    ticket = secrets.token_urlsafe(32)
    db.platform_table().put_item(
        Item={
            "pk": _ticket_pk(ticket),
            "sk": "TICKET",
            "account_id": account_id,
            "expires_at": int(time.time()) + TICKET_TTL_SECONDS,
        }
    )
    return {"ticket": ticket, "expires_in": TICKET_TTL_SECONDS}


def redeem_ticket(ticket: Any) -> str | None:
    """Consume a ticket (single use). Returns its account id, or None when invalid/expired/used."""
    if not isinstance(ticket, str) or not 20 <= len(ticket) <= 100:
        return None
    try:
        resp = db.platform_table().delete_item(
            Key={"pk": _ticket_pk(ticket), "sk": "TICKET"},
            ConditionExpression="attribute_exists(pk) AND expires_at > :now",
            ExpressionAttributeValues={":now": int(time.time())},
            ReturnValues="ALL_OLD",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise
    return (resp.get("Attributes") or {}).get("account_id")


def register_connection(account_id: str, connection_id: str) -> None:
    expires = int(time.time()) + CONNECTION_TTL_SECONDS
    table = db.platform_table()
    table.put_item(
        Item={
            "pk": _conn_partition(account_id),
            "sk": f"CONN#{connection_id}",
            "account_id": account_id,
            "connection_id": connection_id,
            "connected_at": now_iso(),
            "expires_at": expires,
        }
    )
    table.put_item(
        Item={"pk": f"WSCONN#{connection_id}", "sk": "CONN", "account_id": account_id, "expires_at": expires}
    )


def unregister_connection(connection_id: str) -> None:
    table = db.platform_table()
    item = table.get_item(Key={"pk": f"WSCONN#{connection_id}", "sk": "CONN"}).get("Item")
    if item:
        table.delete_item(Key={"pk": _conn_partition(item["account_id"]), "sk": f"CONN#{connection_id}"})
    table.delete_item(Key={"pk": f"WSCONN#{connection_id}", "sk": "CONN"})


def _connections(account_id: str) -> list[str]:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(_conn_partition(account_id)) & Key("sk").begins_with("CONN#"),
        Limit=MAX_CONNECTIONS_PER_ACCOUNT,
    )
    cutoff = int(time.time())
    return [i["connection_id"] for i in resp.get("Items", []) if int(i.get("expires_at", 0)) > cutoff]


# ---------------------------------------------------------------- publishing


@lru_cache(maxsize=4)
def _management_client(endpoint: str):
    return boto3.client(
        "apigatewaymanagementapi",
        endpoint_url=endpoint,
        config=Config(retries={"max_attempts": 2, "mode": "standard"}, connect_timeout=2, read_timeout=3),
    )


def endpoint() -> str:
    return (os.environ.get("REALTIME_ENDPOINT") or "").strip().rstrip("/")


def publish(account_id: str, topics: set[str] | frozenset[str] | list[str] | tuple[str, ...]) -> int:
    """Send a change hint to every live connection of the account. Never raises."""
    url = endpoint()
    wanted = frozenset(t for t in topics if t in TOPICS)
    if not url or not account_id or not wanted:
        return 0
    sent = 0
    try:
        connections = _connections(account_id)
        if not connections:
            return 0
        payload = json.dumps({"type": "changed", "topics": sorted(wanted), "at": now_iso()}).encode("utf-8")
        client = _management_client(url)
        for connection_id in connections:
            try:
                client.post_to_connection(ConnectionId=connection_id, Data=payload)
                sent += 1
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code")
                if code in {"GoneException", "410"} or exc.response.get("ResponseMetadata", {}).get(
                    "HTTPStatusCode"
                ) in {403, 410}:
                    unregister_connection(connection_id)
                else:
                    log(logger, logging.WARNING, "realtime post failed", error_code=code)
    except (ClientError, BotoCoreError) as exc:
        log(logger, logging.WARNING, "realtime publish failed", error=type(exc).__name__)
    except Exception:  # never let a notification break the write that triggered it
        logger.exception("unexpected realtime failure")
    return sent


def publish_for_activity(account_id: str, activity_type: str) -> int:
    category = (activity_type or "").split(".", 1)[0]
    return publish(account_id, {"activity", *CATEGORY_TOPICS.get(category, ("dashboard",))})


# ---------------------------------------------------------------- WebSocket Lambda


def ws_handler(event, context):
    """$connect / $disconnect / $default for the WebSocket API."""
    request = (event or {}).get("requestContext") or {}
    route = request.get("routeKey")
    connection_id = request.get("connectionId")
    if not connection_id:
        return {"statusCode": 400}
    try:
        if route == "$connect":
            ticket = ((event.get("queryStringParameters") or {}).get("ticket")) or ""
            account_id = redeem_ticket(ticket)
            if not account_id:
                return {"statusCode": 401}
            if len(_connections(account_id)) >= MAX_CONNECTIONS_PER_ACCOUNT:
                return {"statusCode": 429}
            register_connection(account_id, connection_id)
            return {"statusCode": 200}
        if route == "$disconnect":
            unregister_connection(connection_id)
            return {"statusCode": 200}
        # $default: clients send nothing meaningful; reply to pings so idle timeouts stay away.
        return {"statusCode": 200, "body": json.dumps({"type": "pong"})}
    except (ClientError, BotoCoreError) as exc:
        log(logger, logging.ERROR, "realtime connection failure", route=route, error=type(exc).__name__)
        return {"statusCode": 500}
