"""Trello REST adapter (stdlib HTTP, no SDK).

Verified against the official Trello REST documentation (developer.atlassian.com/cloud/trello):

* Base ``https://api.trello.com/1``. Authentication is an API key plus a user token, sent in the
  ``Authorization: OAuth oauth_consumer_key="<key>", oauth_token="<token>"`` header so that secrets
  never appear in URLs (and therefore never in access logs).
* Rate limits: 300 requests / 10 s per API key and 100 requests / 10 s per token. Exceeding them
  returns ``429``; the adapter raises :class:`RateLimited` and the caller retries later through the
  queue (the adapter never sleeps or hammers).
* ``401`` means the token was revoked or expired: :class:`CredentialsRevoked`.
* Webhooks: ``POST /webhooks`` (callbackURL, idModel, description); Trello sends ``HEAD`` to the
  callback first. Payload signature: ``X-Trello-Webhook = base64(HMAC-SHA1(app_secret, body + callbackURL))``.

Nothing in this module logs URLs, headers or bodies. Card text is treated as inert data.
Deliberately absent: deleting or archiving cards (the engine never removes external items).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from shared.config import get_settings

from .base import (
    CAP_COMMENT,
    CAP_CREATE_ITEM,
    CAP_MOVE_ITEM,
    CAP_READ,
    CAP_UPDATE_ITEM,
    CAP_WEBHOOKS,
    CredentialsRevoked,
    ExternalContainer,
    ExternalItem,
    ProviderError,
    RateLimited,
    WebhookEvent,
)

Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, dict[str, str], bytes]]
TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
USER_AGENT = "pjsmidnightlabs-integrations"
CARD_FIELD_NAMES = (
    "id",
    "name",
    "desc",
    "idList",
    "idBoard",
    "idLabels",
    "idMembers",
    "due",
    "dueComplete",
    "start",
    "closed",
    "dateLastActivity",
    "idShort",
    "shortUrl",
    "url",
    "pos",
)
CARD_FIELDS = ",".join(CARD_FIELD_NAMES)
MAX_CARDS = 2000
MAX_COMMENT_ACTIONS = 1000
MAX_TEXT = 16384
RATE_WINDOW_SECONDS = 10


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None):
    request = urllib.request.Request(url, data=body, method=method, headers=headers)  # noqa: S310 - https only
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as resp:  # noqa: S310
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read(65536)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(
            f"network error: {type(exc).__name__}", code="provider_unavailable", retryable=True
        ) from exc


_transport: Transport = _urllib_transport


def set_transport(transport: Transport | None) -> None:
    """Tests and local development install a fake Trello here."""
    global _transport
    _transport = transport or _urllib_transport


def signature(app_secret: str, raw_body: bytes, callback_url: str) -> str:
    """``X-Trello-Webhook`` value: base64(HMAC-SHA1(app_secret, body + callbackURL))."""
    digest = hmac.new(app_secret.encode("utf-8"), raw_body + callback_url.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_signature(app_secret: str | None, raw_body: bytes, callback_url: str | None, header: str | None) -> bool:
    if not app_secret or not callback_url or not header:
        return False
    expected = signature(app_secret, raw_body, callback_url)
    return hmac.compare_digest(expected.encode("ascii"), header.strip().encode("ascii", "replace"))


def _clip(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _retry_after(headers: dict[str, str]) -> int:
    raw = (headers.get("retry-after") or "").strip()
    if raw.isdigit():
        return max(1, min(int(raw), 900))
    return RATE_WINDOW_SECONDS


class TrelloAdapter:
    provider = "trello"

    def __init__(self, api_key: str, token: str, *, app_secret: str | None = None) -> None:
        self._key = api_key
        self._token = token
        self.app_secret = app_secret
        self.calls = 0
        self.identity: dict[str, Any] | None = None
        self.token_expires_at: str | None = None

    def __repr__(self) -> str:  # never reveal credentials, even in tracebacks
        return "TrelloAdapter(<credentials redacted>)"

    # ------------------------------------------------------------------ HTTP

    def _request(
        self, method: str, path: str, *, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None
    ) -> Any:
        settings = get_settings()
        url = settings.trello_api_url + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        if not url.startswith("https://") and not settings.is_local:
            raise ProviderError("refusing a non-HTTPS Trello URL", code="provider_error")
        headers = {
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "Authorization": f'OAuth oauth_consumer_key="{self._key}", oauth_token="{self._token}"',
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        self.calls += 1
        status, resp_headers, raw = _transport(method, url, headers, data)
        if status == 429:
            raise RateLimited("Trello rate limit reached.", retry_after=_retry_after(resp_headers))
        if status == 401:
            raise CredentialsRevoked("Trello rejected the stored credentials.")
        if status == 404:
            raise ProviderError("Trello resource not found.", code="not_found", status=404)
        if status >= 500:
            raise ProviderError(
                f"Trello returned {status}.", code="provider_unavailable", retryable=True, status=status
            )
        if status >= 400:
            raise ProviderError(f"Trello returned {status}.", code="provider_error", status=status)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise ProviderError("Invalid JSON from Trello.", code="provider_unavailable", retryable=True) from exc

    # ------------------------------------------------------------------ identity / capabilities

    def verify_credentials(self) -> dict[str, Any]:
        me = self._request("GET", "/members/me", params={"fields": "id,username,fullName"}) or {}
        if not isinstance(me, dict) or not me.get("id"):
            raise CredentialsRevoked("Trello did not return the token's member.")
        self.identity = {"id": str(me["id"]), "username": _clip(me.get("username"), 100) or None}
        return dict(self.identity)

    def discover_capabilities(self) -> list[str]:
        """Read is proven by ``verify_credentials``; write needs a token granted the ``write`` scope.

        The token's own permissions are read from ``GET /tokens/{token}``. That URL contains the token,
        so the adapter never logs URLs. If the permissions cannot be read, write is not assumed.
        """
        caps = [CAP_READ]
        if self.app_secret:
            caps.append(CAP_WEBHOOKS)  # webhooks are only useful when their signatures can be verified
        try:
            info = self._request(
                "GET",
                f"/tokens/{urllib.parse.quote(self._token, safe='')}",
                params={"fields": "permissions,dateExpires"},
            )
        except CredentialsRevoked:
            raise
        except ProviderError:
            return caps
        info = info if isinstance(info, dict) else {}
        self.token_expires_at = info.get("dateExpires") or None
        can_write = any(
            isinstance(p, dict) and p.get("write") and p.get("modelType") in ("Board", "Organization", "Member")
            for p in info.get("permissions") or []
        )
        if can_write:
            caps.extend([CAP_CREATE_ITEM, CAP_UPDATE_ITEM, CAP_MOVE_ITEM, CAP_COMMENT])
        return caps

    # ------------------------------------------------------------------ discovery

    def list_containers(self) -> list[ExternalContainer]:
        boards = self._request("GET", "/members/me/boards", params={"filter": "open", "fields": "id,name,url,closed"})
        out = []
        for board in (boards or [])[:500]:
            if isinstance(board, dict) and board.get("id"):
                out.append(
                    ExternalContainer(
                        external_id=str(board["id"]),
                        name=_clip(board.get("name"), 200),
                        url=board.get("url") if str(board.get("url") or "").startswith("https://") else None,
                        closed=bool(board.get("closed")),
                    )
                )
        return out

    def describe_container(self, container_id: str) -> dict[str, Any]:
        board = self._request("GET", f"/boards/{container_id}", params={"fields": "id,name,url,closed"}) or {}
        lists = self._request("GET", f"/boards/{container_id}/lists", params={"filter": "all"}) or []
        labels = self._request("GET", f"/boards/{container_id}/labels", params={"limit": 1000}) or []
        members = self._request("GET", f"/boards/{container_id}/members") or []
        try:
            fields = self._request("GET", f"/boards/{container_id}/customFields") or []
        except ProviderError as exc:
            if exc.status != 404:
                raise
            fields = []
        return {
            "external_id": str(board.get("id") or container_id),
            "name": _clip(board.get("name"), 200),
            "url": board.get("url") if str(board.get("url") or "").startswith("https://") else None,
            "closed": bool(board.get("closed")),
            "lists": [
                {"id": str(lst["id"]), "name": _clip(lst.get("name"), 200), "closed": bool(lst.get("closed"))}
                for lst in lists[:500]
                if isinstance(lst, dict) and lst.get("id")
            ],
            "labels": [
                {"id": str(lbl["id"]), "name": _clip(lbl.get("name"), 100), "color": lbl.get("color")}
                for lbl in labels[:500]
                if isinstance(lbl, dict) and lbl.get("id")
            ],
            "members": [
                {
                    "id": str(m["id"]),
                    "username": _clip(m.get("username"), 100) or None,
                    "full_name": _clip(m.get("fullName"), 200) or None,
                }
                for m in members[:500]
                if isinstance(m, dict) and m.get("id")
            ],
            "custom_fields": [
                {
                    "id": str(f["id"]),
                    "name": _clip(f.get("name"), 100),
                    "type": str(f.get("type") or "text"),
                    "options": {
                        str(o.get("id")): _clip(((o.get("value") or {}).get("text")), 200)
                        for o in f.get("options") or []
                        if isinstance(o, dict) and o.get("id")
                    },
                }
                for f in fields[:100]
                if isinstance(f, dict) and f.get("id")
            ],
        }

    # ------------------------------------------------------------------ items

    @staticmethod
    def _custom_fields(card: dict[str, Any]) -> dict[str, str]:
        out: dict[str, str] = {}
        for entry in card.get("customFieldItems") or []:
            if not isinstance(entry, dict) or not entry.get("idCustomField"):
                continue
            value = entry.get("value") or {}
            if entry.get("idValue"):
                text = f"option:{entry['idValue']}"
            elif isinstance(value, dict) and value:
                kind, raw = next(iter(value.items()))
                text = str(raw) if kind != "checked" else ("true" if str(raw).lower() == "true" else "false")
            else:
                continue
            out[str(entry["idCustomField"])] = _clip(text, 500)
        return out

    def to_item(self, card: dict[str, Any], comments: list[dict[str, Any]] | None = None) -> ExternalItem:
        url = card.get("shortUrl") or card.get("url")
        return ExternalItem(
            external_id=str(card["id"]),
            kind="card",
            container_id=str(card.get("idBoard") or ""),
            title=_clip(card.get("name"), 300),
            description=_clip(card.get("desc"), MAX_TEXT),
            url=url if isinstance(url, str) and url.startswith("https://") else None,
            status_key=str(card["idList"]) if card.get("idList") else None,
            label_keys=[str(x) for x in card.get("idLabels") or []][:50],
            member_keys=[str(x) for x in card.get("idMembers") or []][:50],
            due=card.get("due") or None,
            closed=bool(card.get("closed")),
            updated_at=card.get("dateLastActivity"),
            number=card.get("idShort") if isinstance(card.get("idShort"), int) else None,
            comments=comments or [],
            custom_fields=self._custom_fields(card),
        )

    @staticmethod
    def _comment(action: dict[str, Any]) -> dict[str, Any] | None:
        data = action.get("data") or {}
        if action.get("type") != "commentCard" or not action.get("id"):
            return None
        creator = action.get("memberCreator") or {}
        return {
            "id": str(action["id"]),
            "card_id": str((data.get("card") or {}).get("id") or ""),
            "author": _clip(creator.get("username") or action.get("idMemberCreator"), 100),
            "body": _clip(data.get("text"), 4000),
            "created_at": action.get("date"),
        }

    def list_items(self, container_id: str, *, since: str | None = None) -> list[ExternalItem]:
        cards = self._request(
            "GET",
            f"/boards/{container_id}/cards/all",
            params={"fields": CARD_FIELDS, "customFieldItems": "true"},
        )
        cards = [c for c in (cards or []) if isinstance(c, dict) and c.get("id")][:MAX_CARDS]
        if since:
            cards = [c for c in cards if str(c.get("dateLastActivity") or "") > since]
        comments: dict[str, list[dict[str, Any]]] = {}
        if cards:
            actions = self._request(
                "GET",
                f"/boards/{container_id}/actions",
                params={"filter": "commentCard", "limit": MAX_COMMENT_ACTIONS, "since": since},
            )
            for action in actions or []:
                comment = self._comment(action) if isinstance(action, dict) else None
                if comment and comment["card_id"]:
                    comments.setdefault(comment["card_id"], []).append(comment)
        return [self.to_item(card, comments.get(str(card["id"]))) for card in cards]

    def get_item(self, item_id: str) -> ExternalItem:
        card = self._request("GET", f"/cards/{item_id}", params={"fields": CARD_FIELDS, "customFieldItems": "true"})
        if not isinstance(card, dict) or not card.get("id"):
            raise ProviderError("Trello card not found.", code="not_found", status=404)
        actions = self._request("GET", f"/cards/{item_id}/actions", params={"filter": "commentCard", "limit": 100})
        comments = [c for c in (self._comment(a) for a in actions or [] if isinstance(a, dict)) if c]
        return self.to_item(card, comments)

    # ------------------------------------------------------------------ writes (callers check write policy first)

    @staticmethod
    def _card_fields(fields: dict[str, Any]) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if "title" in fields:
            body["name"] = _clip(fields["title"], 300)
        if "description" in fields:
            body["desc"] = _clip(fields["description"] or "", MAX_TEXT)
        if "due_date" in fields:
            body["due"] = fields["due_date"] or None
        if fields.get("list_id"):
            body["idList"] = fields["list_id"]
        return body

    def create_item(self, container_id: str, fields: dict[str, Any]) -> ExternalItem:
        body = self._card_fields(fields)
        if not body.get("idList"):
            raise ProviderError("A list is required to create a Trello card.", code="invalid_request")
        card = self._request("POST", "/cards", body={**body, "pos": "bottom"})
        return self.to_item(card or {})

    def update_item(self, item_id: str, fields: dict[str, Any]) -> ExternalItem:
        body = self._card_fields(fields)
        body.pop("closed", None)  # never archive
        card = self._request("PUT", f"/cards/{item_id}", body=body)
        return self.to_item(card or {})

    def add_comment(self, item_id: str, body: str) -> dict[str, Any]:
        action = self._request("POST", f"/cards/{item_id}/actions/comments", body={"text": _clip(body, 4000)})
        return {"id": str((action or {}).get("id") or ""), "item_id": item_id}

    def register_webhook(self, container_id: str, callback_url: str, description: str) -> str:
        hook = self._request(
            "POST",
            "/webhooks",
            body={"callbackURL": callback_url, "idModel": container_id, "description": description[:200]},
        )
        if not isinstance(hook, dict) or not hook.get("id"):
            raise ProviderError("Trello did not create the webhook.", code="provider_error")
        return str(hook["id"])

    def delete_webhook(self, webhook_id: str) -> None:
        try:
            self._request("DELETE", f"/webhooks/{webhook_id}")
        except ProviderError as exc:
            if exc.status != 404:
                raise

    # ------------------------------------------------------------------ webhooks

    @staticmethod
    def parse_webhook(payload: dict[str, Any]) -> WebhookEvent | None:
        """Extract identifiers only; payload content is never trusted (the item is re-read)."""
        action = payload.get("action") if isinstance(payload, dict) else None
        if not isinstance(action, dict) or not action.get("id"):
            return None
        data = action.get("data") if isinstance(action.get("data"), dict) else {}
        card = data.get("card") if isinstance(data.get("card"), dict) else {}
        board = data.get("board") if isinstance(data.get("board"), dict) else {}
        model = payload.get("model") if isinstance(payload.get("model"), dict) else {}
        return WebhookEvent(
            event_id=str(action["id"]),
            item_external_id=str(card["id"]) if card.get("id") else None,
            container_id=str(board.get("id") or model.get("id") or "") or None,
            action_type=str(action.get("type") or "")[:64],
            occurred_at=action.get("date") if isinstance(action.get("date"), str) else None,
            actor_external_id=str(action["idMemberCreator"]) if action.get("idMemberCreator") else None,
        )
