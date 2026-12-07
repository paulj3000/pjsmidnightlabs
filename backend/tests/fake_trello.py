"""An in-memory fake of the Trello REST API (and helpers) for integration-engine tests.

Installed with ``integrations.providers.trello.set_transport(fake)``; no test talks to
the real Trello. It models only what the engine uses, with the behaviour verified in the
official documentation: key/token sent in the ``Authorization: OAuth oauth_consumer_key=…,
oauth_token=…`` header, ``401`` for a revoked token, ``429`` for rate limits, webhook
creation preceded by a ``HEAD`` to the callback URL, and webhook signatures
``base64(HMAC-SHA1(app_secret, body + callbackURL))``.

Use the ``trello`` fixture (``from fake_trello import trello``) in test modules.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import itertools
import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

API_KEY = "a" * 32
TOKEN = "b" * 64
APP_SECRET = "c" * 64
WEBHOOK_BASE = "https://hooks.pml.test"
API_BASE = "https://api.trello.test/1"
AUTH_RE = re.compile(r'^OAuth oauth_consumer_key="([^"]+)", oauth_token="([^"]+)"$')

_ids = itertools.count(1)


def tid(prefix: str = "") -> str:
    """A Trello-like 24-hex id."""
    return f"{next(_ids):024x}"


class FakeTrello:
    def __init__(self) -> None:
        self.keys = {API_KEY}
        self.tokens: dict[str, dict[str, Any]] = {}
        self.members: dict[str, dict[str, Any]] = {}
        self.boards: dict[str, dict[str, Any]] = {}
        self.lists: dict[str, dict[str, Any]] = {}
        self.labels: dict[str, dict[str, Any]] = {}
        self.cards: dict[str, dict[str, Any]] = {}
        self.actions: list[dict[str, Any]] = []
        self.custom_fields: dict[str, list[dict[str, Any]]] = {}
        self.webhooks: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []
        self.raw_requests: list[tuple[str, str, dict[str, str]]] = []
        self.rate_limited = 0
        self.head_check = None  # callable(callback_url) -> status, simulates Trello's HEAD on creation
        self._clock = itertools.count(1)
        self.me = self.add_member("pml-user", "PML User")
        self.add_token(TOKEN, self.me["id"], write=False)

    # ------------------------------------------------------------------ builders

    def now(self) -> str:
        n = next(self._clock)
        return f"2026-12-07T10:{n // 60 % 60:02d}:{n % 60:02d}.000Z"

    def add_member(self, username: str, full_name: str = "") -> dict[str, Any]:
        member = {"id": tid(), "username": username, "fullName": full_name or username.title()}
        self.members[member["id"]] = member
        return member

    def add_token(self, token: str, member_id: str, *, write: bool = False, expires: str | None = None) -> None:
        self.tokens[token] = {"member": member_id, "write": write, "expires": expires, "revoked": False}

    def revoke(self, token: str = TOKEN) -> None:
        self.tokens[token]["revoked"] = True

    def add_board(self, name: str, *, members: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        board = {
            "id": tid(),
            "name": name,
            "url": f"https://trello.com/b/{len(self.boards) + 1}/{name.lower().replace(' ', '-')}",
            "closed": False,
            "_members": [self.me["id"], *[m["id"] for m in members or []]],
        }
        self.boards[board["id"]] = board
        self.custom_fields[board["id"]] = []
        return board

    def add_list(self, board: dict[str, Any], name: str, closed: bool = False) -> dict[str, Any]:
        lst = {"id": tid(), "name": name, "closed": closed, "idBoard": board["id"]}
        self.lists[lst["id"]] = lst
        return lst

    def add_label(self, board: dict[str, Any], name: str, color: str = "green") -> dict[str, Any]:
        label = {"id": tid(), "name": name, "color": color, "idBoard": board["id"]}
        self.labels[label["id"]] = label
        return label

    def add_custom_field(self, board: dict[str, Any], name: str, kind: str = "text", options=None) -> dict[str, Any]:
        field = {"id": tid(), "name": name, "type": kind, "idModel": board["id"], "options": options or []}
        self.custom_fields[board["id"]].append(field)
        return field

    def add_card(self, lst: dict[str, Any], name: str, **fields: Any) -> dict[str, Any]:
        card = {
            "id": tid(),
            "name": name,
            "desc": fields.pop("desc", ""),
            "idList": lst["id"],
            "idBoard": lst["idBoard"],
            "idLabels": [lbl["id"] for lbl in fields.pop("labels", [])],
            "idMembers": [m["id"] for m in fields.pop("members", [])],
            "due": fields.pop("due", None),
            "dueComplete": False,
            "start": None,
            "closed": fields.pop("closed", False),
            "dateLastActivity": self.now(),
            "idShort": len([c for c in self.cards.values() if c["idBoard"] == lst["idBoard"]]) + 1,
            "pos": 1,
            "customFieldItems": fields.pop("custom", []),
        }
        card["shortUrl"] = f"https://trello.com/c/{card['id'][-8:]}"
        card["url"] = card["shortUrl"] + "/" + name.lower().replace(" ", "-")
        self.cards[card["id"]] = card
        return card

    def edit_card(self, card: dict[str, Any], **fields: Any) -> dict[str, Any]:
        """Simulate a change made by someone in Trello."""
        if "list" in fields:
            card["idList"] = fields.pop("list")["id"]
        if "labels" in fields:
            card["idLabels"] = [lbl["id"] for lbl in fields.pop("labels")]
        card.update(fields)
        card["dateLastActivity"] = self.now()
        return card

    def add_comment(self, card: dict[str, Any], text: str, member: dict[str, Any] | None = None) -> dict[str, Any]:
        member = member or self.me
        action = {
            "id": tid(),
            "type": "commentCard",
            "date": self.now(),
            "idMemberCreator": member["id"],
            "memberCreator": {"id": member["id"], "username": member["username"]},
            "data": {"text": text, "card": {"id": card["id"]}, "board": {"id": card["idBoard"]}},
        }
        self.actions.append(action)
        card["dateLastActivity"] = action["date"]
        return action

    # ------------------------------------------------------------------ webhook helpers

    def webhook_payload(self, card: dict[str, Any], action_type: str = "updateCard", action_id: str | None = None):
        return {
            "action": {
                "id": action_id or tid(),
                "type": action_type,
                "date": card["dateLastActivity"],
                "idMemberCreator": self.me["id"],
                "data": {"card": {"id": card["id"], "name": card["name"]}, "board": {"id": card["idBoard"]}},
            },
            "model": {"id": card["idBoard"], "name": self.boards[card["idBoard"]]["name"]},
        }

    # ------------------------------------------------------------------ transport

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None):
        parts = urlsplit(url)
        path = parts.path[len(urlsplit(API_BASE).path) :]
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((method, path))
        self.raw_requests.append((method, url, dict(headers)))
        if self.rate_limited > 0:
            self.rate_limited -= 1
            return 429, {}, json.dumps({"message": "API_TOKEN_LIMIT_EXCEEDED"}).encode()
        match = AUTH_RE.match(headers.get("Authorization", ""))
        if not match or match.group(1) not in self.keys:
            return 401, {}, b"invalid key"
        token = self.tokens.get(match.group(2))
        if not token or token["revoked"]:
            return 401, {}, b"invalid token"
        data = json.loads(body) if body else {}
        status, payload = self._route(method, path, query, data, token)
        return status, {"content-type": "application/json"}, json.dumps(payload).encode()

    def _board_of_member(self, board_id: str, token: dict[str, Any]) -> dict[str, Any] | None:
        board = self.boards.get(board_id)
        return board if board and token["member"] in board["_members"] else None

    @staticmethod
    def _public_board(board: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in board.items() if not k.startswith("_")}

    def _route(self, method: str, path: str, query: dict, data: dict, token: dict) -> tuple[int, Any]:
        seg = [unquote(p) for p in path.strip("/").split("/")]
        member = self.members[token["member"]]
        if method == "GET" and seg == ["members", "me"]:
            return 200, member
        if method == "GET" and seg[:1] == ["tokens"] and len(seg) == 2:
            if seg[1] not in self.tokens:
                return 404, {}
            info = self.tokens[seg[1]]
            perm = {"idModel": "*", "modelType": "Board", "read": True, "write": info["write"]}
            return 200, {"id": tid(), "permissions": [perm], "dateExpires": info["expires"]}
        if method == "GET" and seg == ["members", "me", "boards"]:
            return 200, [self._public_board(b) for b in self.boards.values() if token["member"] in b["_members"]]
        if seg[:1] == ["boards"] and method == "GET":
            board = self._board_of_member(seg[1], token)
            if not board:
                return 404, {}
            rest = seg[2:]
            if not rest:
                return 200, self._public_board(board)
            if rest == ["lists"]:
                return 200, [lst for lst in self.lists.values() if lst["idBoard"] == board["id"]]
            if rest == ["labels"]:
                return 200, [lbl for lbl in self.labels.values() if lbl["idBoard"] == board["id"]]
            if rest == ["members"]:
                return 200, [self.members[m] for m in board["_members"]]
            if rest == ["customFields"]:
                return 200, self.custom_fields[board["id"]]
            if rest[:1] == ["cards"]:
                cards = [c for c in self.cards.values() if c["idBoard"] == board["id"]]
                if rest[1:] == ["open"]:
                    cards = [c for c in cards if not c["closed"]]
                return 200, cards
            if rest == ["actions"]:
                acts = [a for a in self.actions if a["data"]["board"]["id"] == board["id"]]
                if query.get("since"):
                    acts = [a for a in acts if a["date"] > query["since"]]
                return 200, list(reversed(acts))
            return 404, {}
        if seg[:1] == ["cards"]:
            return self._cards(method, seg, data, token)
        if seg[:1] == ["webhooks"]:
            return self._webhooks(method, seg, data, token)
        return 404, {"message": f"unsupported {method} {path}"}

    def _cards(self, method: str, seg: list[str], data: dict, token: dict) -> tuple[int, Any]:
        if method == "POST" and seg == ["cards"]:
            if not token["write"]:
                return 401, {}
            lst = self.lists.get(data.get("idList", ""))
            if not lst:
                return 400, {"message": "invalid idList"}
            card = self.add_card(lst, data.get("name", ""), desc=data.get("desc", ""), due=data.get("due"))
            return 200, card
        card = self.cards.get(seg[1]) if len(seg) > 1 else None
        if not card or not self._board_of_member(card["idBoard"], token):
            return 404, {}
        if method == "GET" and len(seg) == 2:
            return 200, card
        if method == "GET" and seg[2:] == ["actions"]:
            return 200, [a for a in reversed(self.actions) if a["data"]["card"]["id"] == card["id"]]
        if method == "PUT" and len(seg) == 2:
            if not token["write"]:
                return 401, {}
            if "closed" in data:
                return 400, {"message": "archiving is not expected from the engine"}
            mapping = {"name": "name", "desc": "desc", "due": "due", "idList": "idList"}
            for src, dst in mapping.items():
                if src in data:
                    card[dst] = data[src]
            card["dateLastActivity"] = self.now()
            return 200, card
        if method == "POST" and seg[2:] == ["actions", "comments"]:
            if not token["write"]:
                return 401, {}
            return 200, self.add_comment(card, data.get("text", ""), self.members[token["member"]])
        return 405, {"message": "unsupported"}

    def _webhooks(self, method: str, seg: list[str], data: dict, token: dict) -> tuple[int, Any]:
        if method == "POST" and seg == ["webhooks"]:
            if self.head_check is not None and self.head_check(data.get("callbackURL")) != 200:
                return 400, {"message": "URL did not return 200 status code"}
            hook = {
                "id": tid(),
                "idModel": data.get("idModel"),
                "callbackURL": data.get("callbackURL"),
                "description": data.get("description"),
                "active": True,
            }
            self.webhooks[hook["id"]] = hook
            return 200, hook
        if method == "DELETE" and len(seg) == 2:
            if seg[1] not in self.webhooks:
                return 404, {}
            del self.webhooks[seg[1]]
            return 200, {}
        return 405, {}


def signature(body: bytes, callback_url: str, secret: str = APP_SECRET) -> str:
    digest = hmac.new(secret.encode(), body + callback_url.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def webhook_event(
    connection_id: str,
    payload: dict[str, Any] | None = None,
    *,
    method: str = "POST",
    secret: str = APP_SECRET,
    signature_value: str | None = None,
    raw: bytes | None = None,
) -> dict[str, Any]:
    """An API Gateway HTTP API event for the public Trello webhook endpoint."""
    path = f"/v1/integrations/trello/webhooks/{connection_id}"
    body = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else b"")
    headers = {"content-type": "application/json"}
    if method == "POST":
        headers["x-trello-webhook"] = (
            signature_value if signature_value is not None else signature(body, f"{WEBHOOK_BASE}{path}", secret)
        )
    return {
        "version": "2.0",
        "routeKey": f"{method} /v1/integrations/trello/webhooks/{{connectionId}}",
        "rawPath": path,
        "headers": headers,
        "pathParameters": {"connectionId": connection_id},
        "requestContext": {"requestId": "req-trello", "http": {"method": method, "path": path}},
        "body": body.decode() if method == "POST" else None,
        "isBase64Encoded": False,
    }


@pytest.fixture
def trello(aws, monkeypatch):
    """Integration queues, settings and an in-memory fake Trello (no network)."""
    from integrations import credentials
    from integrations.providers import trello as trello_provider

    sqs = aws["sqs"]
    aws["integration_dlq_url"] = sqs.create_queue(QueueName="pjsmidnightlabs-integration-sync-dlq")["QueueUrl"]
    aws["integration_queue_url"] = sqs.create_queue(QueueName="pjsmidnightlabs-integration-sync")["QueueUrl"]
    monkeypatch.setenv("INTEGRATION_QUEUE_URL", aws["integration_queue_url"])
    monkeypatch.setenv("INTEGRATION_DLQ_URL", aws["integration_dlq_url"])
    monkeypatch.setenv("INTEGRATION_WEBHOOK_BASE_URL", WEBHOOK_BASE)
    monkeypatch.setenv("TRELLO_API_URL", API_BASE)
    monkeypatch.setenv("INTEGRATION_SECRET_PREFIX", "pml-test")
    credentials.clear_cache()
    fake = FakeTrello()
    trello_provider.set_transport(fake)
    yield fake
    trello_provider.set_transport(None)
    credentials.clear_cache()


# ---------------------------------------------------------------------- test helpers


def connect(sub: str = "user-a", name: str = "Team Trello", **creds: Any) -> dict[str, Any]:
    from backend_helpers import dash

    body = {"name": name, "api_key": API_KEY, "token": TOKEN, "app_secret": APP_SECRET, **creds}
    status, resp = dash("POST /v1/integrations/trello", sub, body={k: v for k, v in body.items() if v is not None})
    assert status == 201, resp
    return resp["data"]


def integ(method: str, path: str, sub: str = "user-a", *, params: dict | None = None, **kw: Any):
    """Call an integrations route: ``integ("GET", "/{connectionId}", params={"connectionId": cid})``."""
    from backend_helpers import dash

    return dash(f"{method} /v1/integrations{path}", sub, path_params=params or None, **kw)


def process(aws_ctx: dict[str, Any], rounds: int = 6) -> list[dict[str, Any]]:
    """Run the integration queue consumer until the queue is empty (jobs may enqueue jobs)."""
    from backend_helpers import drain, sqs_event
    from integrations import processor

    results = []
    for _ in range(rounds):
        records = drain(aws_ctx, "integration_queue_url")
        if not records:
            break
        results.append(processor.handler(sqs_event(records), None))
    return results


def standard_board(fake: FakeTrello) -> dict[str, Any]:
    """A board with lists, labels, members, a custom field and three cards (one archived)."""
    dev = fake.add_member("dana", "Dana Dev")
    board = fake.add_board("Product Board", members=[dev])
    lists = {name: fake.add_list(board, name) for name in ("Backlog", "Doing", "Review", "Done")}
    labels = {name: fake.add_label(board, name) for name in ("Bug", "Urgent", "Feature")}
    field = fake.add_custom_field(board, "Estimate", "number")
    cards = {
        "login": fake.add_card(
            lists["Backlog"],
            "Login page",
            desc="Users can sign in",
            labels=[labels["Feature"]],
            members=[dev],
            due="2027-01-15T12:00:00.000Z",
            custom=[{"idCustomField": field["id"], "value": {"number": "3"}}],
        ),
        "crash": fake.add_card(lists["Doing"], "Crash on save", labels=[labels["Bug"], labels["Urgent"]]),
        "old": fake.add_card(lists["Done"], "Archived card", closed=True),
    }
    fake.add_comment(cards["login"], "Please add SSO later", dev)
    return {"board": board, "lists": lists, "labels": labels, "cards": cards, "dev": dev, "field": field}


@pytest.fixture
def log_lines():
    """Every structured log line written by the platform loggers during the test (JSON-formatted)."""
    import logging

    import dashboard.handler  # noqa: F401 - make sure every logger exists
    import integrations.processor
    import integrations.webhook  # noqa: F401
    from shared.logs import _JsonFormatter

    lines: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(self.format(record))

    handler = Collect()
    handler.setFormatter(_JsonFormatter())
    loggers = [logging.getLogger(name) for name in list(logging.Logger.manager.loggerDict) if name.startswith("pml.")]
    for logger in loggers:
        logger.addHandler(handler)
    yield lines
    for logger in loggers:
        logger.removeHandler(handler)
