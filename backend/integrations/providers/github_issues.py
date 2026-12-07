"""Read-only GitHub Issues adapter over the *already synchronized* GitHub store.

It never calls GitHub and needs no new GitHub App permission: issues come from the
``ISSUE#`` items that the GitHub Manager keeps in sync (``github.store``). Writes are
unsupported, so the only capability is ``read``. Item ids are ``<repo_id>:<number>``.
"""

from __future__ import annotations

from typing import Any

from github import store
from github.service import _repo_items, get_repository_item
from shared.errors import ApiError
from shared.platform_keys import num

from .base import CAP_READ, ExternalContainer, ExternalItem, ProviderError

MAX_ISSUES_PER_REPO = 1000


def _unsupported(*_: Any, **__: Any) -> Any:
    raise ProviderError("GitHub Issues integration is read-only.", code="unsupported")


def issue_item(repo: dict[str, Any], issue: dict[str, Any]) -> ExternalItem:
    number = int(issue["number"])
    return ExternalItem(
        external_id=f"{int(repo['repo_id'])}:{number}",
        kind="issue",
        container_id=str(int(repo["repo_id"])),
        title=str(issue.get("title") or "")[:300],
        description="",
        url=issue.get("html_url") if str(issue.get("html_url") or "").startswith("https://") else None,
        status_key=issue.get("state"),
        label_keys=[str(x) for x in issue.get("labels") or []][:50],
        member_keys=[str(x) for x in issue.get("assignees") or []][:50],
        closed=issue.get("state") == "closed",
        updated_at=issue.get("updated_at"),
        number=number,
    )


class GitHubIssuesAdapter:
    provider = "github_issues"

    def __init__(self, account_id: str) -> None:
        self.account_id = account_id

    def verify_credentials(self) -> dict[str, Any]:
        return {"id": self.account_id, "username": None}

    def discover_capabilities(self) -> list[str]:
        return [CAP_READ]

    def _repo(self, container_id: str) -> dict[str, Any]:
        try:
            return get_repository_item(self.account_id, container_id)
        except ApiError as exc:
            raise ProviderError("Repository not found.", code="not_found", status=404) from exc

    def list_containers(self) -> list[ExternalContainer]:
        return [
            ExternalContainer(
                external_id=str(int(r["repo_id"])),
                name=str(r.get("full_name") or ""),
                url=r.get("html_url"),
                closed=bool(r.get("archived")),
            )
            for r in _repo_items(self.account_id)
            if r.get("tracked")
        ]

    def describe_container(self, container_id: str) -> dict[str, Any]:
        repo = self._repo(container_id)
        issues = store.query_prefix(self.account_id, int(repo["repo_id"]), "ISSUE#", cap=MAX_ISSUES_PER_REPO)
        labels = sorted({str(lbl) for i in issues for lbl in i.get("labels") or []})
        members = sorted({str(a) for i in issues for a in i.get("assignees") or []})
        return {
            "external_id": str(int(repo["repo_id"])),
            "name": repo.get("full_name"),
            "url": repo.get("html_url"),
            "closed": bool(repo.get("archived")),
            "lists": [
                {"id": "open", "name": "Open", "closed": False},
                {"id": "closed", "name": "Closed", "closed": False},
            ],
            "labels": [{"id": name, "name": name, "color": None} for name in labels[:500]],
            "members": [{"id": login, "username": login, "full_name": None} for login in members[:500]],
            "custom_fields": [],
        }

    def list_items(self, container_id: str, *, since: str | None = None) -> list[ExternalItem]:
        repo = self._repo(container_id)
        issues = store.query_prefix(self.account_id, int(repo["repo_id"]), "ISSUE#", cap=MAX_ISSUES_PER_REPO)
        if since:
            issues = [i for i in issues if str(i.get("updated_at") or "") > since]
        return [issue_item(repo, i) for i in issues]

    def get_item(self, item_id: str) -> ExternalItem:
        repo_id, _, number = str(item_id).partition(":")
        if not repo_id.isdigit() or not number.isdigit():
            raise ProviderError("Issue not found.", code="not_found", status=404)
        repo = self._repo(repo_id)
        issue = store.get_entity(self.account_id, int(repo_id), f"ISSUE#{num(int(number))}")
        if not issue:
            raise ProviderError("Issue not found.", code="not_found", status=404)
        return issue_item(repo, issue)

    # Writes would need additional GitHub App permissions, which are never requested silently.
    create_item = _unsupported
    update_item = _unsupported
    add_comment = _unsupported
    register_webhook = _unsupported
    delete_webhook = _unsupported
