"""Provider adapter interface of the Universal Integration Engine.

The Task Manager never imports a provider module. The engine (``integrations.sync``)
talks to providers through this interface, using normalized records:

* ``ExternalContainer``: a board (Trello) or repository (GitHub Issues).
* ``ExternalItem``: a card or issue, normalized to task-shaped fields.

Adding Jira/Linear/... later means adding an adapter and registering it in
``providers.registry``; no core change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

# Capability names. Discovery returns the subset a connection actually has.
CAP_READ = "read"
CAP_WEBHOOKS = "webhooks"
CAP_CREATE_ITEM = "create_item"  # create card / issue
CAP_UPDATE_ITEM = "update_item"  # title/description/due
CAP_MOVE_ITEM = "move_item"  # move card to an authorized list
CAP_COMMENT = "comment"  # progress / PR / QA verification comments
WRITE_CAPABILITIES = (CAP_CREATE_ITEM, CAP_UPDATE_ITEM, CAP_MOVE_ITEM, CAP_COMMENT)
# Deliberately absent: delete / archive / close. The engine never removes external items.


class ProviderError(Exception):
    """A provider call failed. ``retryable`` errors are retried via the queue."""

    def __init__(self, message: str, *, code: str = "provider_error", retryable: bool = False, status: int = 0):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.status = status


class RateLimited(ProviderError):
    def __init__(self, message: str = "Provider rate limit reached.", retry_after: int = 10):
        super().__init__(message, code="rate_limited", retryable=True, status=429)
        self.retry_after = retry_after


class CredentialsRevoked(ProviderError):
    def __init__(self, message: str = "The provider rejected the stored credentials."):
        super().__init__(message, code="credentials_revoked", retryable=False, status=401)


@dataclass
class ExternalContainer:
    external_id: str
    name: str
    url: str | None = None
    closed: bool = False


@dataclass
class ExternalItem:
    """A card or issue normalized for mapping. ``raw_*`` hold provider ids used by mappings."""

    external_id: str
    kind: str  # "card" | "issue"
    container_id: str
    title: str
    description: str = ""
    url: str | None = None
    status_key: str | None = None  # Trello list id, GitHub "open"/"closed"
    label_keys: list[str] = field(default_factory=list)  # Trello label ids, GitHub label names
    member_keys: list[str] = field(default_factory=list)
    due: str | None = None
    closed: bool = False
    updated_at: str | None = None  # provider change marker (Trello dateLastActivity, GitHub updated_at)
    number: int | None = None  # GitHub issue number, Trello idShort
    comments: list[dict[str, Any]] = field(default_factory=list)  # [{id, author, body, created_at}]
    custom_fields: dict[str, str] = field(default_factory=dict)


@dataclass
class WebhookEvent:
    event_id: str  # provider action id, for dedupe
    item_external_id: str | None
    container_id: str | None
    action_type: str
    occurred_at: str | None
    actor_external_id: str | None = None


class ProviderAdapter(Protocol):
    provider: str  # "trello" | "github_issues"

    def verify_credentials(self) -> dict[str, Any]:
        """Check the credentials; return the external identity ({id, username}). Raises CredentialsRevoked."""

    def discover_capabilities(self) -> list[str]: ...

    def list_containers(self) -> list[ExternalContainer]: ...

    def describe_container(self, container_id: str) -> dict[str, Any]:
        """Lists/columns, labels, members and supported custom fields of a board/repository."""

    def list_items(self, container_id: str, *, since: str | None = None) -> list[ExternalItem]: ...

    def get_item(self, item_id: str) -> ExternalItem: ...

    # Write operations: callers must have checked the connection's write policy first.
    def create_item(self, container_id: str, fields: dict[str, Any]) -> ExternalItem: ...

    def update_item(self, item_id: str, fields: dict[str, Any]) -> ExternalItem: ...

    def add_comment(self, item_id: str, body: str) -> dict[str, Any]: ...

    def register_webhook(self, container_id: str, callback_url: str, description: str) -> str: ...

    def delete_webhook(self, webhook_id: str) -> None: ...
