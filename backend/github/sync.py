"""Repository synchronisation through the GitHub REST API.

Used for the initial sync after a repository is tracked, manual refreshes and
the periodic reconciliation that repairs anything a missed webhook left out.
Every request is read-only. The amount of data per sync is bounded (recent
items only) so a sync costs a predictable number of API calls; rate limits
raise :class:`github.client.RateLimited` and the job is rescheduled.
"""

from __future__ import annotations

from typing import Any

from github import client as gh
from github import store
from github.service import get_repository_item, list_installations
from shared import db
from shared.platform_keys import acct
from shared.timeutil import now_iso

LIMITS = {
    "branches": 100,
    "branch_dates": 25,
    "commits": 30,
    "contributors": 30,
    "pulls": 50,
    "open_pr_details": 20,
    "issues": 50,
    "workflows": 50,
    "runs": 30,
    "releases": 20,
    "tags": 30,
}


class SyncSkipped(Exception):
    """The repository is no longer tracked or accessible; nothing to do."""


def _set_repo(account_id: str, repo_id: int, **fields: Any) -> None:
    names = {f"#f{i}": k for i, k in enumerate(fields)}
    values = {f":v{i}": v for i, v in enumerate(fields.values())}
    db.platform_table().update_item(
        Key={"pk": acct(account_id), "sk": f"REPO#{repo_id}"},
        UpdateExpression="SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields))),
        ConditionExpression="attribute_exists(pk)",
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def sync_repository(account_id: str, repo_id: int, client: gh.InstallationClient | None = None) -> dict[str, int]:
    repo = get_repository_item(account_id, repo_id)
    if not repo.get("tracked") or repo.get("access") == "revoked":
        raise SyncSkipped("repository not tracked")
    installation_id = int(repo["installation_id"])
    active = {i["installation_id"] for i in list_installations(account_id) if i["status"] == "active"}
    if installation_id not in active:
        raise SyncSkipped("installation not active")
    full = repo["full_name"]
    rid = int(repo["repo_id"])
    client = client or gh.InstallationClient(installation_id)
    _set_repo(account_id, rid, sync_status="syncing", sync_started_at=now_iso())
    counts: dict[str, int] = {}
    try:
        info = client.get(f"/repos/{full}")
        store.save_repository(account_id, info, installation_id, access="active")
        default = info.get("default_branch")

        branches = client.list(f"/repos/{full}/branches", limit=LIMITS["branches"])
        names = set()
        for branch in branches:
            names.add(branch["name"])
            store.save_branch(
                account_id,
                rid,
                branch["name"],
                (branch.get("commit") or {}).get("sha"),
                protected=bool(branch.get("protected")),
            )
        for existing in store.query_prefix(account_id, rid, "BRANCH#", newest_first=False):
            if existing.get("name") not in names and not existing.get("deleted") and len(branches) < LIMITS["branches"]:
                store.mark_branch_deleted(account_id, rid, existing["name"])
        counts["branches"] = len(branches)

        commits = client.list(f"/repos/{full}/commits", {"sha": default} if default else None, limit=LIMITS["commits"])
        for commit in commits:
            store.save_commit(account_id, rid, commit, branch=default)
        counts["commits"] = len(commits)
        known = {c["sha"]: c for c in commits}
        if commits and default:
            head = commits[0]
            store.save_branch(
                account_id,
                rid,
                default,
                head["sha"],
                last_commit_at=((head.get("commit") or {}).get("author") or {}).get("date"),
                last_commit_message=store._first_line((head.get("commit") or {}).get("message")),
            )
        # Commit dates for other branches (used for "inactive branch" warnings), bounded.
        dated = 0
        for branch in branches:
            sha = (branch.get("commit") or {}).get("sha")
            if branch["name"] == default or not sha or dated >= LIMITS["branch_dates"]:
                continue
            commit = known.get(sha) or client.get(f"/repos/{full}/commits/{sha}")
            dated += 1
            store.save_commit(account_id, rid, commit, branch=branch["name"])
            store.save_branch(
                account_id,
                rid,
                branch["name"],
                sha,
                last_commit_at=((commit.get("commit") or {}).get("author") or {}).get("date"),
                last_commit_message=store._first_line((commit.get("commit") or {}).get("message")),
            )

        for contributor in client.list(f"/repos/{full}/contributors", limit=LIMITS["contributors"]):
            store.save_contributor(account_id, rid, contributor)

        pulls = client.list(
            f"/repos/{full}/pulls", {"state": "all", "sort": "updated", "direction": "desc"}, limit=LIMITS["pulls"]
        )
        detailed = 0
        for pr in pulls:
            if pr.get("state") == "open" and detailed < LIMITS["open_pr_details"]:
                detailed += 1
                pr = client.get(f"/repos/{full}/pulls/{pr['number']}")  # includes mergeable state
                for review in client.list(f"/repos/{full}/pulls/{pr['number']}/reviews", limit=50):
                    store.save_review(account_id, rid, pr["number"], review)
                sha = (pr.get("head") or {}).get("sha")
                if sha:
                    for check in client.list(f"/repos/{full}/commits/{sha}/check-runs", limit=50, key="check_runs"):
                        store.save_check_run(account_id, rid, check)
            store.save_pull_request(account_id, rid, pr)
        counts["pulls"] = len(pulls)

        issues = client.list(
            f"/repos/{full}/issues", {"state": "all", "sort": "updated", "direction": "desc"}, limit=LIMITS["issues"]
        )
        counts["issues"] = sum(1 for i in issues if store.save_issue(account_id, rid, i) or not i.get("pull_request"))

        try:
            for wf in client.list(f"/repos/{full}/actions/workflows", limit=LIMITS["workflows"], key="workflows"):
                store.save_workflow(account_id, rid, wf)
            runs = client.list(f"/repos/{full}/actions/runs", limit=LIMITS["runs"], key="workflow_runs")
            for run in runs:
                store.save_run(account_id, rid, run)
            counts["runs"] = len(runs)
        except gh.NotFound:
            counts["runs"] = 0  # Actions disabled or permission not granted

        for release in client.list(f"/repos/{full}/releases", limit=LIMITS["releases"]):
            store.save_release(account_id, rid, release)
        for tag in client.list(f"/repos/{full}/tags", limit=LIMITS["tags"]):
            store.save_tag(account_id, rid, tag["name"], (tag.get("commit") or {}).get("sha"))
    except gh.RateLimited as exc:
        _set_repo(
            account_id,
            rid,
            sync_status="rate_limited",
            last_sync_error="GitHub rate limit reached",
            sync_retry_at=now_iso(),
        )
        raise exc
    except gh.NotFound as exc:
        # The installation no longer grants access to this repository.
        from github.service import _revoke_repo

        _revoke_repo(account_id, repo, "not_found")
        raise SyncSkipped("repository no longer accessible") from exc
    except gh.GitHubError as exc:
        _set_repo(account_id, rid, sync_status="error", last_sync_error=f"GitHub error {exc.status}")
        raise
    counts["api_calls"] = client.calls
    _set_repo(account_id, rid, sync_status="ok", last_synced_at=now_iso(), last_sync_error="", sync_counts=counts)
    return counts
