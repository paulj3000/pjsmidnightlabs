"""Read-only lookup of the files changed by a pull request or commit (regression recommendations).

Uses the same installation-token client as ``github.sync`` and only issues GET
requests. Any problem (GitHub App not configured, repository not tracked,
installation inactive, rate limit, network error) is reported as unavailable
data, never as an error: the caller then marks coverage as incomplete.
Tokens and response bodies are never logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from github import client as gh
from github.config import load_config
from github.service import _repo_items, list_installations
from shared.logs import get_logger, log

logger = get_logger("qa.github_files")

PULL_FILES_CAP = 3000  # GitHub lists at most 3000 files for a pull request
COMMIT_FILES_CAP = 300  # GitHub returns at most 300 files for one commit response


@dataclass
class ChangedFiles:
    available: bool
    files: list[str] = field(default_factory=list)
    complete: bool = False
    reason: str | None = None
    notes: list[str] = field(default_factory=list)
    base_sha: str | None = None
    head_sha: str | None = None
    full_name: str | None = None


def _names(entries: Any) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        for key in ("filename", "previous_filename"):
            name = entry.get(key)
            if isinstance(name, str) and name and len(name) <= 1000 and name not in seen:
                seen.add(name)
                out.append(name)
    return out


def _tracked_repo(account_id: str, repository: str) -> tuple[dict[str, Any] | None, str | None]:
    wanted = repository.lower()
    repo = next((r for r in _repo_items(account_id) if str(r.get("full_name") or "").lower() == wanted), None)
    if repo is None or not repo.get("tracked"):
        return None, f"Repository {repository} is not tracked in GitHub Manager."
    if repo.get("access") == "revoked":
        return None, f"Access to repository {repository} has been revoked."
    active = {i["installation_id"] for i in list_installations(account_id) if i["status"] == "active"}
    if int(repo.get("installation_id", 0)) not in active:
        return None, f"The GitHub installation for {repository} is not active."
    return repo, None


def fetch_changed_files(
    account_id: str,
    repository: str,
    *,
    pull_number: int | None = None,
    commit_sha: str | None = None,
    client: gh.InstallationClient | None = None,
) -> ChangedFiles:
    """Changed files of ``repository`` PR ``pull_number`` (preferred) or commit ``commit_sha``."""
    if not load_config().configured:
        return ChangedFiles(False, reason="The GitHub App is not configured.")
    repo, problem = _tracked_repo(account_id, repository)
    if repo is None:
        return ChangedFiles(False, reason=problem)
    full = str(repo["full_name"])
    client = client or gh.InstallationClient(int(repo["installation_id"]))
    try:
        if pull_number is not None:
            pr = client.get(f"/repos/{full}/pulls/{int(pull_number)}") or {}
            entries = client.list(f"/repos/{full}/pulls/{int(pull_number)}/files", limit=PULL_FILES_CAP)
            files = _names(entries)
            result = ChangedFiles(
                True,
                files=files,
                complete=len(entries) < PULL_FILES_CAP,
                base_sha=((pr.get("base") or {}).get("sha")),
                head_sha=((pr.get("head") or {}).get("sha")),
                full_name=full,
            )
            if not result.complete:
                result.notes.append(
                    f"GitHub lists at most {PULL_FILES_CAP} files for a pull request; "
                    "files beyond that limit could not be analysed."
                )
            return result
        commit = client.get(f"/repos/{full}/commits/{commit_sha}") or {}
        entries = commit.get("files") or []
        parents = commit.get("parents") or []
        result = ChangedFiles(
            True,
            files=_names(entries),
            complete=len(entries) < COMMIT_FILES_CAP,
            base_sha=(parents[0] or {}).get("sha") if parents and isinstance(parents[0], dict) else None,
            head_sha=commit.get("sha"),
            full_name=full,
        )
        if not result.complete:
            result.notes.append(
                f"GitHub returned {len(entries)} files for this commit, which is its per-response limit; "
                "the file list may be truncated."
            )
        return result
    except gh.RateLimited:
        return ChangedFiles(False, reason="The GitHub rate limit was reached.")
    except gh.NotFound:
        target = f"pull request #{pull_number}" if pull_number is not None else f"commit {commit_sha}"
        return ChangedFiles(False, reason=f"GitHub could not find {target} in {full}.")
    except gh.NotConfigured:
        return ChangedFiles(False, reason="The GitHub App is not configured.")
    except gh.GitHubError as exc:
        log(logger, logging.WARNING, "changed files lookup failed", github_status=exc.status)
        return ChangedFiles(False, reason="GitHub returned an error.")
    except (KeyError, TypeError, ValueError, AttributeError):
        return ChangedFiles(False, reason="GitHub returned data in an unexpected format.")
