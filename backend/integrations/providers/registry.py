"""Provider registry: the only place that maps a provider name to its adapter.

The engine asks the registry for an adapter; it never imports a provider module
directly, so adding Jira/Linear/... means adding an adapter and one entry here.
"""

from __future__ import annotations

from typing import Any

from .base import ProviderAdapter, ProviderError
from .github_issues import GitHubIssuesAdapter
from .trello import TrelloAdapter


def _trello(account_id: str, credentials: dict[str, str]) -> ProviderAdapter:
    if not credentials.get("api_key") or not credentials.get("token"):
        raise ProviderError("Trello credentials are incomplete.", code="credentials_missing")
    return TrelloAdapter(credentials["api_key"], credentials["token"], app_secret=credentials.get("app_secret"))


def _github_issues(account_id: str, credentials: dict[str, str]) -> ProviderAdapter:
    return GitHubIssuesAdapter(account_id)


ADAPTERS: dict[str, Any] = {"trello": _trello, "github_issues": _github_issues}
# Providers whose connections are created by a user with stored credentials.
CONNECTABLE = frozenset({"trello"})


def adapter_for(provider: str, account_id: str, credentials: dict[str, str] | None = None) -> ProviderAdapter:
    factory = ADAPTERS.get(provider)
    if factory is None:
        raise ProviderError(f"Unknown provider {provider!r}.", code="unknown_provider")
    return factory(account_id, credentials or {})
