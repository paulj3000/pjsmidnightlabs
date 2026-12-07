"""Apply GitHub webhook deliveries to the platform store.

Ownership: the account is resolved from ``installation.id`` through the
``GHINST#<id>`` ownership record (written only after the OAuth-verified connect
flow). Deliveries for unknown installations, or for repositories the account
does not track, are acknowledged and dropped (``ignored``) — they can never
create data in any account. A repository must also belong to the same
installation that signed the delivery.

Idempotency: a ``GHDELIVERY#<id>`` record is written after a delivery has been
applied; redeliveries are skipped. Entity writes are version-guarded and
activity events carry a dedupe guard, so a crash between the two steps is
also safe.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError

from activity.service import record_activity
from github import store
from github.service import _revoke_repo, _save_installation, enqueue, owner_of_installation
from shared import db
from shared.platform_keys import acct, delivery
from shared.timeutil import now, now_iso, parse_iso

DELIVERY_TTL_SECONDS = 7 * 86400


class Ignored(Exception):
    """The delivery is valid but not attributable to a tracked repository (acknowledged, not stored)."""


def already_processed(delivery_id: str) -> bool:
    item = db.platform_table().get_item(Key={"pk": delivery(delivery_id), "sk": "DELIVERY"}).get("Item")
    return item is not None


def mark_processed(delivery_id: str, event: str, account_id: str | None, outcome: str) -> None:
    item = {
        "pk": delivery(delivery_id),
        "sk": "DELIVERY",
        "event": event,
        "outcome": outcome,
        "processed_at": now_iso(),
        "expires_at": int(now().timestamp()) + DELIVERY_TTL_SECONDS,
    }
    if account_id:
        item["account_id"] = account_id
    try:
        db.platform_table().put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def _projects_for_repo(account_id: str, repo_id: int, cache: dict) -> list[str]:
    if account_id not in cache:
        from projects.service import load_projects

        cache[account_id] = load_projects(account_id)
    return [p["project_id"] for p in cache[account_id] if str(repo_id) in p["repository_ids"]]


def _occurred(value: Any):
    try:
        return parse_iso(value) if value else now()
    except (ValueError, TypeError):
        return now()


def handle(event: str, delivery_id: str, payload: dict[str, Any], cache: dict) -> str:
    """Apply one delivery. Returns an outcome label for logs."""
    installation_id = (payload.get("installation") or {}).get("id")
    if not installation_id:
        raise Ignored("no installation")
    account_id = owner_of_installation(installation_id)
    if not account_id:
        raise Ignored("unknown installation")

    if event == "installation":
        return _installation(account_id, int(installation_id), payload, delivery_id)
    if event == "installation_repositories":
        return _installation_repositories(account_id, int(installation_id), payload, delivery_id)

    repository = payload.get("repository") or {}
    if not repository.get("id"):
        raise Ignored("no repository")
    repo_id = int(repository["id"])
    repo = db.platform_table().get_item(Key={"pk": acct(account_id), "sk": f"REPO#{repo_id}"}).get("Item")
    if not repo or repo.get("account_id") != account_id:
        raise Ignored("repository unknown to account")
    if int(repo.get("installation_id", 0)) != int(installation_id):
        raise Ignored("repository belongs to a different installation")
    if not repo.get("tracked") or repo.get("access") == "revoked":
        raise Ignored("repository not tracked")

    ctx = {
        "account_id": account_id,
        "repo_id": repo_id,
        "repo_name": repository.get("full_name") or repo.get("full_name"),
        "repo_url": repository.get("html_url") or repo.get("html_url"),
        "projects": _projects_for_repo(account_id, repo_id, cache),
        "delivery_id": delivery_id,
        "sender": (payload.get("sender") or {}).get("login"),
    }
    handler = HANDLERS.get(event)
    if handler is None:
        raise Ignored("unsupported event")
    outcome = handler(ctx, payload)
    db.platform_table().update_item(
        Key={"pk": acct(account_id), "sk": f"REPO#{repo_id}"},
        UpdateExpression="SET last_event_at = :now",
        ExpressionAttributeValues={":now": now_iso()},
    )
    return outcome


def _activity(ctx: dict, type: str, title: str, **kw: Any) -> None:
    record_activity(
        ctx["account_id"],
        type=type,
        title=title,
        project_ids=ctx["projects"],
        repo_id=ctx["repo_id"],
        repo_name=ctx["repo_name"],
        actor=kw.pop("actor", ctx["sender"]),
        dedupe_key=kw.pop("dedupe_key", f"gh:{ctx['delivery_id']}:{type}"),
        **kw,
    )


# ---------------------------------------------------------------- installation events


def _installation(account_id: str, installation_id: int, payload: dict, delivery_id: str) -> str:
    action = payload.get("action")
    inst = payload.get("installation") or {}
    if action in ("deleted",):
        db.platform_table().update_item(
            Key={"pk": acct(account_id), "sk": f"GHINST#{installation_id}"},
            UpdateExpression="SET #s = :s, updated_at = :now",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":s": "revoked", ":now": now_iso()},
        )
        db.platform_table().delete_item(Key={"pk": f"GHINST#{installation_id}", "sk": "OWNER"})
        from github.service import revoke_installation_repositories

        count = revoke_installation_repositories(account_id, installation_id, "installation_deleted")
        record_activity(
            account_id,
            type="github.installation.revoked",
            severity="warning",
            title="GitHub App was uninstalled",
            summary=f"{count} repositories lost access.",
            dedupe_key=f"inst-del:{installation_id}",
        )
        return "installation_revoked"
    if action in ("suspend", "unsuspend", "new_permissions_accepted", "created"):
        if action == "suspend":
            inst = {**inst, "suspended_at": inst.get("suspended_at") or now_iso()}
        elif action == "unsuspend":
            inst = {**inst, "suspended_at": None}
        _save_installation(account_id, inst, None)
        record_activity(
            account_id,
            type=f"github.installation.{action}",
            title=f"GitHub installation {action.replace('_', ' ')}",
            severity="warning" if action == "suspend" else "info",
            dedupe_key=f"gh:{delivery_id}:installation",
        )
        return f"installation_{action}"
    return "ignored"


def _installation_repositories(account_id: str, installation_id: int, payload: dict, delivery_id: str) -> str:
    for repo in payload.get("repositories_added") or []:
        existing = (
            db.platform_table().get_item(Key={"pk": acct(account_id), "sk": f"REPO#{int(repo['id'])}"}).get("Item")
        )
        extra: dict[str, Any] = {"access": "active"}
        if not existing:
            extra.update({"tracked": False, "sync_status": "never", "discovered_at": now_iso()})
        store.save_repository(
            account_id,
            {**repo, "owner": {"login": (repo.get("full_name") or "/").split("/")[0]}},
            installation_id,
            **extra,
        )
    removed = 0
    for repo in payload.get("repositories_removed") or []:
        existing = (
            db.platform_table().get_item(Key={"pk": acct(account_id), "sk": f"REPO#{int(repo['id'])}"}).get("Item")
        )
        if existing and existing.get("account_id") == account_id and existing.get("access") != "revoked":
            _revoke_repo(account_id, existing, "access_removed")
            removed += 1
            record_activity(
                account_id,
                type="github.repository.access_revoked",
                severity="warning",
                title=f"Access to {existing.get('full_name')} was removed",
                repo_id=existing["repo_id"],
                repo_name=existing.get("full_name"),
                dedupe_key=f"gh:{delivery_id}:revoked:{repo['id']}",
            )
    added = len(payload.get("repositories_added") or [])
    if added:
        record_activity(
            account_id,
            type="github.repository.access_granted",
            title=f"{added} repositories became available",
            dedupe_key=f"gh:{delivery_id}:added",
        )
    return f"repositories_added={added},removed={removed}"


# ---------------------------------------------------------------- repository events


def _push(ctx: dict, payload: dict) -> str:
    ref = payload.get("ref") or ""
    a, rid = ctx["account_id"], ctx["repo_id"]
    if ref.startswith("refs/tags/"):
        tag = ref.removeprefix("refs/tags/")
        if payload.get("deleted"):
            store.delete_tag(a, rid, tag)
        else:
            store.save_tag(a, rid, tag, payload.get("after"))
        return "tag"
    if not ref.startswith("refs/heads/"):
        return "ignored"
    branch = ref.removeprefix("refs/heads/")
    if payload.get("deleted"):
        store.mark_branch_deleted(a, rid, branch)
        return "branch_deleted"
    commits = payload.get("commits") or []
    for commit in commits:
        sha = commit.get("id")
        store.save_commit(
            a,
            rid,
            {**commit, "html_url": f"{ctx['repo_url']}/commit/{sha}" if ctx["repo_url"] else None},
            branch=branch,
        )
    head = payload.get("head_commit") or {}
    store.save_branch(
        a,
        rid,
        branch,
        payload.get("after"),
        last_commit_at=store._normalize_ts(head.get("timestamp")),
        last_commit_message=store._first_line(head.get("message")),
        last_pusher=(payload.get("pusher") or {}).get("name"),
    )
    count = len(commits)
    if count:
        title = f"{ctx['sender'] or 'Someone'} pushed {count} commit{'s' if count != 1 else ''} to {branch}"
        _activity(
            ctx,
            "github.push",
            title,
            summary=store._first_line(head.get("message")),
            url=payload.get("compare") if str(payload.get("compare", "")).startswith("https://github.com/") else None,
            occurred_at=_occurred(head.get("timestamp")),
            details={
                "branch": branch,
                "commits": count,
                "head_sha": payload.get("after"),
                "forced": bool(payload.get("forced")),
            },
        )
    return "push"


PR_ACTIVITY = {
    "opened": ("info", "opened"),
    "reopened": ("info", "reopened"),
    "ready_for_review": ("info", "marked ready for review"),
    "converted_to_draft": ("debug", "converted to draft"),
    "review_requested": ("info", "requested a review on"),
}


def _pull_request(ctx: dict, payload: dict) -> str:
    pr = payload.get("pull_request") or {}
    action = payload.get("action")
    applied = store.save_pull_request(ctx["account_id"], ctx["repo_id"], pr)
    number = pr.get("number")
    title = pr.get("title") or ""
    details = {"number": number, "head_ref": (pr.get("head") or {}).get("ref"), "action": action}
    if action == "closed":
        merged = bool(pr.get("merged"))
        _activity(
            ctx,
            "github.pull_request.merged" if merged else "github.pull_request.closed",
            f"PR #{number} {'merged' if merged else 'closed'}: {title}",
            severity="success" if merged else "info",
            url=pr.get("html_url"),
            details=details,
            occurred_at=_occurred(pr.get("closed_at")),
        )
    elif action in PR_ACTIVITY:
        severity, verb = PR_ACTIVITY[action]
        _activity(
            ctx,
            f"github.pull_request.{action}",
            f"PR #{number} {verb}: {title}",
            severity=severity,
            url=pr.get("html_url"),
            details=details,
        )
    return "pull_request" if applied else "pull_request_stale"


def _pull_request_review(ctx: dict, payload: dict) -> str:
    pr = payload.get("pull_request") or {}
    review = payload.get("review") or {}
    if payload.get("action") not in ("submitted", "edited", "dismissed"):
        return "ignored"
    if payload.get("action") == "dismissed":
        review = {**review, "state": "DISMISSED"}
    store.save_review(ctx["account_id"], ctx["repo_id"], pr.get("number"), review)
    if pr:
        store.save_pull_request(ctx["account_id"], ctx["repo_id"], pr)
    state = (review.get("state") or "").lower().replace("_", " ")
    severity = {"approved": "success", "changes requested": "warning"}.get(state, "info")
    _activity(
        ctx,
        "github.pull_request.review",
        f"PR #{pr.get('number')} review: {state}",
        actor=(review.get("user") or {}).get("login") or ctx["sender"],
        severity=severity,
        url=review.get("html_url") or pr.get("html_url"),
        details={"number": pr.get("number"), "state": review.get("state")},
    )
    return "review"


def _issues(ctx: dict, payload: dict) -> str:
    issue = payload.get("issue") or {}
    store.save_issue(ctx["account_id"], ctx["repo_id"], issue)
    action = payload.get("action")
    if action in ("opened", "closed", "reopened"):
        _activity(
            ctx,
            f"github.issue.{action}",
            f"Issue #{issue.get('number')} {action}: {issue.get('title') or ''}",
            url=issue.get("html_url"),
            severity="info",
            details={"number": issue.get("number")},
        )
    return "issue"


def _issue_comment(ctx: dict, payload: dict) -> str:
    if payload.get("action") != "created":
        return "ignored"
    issue = payload.get("issue") or {}
    comment = payload.get("comment") or {}
    kind = "PR" if issue.get("pull_request") else "Issue"
    _activity(
        ctx,
        "github.issue_comment",
        f"Comment on {kind} #{issue.get('number')}: {issue.get('title') or ''}",
        summary=(comment.get("body") or "")[:300],
        severity="debug",
        url=comment.get("html_url"),
        actor=(comment.get("user") or {}).get("login") or ctx["sender"],
        details={"number": issue.get("number"), "pull_request": bool(issue.get("pull_request"))},
    )
    return "comment"


def _workflow_run(ctx: dict, payload: dict) -> str:
    run = payload.get("workflow_run") or {}
    applied = store.save_run(ctx["account_id"], ctx["repo_id"], run)
    if payload.get("action") == "completed" and applied:
        conclusion = run.get("conclusion") or "unknown"
        severity = (
            "success" if conclusion == "success" else ("error" if conclusion in store.FAILED_CONCLUSIONS else "info")
        )
        _activity(
            ctx,
            "github.workflow_run.completed",
            f"{run.get('name') or 'Workflow'} #{run.get('run_number')} {conclusion} on {run.get('head_branch')}",
            severity=severity,
            url=run.get("html_url"),
            occurred_at=_occurred(run.get("updated_at")),
            details={
                "conclusion": conclusion,
                "head_sha": run.get("head_sha"),
                "branch": run.get("head_branch"),
                "run_id": run.get("id"),
            },
        )
    return "workflow_run" if applied else "workflow_run_stale"


def _check_run(ctx: dict, payload: dict) -> str:
    check = payload.get("check_run") or {}
    applied = store.save_check_run(ctx["account_id"], ctx["repo_id"], check)
    if applied and check.get("status") == "completed" and check.get("conclusion") in store.FAILED_CONCLUSIONS:
        _activity(
            ctx,
            "github.check_run.failed",
            f"Check {check.get('name')} {check.get('conclusion')}",
            severity="warning",
            url=check.get("html_url"),
            details={"head_sha": check.get("head_sha"), "conclusion": check.get("conclusion")},
        )
    return "check_run"


def _check_suite(ctx: dict, payload: dict) -> str:
    store.save_check_suite(ctx["account_id"], ctx["repo_id"], payload.get("check_suite") or {})
    return "check_suite"


def _release(ctx: dict, payload: dict) -> str:
    release = payload.get("release") or {}
    action = payload.get("action")
    if action == "deleted":
        store.delete_release(ctx["account_id"], ctx["repo_id"], int(release["id"]))
        return "release_deleted"
    store.save_release(ctx["account_id"], ctx["repo_id"], release)
    if action in ("published", "released", "prereleased"):
        _activity(
            ctx,
            "github.release.published",
            f"Release {release.get('name') or release.get('tag_name')} published",
            severity="success",
            url=release.get("html_url"),
            details={"tag": release.get("tag_name")},
        )
    return "release"


def _create(ctx: dict, payload: dict) -> str:
    ref, ref_type = payload.get("ref"), payload.get("ref_type")
    if ref_type == "branch" and ref:
        store.save_branch(ctx["account_id"], ctx["repo_id"], ref, None, created_at=now_iso())
        _activity(ctx, "github.branch.created", f"Branch {ref} created", severity="info", details={"branch": ref})
    elif ref_type == "tag" and ref:
        store.save_tag(ctx["account_id"], ctx["repo_id"], ref, None)
    return f"create_{ref_type}"


def _delete(ctx: dict, payload: dict) -> str:
    ref, ref_type = payload.get("ref"), payload.get("ref_type")
    if ref_type == "branch" and ref:
        store.mark_branch_deleted(ctx["account_id"], ctx["repo_id"], ref)
        _activity(ctx, "github.branch.deleted", f"Branch {ref} deleted", severity="debug", details={"branch": ref})
    elif ref_type == "tag" and ref:
        store.delete_tag(ctx["account_id"], ctx["repo_id"], ref)
    return f"delete_{ref_type}"


def _repository(ctx: dict, payload: dict) -> str:
    repo = payload.get("repository") or {}
    action = payload.get("action")
    item = db.platform_table().get_item(Key={"pk": acct(ctx["account_id"]), "sk": f"REPO#{ctx['repo_id']}"}).get("Item")
    if action == "deleted" and item:
        _revoke_repo(ctx["account_id"], item, "repository_deleted")
    elif item:
        store.save_repository(ctx["account_id"], repo, int(item["installation_id"]))
    if action in ("renamed", "archived", "unarchived", "deleted", "transferred", "privatized", "publicized"):
        _activity(
            ctx,
            f"github.repository.{action}",
            f"Repository {repo.get('full_name')} {action}",
            severity="warning" if action in ("deleted", "transferred") else "info",
            url=repo.get("html_url"),
        )
    return f"repository_{action}"


HANDLERS = {
    "push": _push,
    "pull_request": _pull_request,
    "pull_request_review": _pull_request_review,
    "issues": _issues,
    "issue_comment": _issue_comment,
    "workflow_run": _workflow_run,
    "check_run": _check_run,
    "check_suite": _check_suite,
    "release": _release,
    "create": _create,
    "delete": _delete,
    "repository": _repository,
}


def resync(installation_id: Any, repo_id: Any) -> str:
    """Oversized delivery: refresh the repository through the API instead."""
    account_id = owner_of_installation(installation_id) if installation_id else None
    if not account_id or not repo_id:
        raise Ignored("cannot attribute oversized delivery")
    enqueue({"kind": "sync", "account_id": account_id, "repo_id": int(repo_id), "reason": "oversized_webhook"})
    return "resync_queued"
