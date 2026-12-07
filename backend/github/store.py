"""Normalisation and idempotent, order-tolerant storage of GitHub entities.

The same functions handle objects from the REST API (initial sync, manual
refresh, reconciliation) and from webhooks, because GitHub uses the same
object shapes in both. Every item carries a ``version`` (usually GitHub's
``updated_at``); an upsert only applies when its version is not older than the
stored one, so duplicate or out-of-order deliveries can never move an entity
backwards. Text that originates from GitHub (titles, commit messages, bodies)
is stored as inert data and rendered as text by the dashboard; it is never
interpreted or executed.
"""

from __future__ import annotations

from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from shared import db
from shared.config import get_settings
from shared.platform_keys import acct, num, repo_partition
from shared.timeutil import now, now_iso, parse_iso

FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "action_required", "startup_failure", "stale", "cancelled"})
OK_CONCLUSIONS = frozenset({"success", "neutral", "skipped"})
_CHECK_RANK = {"queued": "0", "requested": "0", "waiting": "0", "pending": "0", "in_progress": "1", "completed": "2"}


def _clip(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _login(obj: Any) -> str | None:
    return obj.get("login") if isinstance(obj, dict) else None


def _first_line(message: Any, limit: int = 300) -> str | None:
    if not isinstance(message, str):
        return None
    return _clip(message.strip().splitlines()[0] if message.strip() else "", limit)


def _ttl(days: int | None = None) -> int:
    return int(now().timestamp()) + (days or get_settings().github_data_retention_days) * 86400


def upsert(
    pk: str,
    sk: str,
    fields: dict[str, Any],
    version: str | None = None,
    *,
    remove_none: tuple[str, ...] = (),
    ttl: bool = False,
) -> bool:
    """SET ``fields`` unless the stored ``version`` is newer. Returns True when applied."""
    sets: list[str] = ["synced_at = :synced"]
    removes: list[str] = []
    names: dict[str, str] = {}
    values: dict[str, Any] = {":synced": now_iso()}
    for idx, (name, value) in enumerate(fields.items()):
        if value is None:
            if name in remove_none:
                names[f"#a{idx}"] = name
                removes.append(f"#a{idx}")
            continue
        names[f"#a{idx}"] = name
        sets.append(f"#a{idx} = :v{idx}")
        values[f":v{idx}"] = value
    condition = None
    if version is not None:
        sets.append("version = :ver")
        values[":ver"] = version
        condition = "attribute_not_exists(version) OR version <= :ver"
    if ttl:
        sets.append("expires_at = :ttl")
        values[":ttl"] = _ttl()
    kwargs: dict[str, Any] = {
        "Key": {"pk": pk, "sk": sk},
        "UpdateExpression": "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else ""),
        "ExpressionAttributeValues": values,
    }
    if names:
        kwargs["ExpressionAttributeNames"] = names
    if condition:
        kwargs["ConditionExpression"] = condition
    try:
        db.platform_table().update_item(**kwargs)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


# ---------------------------------------------------------------- normalisers


def repo_fields(repo: dict[str, Any]) -> dict[str, Any]:
    return {
        "repo_id": int(repo["id"]),
        "full_name": repo.get("full_name"),
        "name": repo.get("name"),
        "owner": _login(repo.get("owner")) or (repo.get("full_name") or "/").split("/")[0],
        "private": bool(repo.get("private")),
        "html_url": repo.get("html_url"),
        "description": _clip(repo.get("description"), 500),
        "default_branch": repo.get("default_branch"),
        "archived": bool(repo.get("archived")),
        "visibility": repo.get("visibility"),
        "language": repo.get("language"),
        "pushed_at": _normalize_ts(repo.get("pushed_at")),
        "open_issues_count": repo.get("open_issues_count"),
    }


def _normalize_ts(value: Any) -> str | None:
    """GitHub sends ISO strings, but push payloads use epoch seconds for some fields."""
    if value is None:
        return None
    if isinstance(value, int | float):
        from datetime import UTC, datetime

        return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        return parse_iso(str(value)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def pr_fields(pr: dict[str, Any]) -> dict[str, Any]:
    head = pr.get("head") or {}
    base = pr.get("base") or {}
    return {
        "number": int(pr["number"]),
        "title": _clip(pr.get("title"), 300),
        "state": pr.get("state"),
        "draft": bool(pr.get("draft")),
        "merged": bool(pr.get("merged") or pr.get("merged_at")),
        "merged_at": pr.get("merged_at"),
        "closed_at": pr.get("closed_at"),
        "created_at": pr.get("created_at"),
        "updated_at": pr.get("updated_at"),
        "author": _login(pr.get("user")),
        "head_ref": head.get("ref"),
        "head_sha": head.get("sha"),
        "base_ref": base.get("ref"),
        "html_url": pr.get("html_url"),
        # Only present on single-PR responses/webhooks; None means "not known yet".
        "mergeable": pr.get("mergeable"),
        "mergeable_state": pr.get("mergeable_state"),
        "requested_reviewers": [r.get("login") for r in pr.get("requested_reviewers") or [] if r.get("login")][:20],
        "labels": [lbl.get("name") for lbl in pr.get("labels") or [] if isinstance(lbl, dict)][:20],
    }


def issue_fields(issue: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": int(issue["number"]),
        "title": _clip(issue.get("title"), 300),
        "state": issue.get("state"),
        "state_reason": issue.get("state_reason"),
        "author": _login(issue.get("user")),
        "labels": [lbl.get("name") for lbl in issue.get("labels") or [] if isinstance(lbl, dict)][:20],
        "assignees": [_login(a) for a in issue.get("assignees") or [] if _login(a)][:20],
        "comments": issue.get("comments"),
        "created_at": issue.get("created_at"),
        "updated_at": issue.get("updated_at"),
        "closed_at": issue.get("closed_at"),
        "html_url": issue.get("html_url"),
    }


def run_fields(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": int(run["id"]),
        "name": _clip(run.get("name") or run.get("display_title"), 200),
        "display_title": _clip(run.get("display_title"), 300),
        "workflow_id": run.get("workflow_id"),
        "run_number": run.get("run_number"),
        "run_attempt": run.get("run_attempt"),
        "event": run.get("event"),
        "status": run.get("status"),
        "conclusion": run.get("conclusion"),
        "head_branch": run.get("head_branch"),
        "head_sha": run.get("head_sha"),
        "html_url": run.get("html_url"),
        "created_at": run.get("created_at"),
        "updated_at": run.get("updated_at"),
        "actor": _login(run.get("actor")),
    }


def check_fields(check: dict[str, Any]) -> dict[str, Any]:
    return {
        "check_id": int(check["id"]),
        "name": _clip(check.get("name"), 200),
        "status": check.get("status"),
        "conclusion": check.get("conclusion"),
        "head_sha": check.get("head_sha"),
        "started_at": check.get("started_at"),
        "completed_at": check.get("completed_at"),
        "html_url": check.get("html_url"),
        "app": ((check.get("app") or {}).get("slug")),
    }


def suite_fields(suite: dict[str, Any]) -> dict[str, Any]:
    return {
        "suite_id": int(suite["id"]),
        "status": suite.get("status"),
        "conclusion": suite.get("conclusion"),
        "head_branch": suite.get("head_branch"),
        "head_sha": suite.get("head_sha"),
        "updated_at": suite.get("updated_at"),
        "app": ((suite.get("app") or {}).get("slug")),
    }


def release_fields(release: dict[str, Any]) -> dict[str, Any]:
    return {
        "release_id": int(release["id"]),
        "tag_name": release.get("tag_name"),
        "name": _clip(release.get("name"), 200),
        "draft": bool(release.get("draft")),
        "prerelease": bool(release.get("prerelease")),
        "published_at": release.get("published_at"),
        "created_at": release.get("created_at"),
        "html_url": release.get("html_url"),
        "author": _login(release.get("author")),
    }


# ---------------------------------------------------------------- writers


def save_repository(account_id: str, repo: dict[str, Any], installation_id: int, **extra: Any) -> None:
    fields = {**repo_fields(repo), "installation_id": int(installation_id), "account_id": account_id, **extra}
    fields["item_type"] = "repository"
    upsert(acct(account_id), f"REPO#{int(repo['id'])}", fields, remove_none=("description",))


def save_branch(account_id: str, repo_id: int, name: str, head_sha: str | None, **extra: Any) -> bool:
    fields = {"name": name, "head_sha": head_sha, "deleted": False, "account_id": account_id, **extra}
    version = extra.get("last_commit_at") or None
    return upsert(repo_partition(account_id, repo_id), f"BRANCH#{name}", fields, version, remove_none=("deleted_at",))


def mark_branch_deleted(account_id: str, repo_id: int, name: str) -> None:
    upsert(
        repo_partition(account_id, repo_id),
        f"BRANCH#{name}",
        {"name": name, "deleted": True, "deleted_at": now_iso(), "account_id": account_id},
    )


def save_commit(account_id: str, repo_id: int, commit: dict[str, Any], branch: str | None = None) -> None:
    """Accepts REST commit objects (``sha``/``commit``) and push-payload commits (``id``)."""
    sha = commit.get("sha") or commit.get("id")
    if not sha:
        return
    inner = commit.get("commit") or {}
    author = inner.get("author") or commit.get("author") or {}
    fields = {
        "sha": sha,
        "message": _first_line(inner.get("message") or commit.get("message"), 500),
        "author_name": _clip(author.get("name"), 200),
        "author_login": _login(commit.get("author")) or (commit.get("author") or {}).get("username"),
        "committed_at": _normalize_ts(author.get("date") or commit.get("timestamp")),
        "html_url": commit.get("html_url") or commit.get("url"),
        "branch": branch,
        "account_id": account_id,
    }
    if fields["html_url"] and not str(fields["html_url"]).startswith("https://github.com/"):
        fields["html_url"] = None
    upsert(repo_partition(account_id, repo_id), f"COMMIT#{sha}", fields, ttl=True)


def save_pull_request(account_id: str, repo_id: int, pr: dict[str, Any]) -> bool:
    fields = {**pr_fields(pr), "account_id": account_id}
    return upsert(
        repo_partition(account_id, repo_id),
        f"PR#{num(fields['number'])}",
        fields,
        fields.get("updated_at"),
        remove_none=("merged_at", "closed_at", "mergeable", "mergeable_state"),
    )


def save_review(account_id: str, repo_id: int, pr_number: int, review: dict[str, Any]) -> bool:
    login = _login(review.get("user"))
    if not login:
        return False
    state = (review.get("state") or "").upper()
    if state not in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED"):
        return False
    return upsert(
        repo_partition(account_id, repo_id),
        f"REVIEW#{num(pr_number)}#{login}",
        {
            "pr_number": int(pr_number),
            "reviewer": login,
            "state": state,
            "submitted_at": review.get("submitted_at"),
            "account_id": account_id,
        },
        review.get("submitted_at"),
    )


def save_issue(account_id: str, repo_id: int, issue: dict[str, Any]) -> bool:
    if issue.get("pull_request"):
        return False  # the Issues API also returns pull requests
    fields = {**issue_fields(issue), "account_id": account_id}
    return upsert(
        repo_partition(account_id, repo_id),
        f"ISSUE#{num(fields['number'])}",
        fields,
        fields.get("updated_at"),
        remove_none=("closed_at", "state_reason"),
    )


def save_workflow(account_id: str, repo_id: int, wf: dict[str, Any]) -> None:
    upsert(
        repo_partition(account_id, repo_id),
        f"WORKFLOW#{int(wf['id'])}",
        {
            "workflow_id": int(wf["id"]),
            "name": _clip(wf.get("name"), 200),
            "path": wf.get("path"),
            "state": wf.get("state"),
            "html_url": wf.get("html_url"),
            "account_id": account_id,
        },
    )


def save_run(account_id: str, repo_id: int, run: dict[str, Any]) -> bool:
    fields = {**run_fields(run), "account_id": account_id}
    version = f"{fields.get('updated_at') or ''}#{num(fields.get('run_attempt') or 1, 4)}"
    return upsert(
        repo_partition(account_id, repo_id),
        f"RUN#{num(fields['run_id'], 20)}",
        fields,
        version,
        remove_none=("conclusion",),
        ttl=True,
    )


def save_check_run(account_id: str, repo_id: int, check: dict[str, Any]) -> bool:
    fields = {**check_fields(check), "account_id": account_id}
    if not fields.get("head_sha"):
        return False
    rank = _CHECK_RANK.get(fields.get("status") or "", "0")
    version = f"{rank}#{fields.get('completed_at') or fields.get('started_at') or ''}"
    return upsert(
        repo_partition(account_id, repo_id),
        f"CHECK#{fields['head_sha']}#{num(fields['check_id'], 20)}",
        fields,
        version,
        remove_none=("conclusion",),
        ttl=True,
    )


def save_check_suite(account_id: str, repo_id: int, suite: dict[str, Any]) -> bool:
    fields = {**suite_fields(suite), "account_id": account_id}
    if not fields.get("head_sha"):
        return False
    return upsert(
        repo_partition(account_id, repo_id),
        f"SUITE#{fields['head_sha']}#{num(fields['suite_id'], 20)}",
        fields,
        fields.get("updated_at"),
        remove_none=("conclusion",),
        ttl=True,
    )


def save_release(account_id: str, repo_id: int, release: dict[str, Any]) -> None:
    fields = {**release_fields(release), "account_id": account_id}
    upsert(
        repo_partition(account_id, repo_id),
        f"RELEASE#{num(fields['release_id'], 20)}",
        fields,
        remove_none=("published_at",),
    )


def delete_release(account_id: str, repo_id: int, release_id: int) -> None:
    db.platform_table().delete_item(
        Key={"pk": repo_partition(account_id, repo_id), "sk": f"RELEASE#{num(release_id, 20)}"}
    )


def save_tag(account_id: str, repo_id: int, name: str, sha: str | None) -> None:
    upsert(repo_partition(account_id, repo_id), f"TAG#{name}", {"name": name, "sha": sha, "account_id": account_id})


def delete_tag(account_id: str, repo_id: int, name: str) -> None:
    db.platform_table().delete_item(Key={"pk": repo_partition(account_id, repo_id), "sk": f"TAG#{name}"})


def save_contributor(account_id: str, repo_id: int, contributor: dict[str, Any]) -> None:
    login = contributor.get("login")
    if not login:
        return
    upsert(
        repo_partition(account_id, repo_id),
        f"CONTRIB#{login}",
        {
            "login": login,
            "contributions": contributor.get("contributions"),
            "html_url": contributor.get("html_url"),
            "type": contributor.get("type"),
            "account_id": account_id,
        },
    )


# ---------------------------------------------------------------- readers


def query_prefix(account_id: str, repo_id: int | str, prefix: str, *, newest_first: bool = True, cap: int = 1000):
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(repo_partition(account_id, repo_id)) & Key("sk").begins_with(prefix),
        "ScanIndexForward": not newest_first,
    }
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
        if "LastEvaluatedKey" not in resp or len(items) >= cap:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return items[:cap]


def get_entity(account_id: str, repo_id: int | str, sk: str) -> dict[str, Any] | None:
    item = db.platform_table().get_item(Key={"pk": repo_partition(account_id, repo_id), "sk": sk}).get("Item")
    if item and item.get("account_id") == account_id:
        return item
    return None


def checks_state(account_id: str, repo_id: int | str, sha: str | None) -> dict[str, Any]:
    """Aggregate check runs for a commit. ``unknown`` when GitHub has reported nothing (never assumed green)."""
    if not sha:
        return {"state": "unknown", "total": 0, "failed": 0, "pending": 0, "passed": 0}
    checks = query_prefix(account_id, repo_id, f"CHECK#{sha}#", cap=200)
    failed = sum(1 for c in checks if c.get("status") == "completed" and c.get("conclusion") in FAILED_CONCLUSIONS)
    pending = sum(1 for c in checks if c.get("status") != "completed")
    passed = sum(1 for c in checks if c.get("status") == "completed" and c.get("conclusion") in OK_CONCLUSIONS)
    if not checks:
        state = "unknown"
    elif failed:
        state = "failure"
    elif pending:
        state = "pending"
    elif passed == len(checks):
        state = "success"
    else:
        state = "unknown"
    return {"state": state, "total": len(checks), "failed": failed, "pending": pending, "passed": passed}


def review_state(account_id: str, repo_id: int | str, pr: dict[str, Any]) -> dict[str, Any]:
    reviews = query_prefix(account_id, repo_id, f"REVIEW#{num(int(pr['number']))}#", cap=100)
    latest: dict[str, str] = {}
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        if review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[review["reviewer"]] = review["state"]
    approvals = sum(1 for s in latest.values() if s == "APPROVED")
    changes = sum(1 for s in latest.values() if s == "CHANGES_REQUESTED")
    requested = len(pr.get("requested_reviewers") or [])
    if changes:
        decision = "changes_requested"
    elif approvals and not requested:
        decision = "approved"
    elif requested or not latest:
        decision = "review_required"
    else:
        decision = "approved" if approvals else "review_required"
    return {
        "decision": decision,
        "approvals": approvals,
        "changes_requested": changes,
        "requested": requested,
        "reviews": len(reviews),
    }


def merge_state(pr: dict[str, Any]) -> str:
    """``conflicts`` | ``clean`` | ``blocked`` | ``behind`` | ``unknown`` (GitHub computes mergeability lazily)."""
    state = pr.get("mergeable_state")
    if pr.get("mergeable") is False or state == "dirty":
        return "conflicts"
    if state in ("clean", "has_hooks", "unstable"):
        return "clean"
    if state in ("blocked", "behind", "draft"):
        return state
    return "unknown"
