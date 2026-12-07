"""GitHub Manager (dashboard side): installations, repository selection, refresh and read models.

Connecting an installation (ADR-0011):

1. The dashboard asks ``GET /v1/github`` for an install/authorize URL. It
   carries a ``state`` value HMAC-signed with a server secret and bound to the
   caller's account (expires after 30 minutes).
2. GitHub sends the user back to ``/github/callback`` with ``code`` (the App
   requests user authorization during installation) and ``installation_id``.
3. ``POST /v1/github/installations`` verifies the state, exchanges the code for
   a *user* token and asks GitHub which installations of this App that user
   can administer (``GET /user/installations``). Only those can be claimed,
   so nobody can attach an installation they do not control by guessing an id.
   The user token is discarded immediately; it is never stored.
4. Ownership is recorded with a conditional write on ``GHINST#<id>``: an
   installation belongs to exactly one Midnight Labs account.

The browser never receives GitHub credentials of any kind.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from activity.service import record_activity, record_audit
from github import client as gh
from github import store
from github.config import load_config
from shared import db
from shared.config import get_settings
from shared.errors import ApiError, bad_request, conflict, forbidden, not_found, too_many, validation_error
from shared.pagination import decode_offset_cursor, encode_cursor
from shared.platform_keys import INSTALLATIONS_GSI_PK, acct, installation_owner, num
from shared.timeutil import now, now_iso, parse_iso

STATE_TTL_SECONDS = 1800
MANUAL_SYNC_COOLDOWN_SECONDS = 60
RESOURCES = (
    "branches",
    "commits",
    "pulls",
    "issues",
    "runs",
    "checks",
    "releases",
    "tags",
    "contributors",
    "workflows",
)


# ---------------------------------------------------------------- state


def _sign(payload: bytes, secret: str) -> str:
    return base64.urlsafe_b64encode(hmac.new(secret.encode(), payload, hashlib.sha256).digest()).decode().rstrip("=")


def make_state(account_id: str, at: float | None = None) -> str:
    config = load_config()
    body = json.dumps(
        {"a": account_id, "e": int((at or time.time()) + STATE_TTL_SECONDS), "n": secrets.token_hex(8)},
        separators=(",", ":"),
    ).encode()
    encoded = base64.urlsafe_b64encode(body).decode().rstrip("=")
    return f"{encoded}.{_sign(encoded.encode(), config.signing_secret)}"


def verify_state(state: Any, account_id: str) -> None:
    config = load_config()
    if not isinstance(state, str) or "." not in state or len(state) > 512:
        raise forbidden("The GitHub connection request is invalid or expired. Start again.", "invalid_state")
    encoded, signature = state.rsplit(".", 1)
    if not hmac.compare_digest(signature, _sign(encoded.encode(), config.signing_secret)):
        raise forbidden("The GitHub connection request is invalid or expired. Start again.", "invalid_state")
    try:
        data = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except ValueError as exc:
        raise forbidden("The GitHub connection request is invalid.", "invalid_state") from exc
    if data.get("a") != account_id or int(data.get("e", 0)) < time.time():
        raise forbidden("The GitHub connection request is invalid or expired. Start again.", "invalid_state")


# ---------------------------------------------------------------- queue


def enqueue(message: dict[str, Any], delay_seconds: int = 0) -> None:
    settings = get_settings()
    if not settings.github_queue_url:
        raise ApiError(503, "github_unavailable", "GitHub processing is not configured.")
    db.sqs_client().send_message(
        QueueUrl=settings.github_queue_url,
        MessageBody=json.dumps(message, separators=(",", ":")),
        DelaySeconds=max(0, min(900, int(delay_seconds))),
    )


# ---------------------------------------------------------------- installations


def public_installation(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "installation_id": int(item["installation_id"]),
        "account_login": item.get("account_login"),
        "account_type": item.get("account_type"),
        "html_url": item.get("html_url"),
        "repository_selection": item.get("repository_selection"),
        "status": item.get("status", "active"),
        "permissions": dict(item.get("permissions") or {}),
        "connected_at": item.get("connected_at"),
        "updated_at": item.get("updated_at"),
    }


def list_installations(account_id: str) -> list[dict[str, Any]]:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(acct(account_id)) & Key("sk").begins_with("GHINST#")
    )
    return [public_installation(i) for i in resp.get("Items", []) if i.get("account_id") == account_id]


def _installation_item(account_id: str, installation_id: int) -> dict[str, Any]:
    item = (
        db.platform_table()
        .get_item(Key={"pk": acct(account_id), "sk": f"GHINST#{int(installation_id)}"}, ConsistentRead=True)
        .get("Item")
    )
    if not item or item.get("account_id") != account_id:
        raise not_found("GitHub installation not found.")
    return item


def owner_of_installation(installation_id: int | str) -> str | None:
    item = (
        db.platform_table()
        .get_item(Key={"pk": installation_owner(installation_id), "sk": "OWNER"}, ConsistentRead=True)
        .get("Item")
    )
    return item.get("account_id") if item else None


def github_status(account_id: str) -> dict[str, Any]:
    config = load_config()
    settings = get_settings()
    result: dict[str, Any] = {
        "configured": config.configured,
        "webhooks_enabled": config.webhooks_enabled,
        "app_slug": config.app_slug or None,
        "installations": list_installations(account_id),
        "install_url": None,
        "authorize_url": None,
    }
    if config.configured:
        state = make_state(account_id)
        q = urllib.parse.urlencode({"state": state})
        result["install_url"] = (
            f"{settings.github_web_url}/apps/{urllib.parse.quote(config.app_slug)}/installations/new?{q}"
        )
        result["authorize_url"] = f"{settings.github_web_url}/login/oauth/authorize?" + urllib.parse.urlencode(
            {"client_id": config.client_id, "state": state}
        )
    elif config.invalid:
        result["setup_hint"] = (
            "The GitHub App credentials are stored but not usable ("
            + ", ".join(config.invalid)
            + "). The platform owner must store a valid PEM private key for the App "
            "(see docs/github/github-app-setup.md)."
        )
    else:
        result["setup_hint"] = (
            "The GitHub App has not been configured for this deployment yet. The platform owner must register the "
            "GitHub App and store its credentials (see docs/github/github-app-setup.md)."
        )
    return result


def connect_installations(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])
    unknown = sorted(set(payload) - {"code", "state", "installation_id", "setup_action"})
    if unknown:
        raise validation_error([{"field": unknown[0][:64], "issue": "unknown field"}])
    code = payload.get("code")
    if not isinstance(code, str) or not 1 <= len(code) <= 256 or not code.replace("-", "").replace("_", "").isalnum():
        raise validation_error([{"field": "code", "issue": "required GitHub authorization code"}])
    wanted = payload.get("installation_id")
    if wanted is not None:
        if isinstance(wanted, str) and wanted.isdigit():
            wanted = int(wanted)
        if not isinstance(wanted, int) or isinstance(wanted, bool) or wanted < 1:
            raise validation_error([{"field": "installation_id", "issue": "must be a positive integer"}])
    verify_state(payload.get("state"), account_id)
    config = load_config()
    if not config.configured:
        raise ApiError(503, "github_not_configured", "The GitHub App is not configured for this deployment.")

    try:
        user_token = gh.exchange_oauth_code(code)
        accessible = gh.user_installations(user_token)
    except gh.GitHubError as exc:
        raise forbidden(
            "GitHub did not accept the authorization. Start the connection again.", "github_oauth_failed"
        ) from exc
    finally:
        user_token = None  # never stored

    ours = [i for i in accessible if str(i.get("app_id")) == config.app_id or i.get("app_slug") == config.app_slug]
    if wanted is not None:
        ours = [i for i in ours if int(i.get("id", 0)) == wanted]
        if not ours:
            raise forbidden("You do not have access to that GitHub installation.", "installation_not_accessible")

    connected, skipped = [], []
    for inst in ours:
        installation_id = int(inst["id"])
        try:
            db.platform_table().put_item(
                Item={
                    "pk": installation_owner(installation_id),
                    "sk": "OWNER",
                    "account_id": account_id,
                    "installation_id": installation_id,
                    "gsi1pk": INSTALLATIONS_GSI_PK,
                    "gsi1sk": num(installation_id, 20),
                    "claimed_at": now_iso(),
                },
                ConditionExpression="attribute_not_exists(pk) OR account_id = :acct",
                ExpressionAttributeValues={":acct": account_id},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                skipped.append({"installation_id": installation_id, "reason": "connected_to_another_account"})
                continue
            raise
        _save_installation(account_id, inst, actor)
        connected.append(installation_id)
        record_audit(account_id, actor, "github.installation_connected", "github_installation", str(installation_id))
        record_activity(
            account_id,
            type="github.installation.connected",
            title=f"GitHub {((inst.get('account') or {}).get('login')) or installation_id} connected",
            actor=actor,
            severity="success",
            dedupe_key=f"install:{installation_id}:{account_id}",
        )
        with contextlib.suppress(gh.GitHubError):  # the list can be refreshed later from the dashboard
            refresh_available_repositories(account_id, installation_id)
    if wanted is not None and skipped:
        raise conflict("That GitHub installation is already connected to another account.", "installation_claimed")
    return {"connected": connected, "skipped": skipped, "installations": list_installations(account_id)}


def _save_installation(account_id: str, inst: dict[str, Any], actor: str | None) -> None:
    account = inst.get("account") or {}
    item = {
        "account_id": account_id,
        "installation_id": int(inst["id"]),
        "account_login": account.get("login"),
        "account_type": account.get("type"),
        "html_url": inst.get("html_url"),
        "repository_selection": inst.get("repository_selection"),
        "permissions": {k: str(v) for k, v in (inst.get("permissions") or {}).items()},
        "status": "suspended" if inst.get("suspended_at") else "active",
        "updated_at": now_iso(),
        "item_type": "github_installation",
    }
    item = {k: v for k, v in item.items() if v is not None}
    sets = ", ".join(f"#{k} = :{k}" for k in item)
    db.platform_table().update_item(
        Key={"pk": acct(account_id), "sk": f"GHINST#{int(inst['id'])}"},
        UpdateExpression=f"SET {sets}, connected_at = if_not_exists(connected_at, :now), "
        "connected_by = if_not_exists(connected_by, :by)",
        ExpressionAttributeNames={f"#{k}": k for k in item},
        ExpressionAttributeValues={
            **{f":{k}": v for k, v in item.items()},
            ":now": now_iso(),
            ":by": actor or "github",
        },
    )


def disconnect_installation(account_id: str, installation_id: int, actor: str) -> dict[str, Any]:
    _installation_item(account_id, installation_id)
    try:
        db.platform_table().delete_item(
            Key={"pk": installation_owner(installation_id), "sk": "OWNER"},
            ConditionExpression="attribute_not_exists(pk) OR account_id = :acct",
            ExpressionAttributeValues={":acct": account_id},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise not_found("GitHub installation not found.") from exc
        raise
    db.platform_table().update_item(
        Key={"pk": acct(account_id), "sk": f"GHINST#{int(installation_id)}"},
        UpdateExpression="SET #s = :s, updated_at = :now, disconnected_at = :now",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "disconnected", ":now": now_iso()},
    )
    revoked = revoke_installation_repositories(account_id, installation_id, reason="disconnected")
    record_audit(account_id, actor, "github.installation_disconnected", "github_installation", str(installation_id))
    record_activity(
        account_id,
        type="github.installation.disconnected",
        title="GitHub installation disconnected",
        summary=f"{revoked} repositories stopped syncing; synchronized GitHub data is being removed.",
        actor=actor,
        severity="warning",
    )
    return {"installation_id": int(installation_id), "status": "disconnected", "repositories_revoked": revoked}


def revoke_installation_repositories(account_id: str, installation_id: int, reason: str) -> int:
    count = 0
    for repo in _repo_items(account_id):
        if int(repo.get("installation_id", 0)) == int(installation_id) and repo.get("access") != "revoked":
            _revoke_repo(account_id, repo, reason)
            count += 1
    return count


def _revoke_repo(account_id: str, repo: dict[str, Any], reason: str) -> None:
    db.platform_table().update_item(
        Key={"pk": acct(account_id), "sk": f"REPO#{int(repo['repo_id'])}"},
        UpdateExpression="SET access = :revoked, tracked = :f, revoked_at = :now, revoked_reason = :r, "
        "sync_status = :idle",
        ExpressionAttributeValues={
            ":revoked": "revoked",
            ":f": False,
            ":now": now_iso(),
            ":r": reason,
            ":idle": "revoked",
        },
    )
    with contextlib.suppress(ApiError):
        enqueue({"kind": "purge", "account_id": account_id, "repo_id": int(repo["repo_id"])})


# ---------------------------------------------------------------- repositories


def _repo_items(account_id: str) -> list[dict[str, Any]]:
    table = db.platform_table()
    kwargs: dict[str, Any] = {"KeyConditionExpression": Key("pk").eq(acct(account_id)) & Key("sk").begins_with("REPO#")}
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(i for i in resp.get("Items", []) if i.get("account_id") == account_id)
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return items


def public_repo(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "repo_id": str(item["repo_id"]),
        "installation_id": int(item.get("installation_id", 0)),
        "full_name": item.get("full_name"),
        "name": item.get("name"),
        "owner": item.get("owner"),
        "private": bool(item.get("private")),
        "html_url": item.get("html_url"),
        "description": item.get("description"),
        "default_branch": item.get("default_branch"),
        "archived": bool(item.get("archived")),
        "language": item.get("language"),
        "pushed_at": item.get("pushed_at"),
        "tracked": bool(item.get("tracked")),
        "access": item.get("access", "active"),
        "sync_status": item.get("sync_status", "never"),
        "last_synced_at": item.get("last_synced_at"),
        "last_sync_error": item.get("last_sync_error") or None,
        "sync_retry_at": item.get("sync_retry_at"),
        "last_event_at": item.get("last_event_at"),
    }


def get_repository_item(account_id: str, repo_id: Any) -> dict[str, Any]:
    if not str(repo_id).isdigit() or len(str(repo_id)) > 20:
        raise not_found("Repository not found.")
    item = db.platform_table().get_item(Key={"pk": acct(account_id), "sk": f"REPO#{int(repo_id)}"}).get("Item")
    if not item or item.get("account_id") != account_id:
        raise not_found("Repository not found.")
    return item


def refresh_available_repositories(account_id: str, installation_id: int) -> list[dict[str, Any]]:
    inst = _installation_item(account_id, installation_id)
    if inst.get("status") not in ("active", None):
        raise conflict("This GitHub installation is not active.", "installation_inactive")
    client = gh.InstallationClient(installation_id)
    repos = client.list("/installation/repositories", limit=500, key="repositories")
    existing = {int(r["repo_id"]): r for r in _repo_items(account_id)}
    seen = set()
    for repo in repos:
        seen.add(int(repo["id"]))
        extra: dict[str, Any] = {"access": "active"}
        if int(repo["id"]) not in existing:
            extra.update({"tracked": False, "sync_status": "never", "discovered_at": now_iso()})
        store.save_repository(account_id, repo, installation_id, **extra)
    for repo_id, item in existing.items():
        if (
            int(item.get("installation_id", 0)) == int(installation_id)
            and repo_id not in seen
            and item.get("access") != "revoked"
        ):
            _revoke_repo(account_id, item, "access_removed")
    return [public_repo(r) for r in _repo_items(account_id) if int(r.get("installation_id", 0)) == int(installation_id)]


def list_repositories(account_id: str, params: dict[str, str]) -> list[dict[str, Any]]:
    repos = [public_repo(r) for r in _repo_items(account_id)]
    scope = params.get("scope") or "tracked"
    if scope == "tracked":
        repos = [r for r in repos if r["tracked"]]
    elif scope == "available":
        repos = [r for r in repos if not r["tracked"] and r["access"] == "active"]
    elif scope != "all":
        raise bad_request("scope must be tracked, available or all.", "invalid_scope")
    q = (params.get("q") or "").strip().lower()[:200]
    if q:
        repos = [r for r in repos if q in (r["full_name"] or "").lower()]
    repos.sort(key=lambda r: (r["full_name"] or "").lower())
    return repos


def track_repositories(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    if not isinstance(payload, dict) or not isinstance(payload.get("repo_ids"), list) or not payload["repo_ids"]:
        raise validation_error([{"field": "repo_ids", "issue": "required non-empty list of repository ids"}])
    if len(payload["repo_ids"]) > 50:
        raise validation_error([{"field": "repo_ids", "issue": "at most 50 repositories per request"}])
    settings = get_settings()
    all_repos = _repo_items(account_id)
    tracked_count = sum(1 for r in all_repos if r.get("tracked"))
    installations = {i["installation_id"]: i for i in list_installations(account_id)}
    tracked = []
    for raw in payload["repo_ids"]:
        repo = get_repository_item(account_id, raw)
        if repo.get("tracked"):
            continue
        inst = installations.get(int(repo.get("installation_id", 0)))
        if not inst or inst["status"] != "active" or repo.get("access") == "revoked":
            raise conflict(
                f"{repo.get('full_name')} is not accessible through an active installation.", "repository_inaccessible"
            )
        if tracked_count >= settings.max_repositories_per_account:
            raise conflict(f"Repository limit reached ({settings.max_repositories_per_account}).", "repository_limit")
        db.platform_table().update_item(
            Key={"pk": acct(account_id), "sk": f"REPO#{int(repo['repo_id'])}"},
            UpdateExpression="SET tracked = :t, sync_status = :q, tracked_at = :now, sync_requested_at = :now",
            ExpressionAttributeValues={":t": True, ":q": "queued", ":now": now_iso()},
        )
        enqueue({"kind": "sync", "account_id": account_id, "repo_id": int(repo["repo_id"]), "reason": "initial"})
        tracked_count += 1
        tracked.append(str(repo["repo_id"]))
        record_audit(account_id, actor, "github.repository_tracked", "repository", str(repo["repo_id"]))
        record_activity(
            account_id,
            type="github.repository.tracked",
            title=f"Tracking {repo.get('full_name')}",
            repo_id=repo["repo_id"],
            repo_name=repo.get("full_name"),
            actor=actor,
            url=repo.get("html_url"),
        )
    return {"tracked": tracked}


def untrack_repository(account_id: str, repo_id: Any, actor: str) -> dict[str, Any]:
    repo = get_repository_item(account_id, repo_id)
    db.platform_table().update_item(
        Key={"pk": acct(account_id), "sk": f"REPO#{int(repo['repo_id'])}"},
        UpdateExpression="SET tracked = :f, sync_status = :s, untracked_at = :now",
        ExpressionAttributeValues={":f": False, ":s": "never", ":now": now_iso()},
    )
    with contextlib.suppress(ApiError):
        enqueue({"kind": "purge", "account_id": account_id, "repo_id": int(repo["repo_id"])})
    record_audit(account_id, actor, "github.repository_untracked", "repository", str(repo["repo_id"]))
    return public_repo({**repo, "tracked": False, "sync_status": "never"})


def request_sync(account_id: str, repo_id: Any, actor: str) -> dict[str, Any]:
    repo = get_repository_item(account_id, repo_id)
    if not repo.get("tracked") or repo.get("access") == "revoked":
        raise conflict("Only tracked repositories can be refreshed.", "repository_not_tracked")
    requested = repo.get("sync_requested_at")
    if requested:
        try:
            elapsed = (now() - parse_iso(requested)).total_seconds()
        except ValueError:
            elapsed = MANUAL_SYNC_COOLDOWN_SECONDS
        if elapsed < MANUAL_SYNC_COOLDOWN_SECONDS:
            raise too_many(
                "A refresh was requested moments ago. Try again shortly.",
                "sync_cooldown",
                int(MANUAL_SYNC_COOLDOWN_SECONDS - elapsed) + 1,
            )
    db.platform_table().update_item(
        Key={"pk": acct(account_id), "sk": f"REPO#{int(repo['repo_id'])}"},
        UpdateExpression="SET sync_status = :q, sync_requested_at = :now",
        ExpressionAttributeValues={":q": "queued", ":now": now_iso()},
    )
    enqueue({"kind": "sync", "account_id": account_id, "repo_id": int(repo["repo_id"]), "reason": "manual"})
    record_audit(account_id, actor, "github.repository_refresh", "repository", str(repo["repo_id"]))
    return public_repo({**repo, "sync_status": "queued"})


# ---------------------------------------------------------------- read models


def public_pr(account_id: str, repo_id: Any, item: dict[str, Any], enrich: bool) -> dict[str, Any]:
    out = {
        k: item.get(k)
        for k in (
            "number",
            "title",
            "state",
            "draft",
            "merged",
            "merged_at",
            "closed_at",
            "created_at",
            "updated_at",
            "author",
            "head_ref",
            "head_sha",
            "base_ref",
            "html_url",
            "mergeable",
            "mergeable_state",
        )
    }
    out["number"] = int(item["number"])
    out["requested_reviewers"] = list(item.get("requested_reviewers") or [])
    out["labels"] = list(item.get("labels") or [])
    out["merge_state"] = store.merge_state(item)
    if enrich:
        out["checks"] = store.checks_state(account_id, repo_id, item.get("head_sha"))
        out["review"] = store.review_state(account_id, repo_id, item)
    else:
        out["checks"] = None
        out["review"] = None
    return out


_STRIP = {"pk", "sk", "account_id", "synced_at", "version", "expires_at"}


def _plain(item: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in item.items():
        if k in _STRIP:
            continue
        out[k] = int(v) if hasattr(v, "is_integer") and not isinstance(v, bool) and v == int(v) else v
    return out


def repository_summary(account_id: str, repo_id: Any) -> dict[str, Any]:
    repo = get_repository_item(account_id, repo_id)
    rid = int(repo["repo_id"])
    prs = store.query_prefix(account_id, rid, "PR#", cap=1000)
    open_prs = [p for p in prs if p.get("state") == "open"]
    issues = store.query_prefix(account_id, rid, "ISSUE#", cap=1000)
    branches = [b for b in store.query_prefix(account_id, rid, "BRANCH#", newest_first=False) if not b.get("deleted")]
    runs = store.query_prefix(account_id, rid, "RUN#", cap=20)
    latest_run = _plain(runs[0]) if runs else None
    return {
        **public_repo(repo),
        "counts": {
            "branches": len(branches),
            "open_pull_requests": len(open_prs),
            "draft_pull_requests": sum(1 for p in open_prs if p.get("draft")),
            "closed_pull_requests": len(prs) - len(open_prs),
            "open_issues": sum(1 for i in issues if i.get("state") == "open"),
            "closed_issues": sum(1 for i in issues if i.get("state") == "closed"),
        },
        "latest_run": latest_run,
    }


def list_resource(
    account_id: str, repo_id: Any, resource: str, params: dict[str, str], limit: int
) -> tuple[list, dict]:
    if resource not in RESOURCES:
        raise not_found("Unknown repository resource.")
    repo = get_repository_item(account_id, repo_id)
    rid = int(repo["repo_id"])
    state = params.get("state") or ("open" if resource in ("pulls", "issues") else None)
    if state and state not in ("open", "closed", "all"):
        raise bad_request("state must be open, closed or all.", "invalid_state")
    items: list[dict[str, Any]]
    if resource == "branches":
        items = [b for b in store.query_prefix(account_id, rid, "BRANCH#", newest_first=False) if not b.get("deleted")]
        default = repo.get("default_branch")
        items.sort(key=lambda b: (b.get("name") != default, -(_ts(b.get("last_commit_at")))))
    elif resource == "commits":
        items = store.query_prefix(account_id, rid, "COMMIT#", cap=2000)
        if params.get("branch"):
            items = [c for c in items if c.get("branch") == params["branch"]]
        items.sort(key=lambda c: c.get("committed_at") or "", reverse=True)
    elif resource == "pulls":
        items = store.query_prefix(account_id, rid, "PR#")
        if state != "all":
            items = [p for p in items if p.get("state") == state]
        if params.get("draft") in ("true", "false"):
            items = [p for p in items if bool(p.get("draft")) == (params["draft"] == "true")]
    elif resource == "issues":
        items = store.query_prefix(account_id, rid, "ISSUE#")
        if state != "all":
            items = [i for i in items if i.get("state") == state]
    elif resource == "runs":
        items = store.query_prefix(account_id, rid, "RUN#")
        for key in ("status", "conclusion"):
            if params.get(key):
                items = [r for r in items if r.get(key) == params[key]]
        if params.get("branch"):
            items = [r for r in items if r.get("head_branch") == params["branch"]]
    elif resource == "checks":
        sha = (params.get("sha") or "").lower()
        if not sha or not all(c in "0123456789abcdef" for c in sha) or not 7 <= len(sha) <= 40:
            raise bad_request("sha query parameter is required.", "invalid_sha")
        items = store.query_prefix(account_id, rid, f"CHECK#{sha}")
    elif resource == "releases":
        items = store.query_prefix(account_id, rid, "RELEASE#")
    elif resource == "tags":
        items = store.query_prefix(account_id, rid, "TAG#", newest_first=False)
    elif resource == "workflows":
        items = store.query_prefix(account_id, rid, "WORKFLOW#", newest_first=False)
    else:
        items = store.query_prefix(account_id, rid, "CONTRIB#", newest_first=False)
        items.sort(key=lambda c: int(c.get("contributions") or 0), reverse=True)
    total = len(items)
    offset = decode_offset_cursor(params.get("cursor"), 5000)
    page = items[offset : offset + limit]
    if resource == "pulls":
        out = [public_pr(account_id, rid, p, enrich=p.get("state") == "open") for p in page]
    else:
        out = [_plain(i) for i in page]
    nxt = offset + limit
    return out, {"limit": limit, "total": total, "next_cursor": encode_cursor("off", nxt) if nxt < total else None}


def _ts(value: Any) -> float:
    try:
        return parse_iso(value).timestamp() if value else 0.0
    except ValueError:
        return 0.0


def get_pull_request(account_id: str, repo_id: Any, number: Any) -> dict[str, Any]:
    repo = get_repository_item(account_id, repo_id)
    if not str(number).isdigit():
        raise not_found("Pull request not found.")
    item = store.get_entity(account_id, int(repo["repo_id"]), f"PR#{num(int(number))}")
    if not item:
        raise not_found("Pull request not found.")
    return public_pr(account_id, int(repo["repo_id"]), item, enrich=True)


def stale_after(days: int) -> str:
    return (now() - timedelta(days=days)).isoformat()
