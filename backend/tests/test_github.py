"""GitHub Manager: connect flow, repository tracking, sync, read models and isolation (mocked GitHub)."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from backend_helpers import dash, drain, process_github
from github import service as github_service

INST = 1001
REPO = 555001


def state_for(sub: str = "user-a") -> str:
    _, body = dash("GET /v1/github", sub)
    url = body["data"]["install_url"]
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]


def connect(fake, sub: str = "user-a", code: str = "code-a", installation_id: int | None = INST):
    payload = {"code": code, "state": state_for(sub)}
    if installation_id is not None:
        payload["installation_id"] = installation_id
    return dash("POST /v1/github/installations", sub, body=payload)


@pytest.fixture
def connected(aws, github_app):
    github_app.add_installation(INST, "acme", codes=("code-a",))
    github_app.add_repo(INST, REPO, "acme/web")
    github_app.add_repo(INST, REPO + 1, "acme/api", sample=False)
    status, body = connect(github_app)
    assert status == 201, body
    return github_app


def track(aws, repo_id: int = REPO, sub: str = "user-a"):
    status, body = dash("POST /v1/github/repositories", sub, body={"repo_ids": [str(repo_id)]})
    assert status == 202, body
    process_github(aws)


def test_status_when_not_configured(aws):
    status, body = dash("GET /v1/github")
    assert status == 200
    assert body["data"]["configured"] is False
    assert body["data"]["install_url"] is None
    assert "setup_hint" in body["data"]
    # Connecting is refused cleanly rather than failing.
    status, body = dash("POST /v1/github/installations", body={"code": "abc", "state": "x.y"})
    assert status in (403, 503)


def test_status_is_configured_and_exposes_no_secrets(aws, github_app):
    status, body = dash("GET /v1/github")
    assert status == 200
    data = body["data"]
    assert data["configured"] is True and data["webhooks_enabled"] is True
    assert data["install_url"].startswith("https://github.test/apps/pml-test-app/installations/new?state=")
    text = json.dumps(body)
    for secret in ("test-client-secret", "PRIVATE KEY", "test-webhook-secret"):
        assert secret not in text


def test_connect_installation_and_list_available(connected, aws):
    status, body = dash("GET /v1/github")
    installs = body["data"]["installations"]
    assert [i["installation_id"] for i in installs] == [INST]
    assert installs[0]["account_login"] == "acme" and installs[0]["status"] == "active"
    status, body = dash("GET /v1/github/repositories", query={"scope": "available"})
    assert status == 200
    assert [r["full_name"] for r in body["data"]["items"]] == ["acme/api", "acme/web"]
    status, body = dash("GET /v1/github/repositories")
    assert body["data"]["items"] == []  # nothing tracked yet
    # Token values never leave the backend.
    assert "ghs_fake" not in json.dumps(body) and "ghu_fake" not in json.dumps(body)
    _, activity = dash("GET /v1/activity")
    assert "github.installation.connected" in [e["type"] for e in activity["data"]["items"]]


def test_connect_rejects_bad_or_foreign_state(aws, github_app):
    github_app.add_installation(INST, "acme", codes=("code-a",))
    # State issued for user-b cannot be used by user-a.
    dash("GET /v1/github", "user-b")
    foreign = state_for("user-b")
    status, body = dash("POST /v1/github/installations", body={"code": "code-a", "state": foreign})
    assert status == 403 and body["error"]["code"] == "invalid_state"
    status, body = dash("POST /v1/github/installations", body={"code": "code-a", "state": "garbage"})
    assert status == 403 and body["error"]["code"] == "invalid_state"


def test_connect_rejects_expired_state(aws, github_app, monkeypatch):
    github_app.add_installation(INST, "acme", codes=("code-a",))
    dash("GET /v1/github")
    from accounts.service import find_account_id_for_user

    account_id = find_account_id_for_user("user-a")
    old = github_service.make_state(account_id, at=1_000_000)
    status, body = dash("POST /v1/github/installations", body={"code": "code-a", "state": old})
    assert status == 403 and body["error"]["code"] == "invalid_state"


def test_connect_rejects_bad_code_and_inaccessible_installation(aws, github_app):
    github_app.add_installation(INST, "acme", codes=("code-a",))
    github_app.add_installation(2002, "other", codes=("code-b",))
    status, body = dash("POST /v1/github/installations", body={"code": "nope", "state": state_for()})
    assert status == 403 and body["error"]["code"] == "github_oauth_failed"
    # code-a cannot see installation 2002: a user cannot claim an installation they cannot access.
    status, body = connect(github_app, code="code-a", installation_id=2002)
    assert status == 403 and body["error"]["code"] == "installation_not_accessible"
    status, body = dash("POST /v1/github/installations", body={"code": "x", "state": state_for(), "token": "t"})
    assert status == 422


def test_installation_cannot_be_claimed_by_two_accounts(connected, aws):
    connected.codes["code-b"] = [INST]
    dash("GET /v1/github", "user-b")
    status, body = connect(connected, "user-b", "code-b")
    assert status == 409 and body["error"]["code"] == "installation_claimed"
    _, body = dash("GET /v1/github", "user-b")
    assert body["data"]["installations"] == []


def test_track_and_initial_sync(connected, aws):
    track(aws)
    status, body = dash("GET /v1/github/repositories")
    repo = body["data"]["items"][0]
    assert repo["full_name"] == "acme/web" and repo["tracked"] is True
    assert repo["sync_status"] == "ok" and repo["last_synced_at"]
    status, summary = dash("GET /v1/github/repositories/{repoId}", path_params={"repoId": str(REPO)})
    assert status == 200
    counts = summary["data"]["counts"]
    assert counts["branches"] == 3
    assert counts["open_pull_requests"] == 2 and counts["draft_pull_requests"] == 1
    assert counts["closed_pull_requests"] == 1
    assert counts["open_issues"] == 1 and counts["closed_issues"] == 1  # PR #1 is not counted as an issue
    assert summary["data"]["latest_run"]["conclusion"] in ("success", "failure")


def resource(name: str, **query):
    return dash(
        "GET /v1/github/repositories/{repoId}/{resource}",
        path_params={"repoId": str(REPO), "resource": name},
        query=query or None,
    )


def test_repository_resources(connected, aws):
    track(aws)
    _, body = resource("branches")
    assert body["data"]["items"][0]["name"] == "main"  # default branch first
    _, body = resource("pulls")
    prs = {p["number"]: p for p in body["data"]["items"]}
    assert set(prs) == {1, 3}
    assert prs[1]["merge_state"] == "conflicts"
    assert prs[1]["checks"]["state"] == "failure"
    assert prs[1]["review"]["decision"] == "review_required"
    assert prs[3]["draft"] is True and prs[3]["merge_state"] == "draft"
    _, body = resource("pulls", state="closed")
    assert [p["number"] for p in body["data"]["items"]] == [2]
    assert body["data"]["items"][0]["merged"] is True
    _, body = resource("issues", state="all")
    assert {i["number"] for i in body["data"]["items"]} == {4, 5}
    _, body = resource("runs")
    assert {r["run_id"] if "run_id" in r else r["id"] for r in body["data"]["items"]} == {501, 502}
    _, body = resource("runs", conclusion="failure")
    assert len(body["data"]["items"]) == 1
    _, body = resource("checks", sha="b" * 40)
    assert {c["name"] for c in body["data"]["items"]} == {"test", "lint"}
    status, body = resource("checks")
    assert status == 400
    _, body = resource("releases")
    assert body["data"]["items"][0]["tag_name"] == "v1.0.0"
    _, body = resource("tags")
    assert body["data"]["items"][0]["name"] == "v1.0.0"
    _, body = resource("contributors")
    assert [c["login"] for c in body["data"]["items"]] == ["dev1", "agent-bot"]
    _, body = resource("workflows")
    assert body["data"]["items"][0]["name"] == "CI"
    _, body = resource("commits")
    assert body["data"]["items"]
    status, _ = resource("secrets")
    assert status == 404
    status, body = dash(
        "GET /v1/github/repositories/{repoId}/pulls/{number}", path_params={"repoId": str(REPO), "number": "1"}
    )
    assert status == 200 and body["data"]["html_url"].startswith("https://github.com/acme/web/pull/1")


def test_resource_pagination(connected, aws):
    track(aws)
    status, body = resource("branches", limit="2")
    assert status == 200 and len(body["data"]["items"]) == 2
    cursor = body["pagination"]["next_cursor"]
    assert cursor
    _, body = resource("branches", limit="2", cursor=cursor)
    assert len(body["data"]["items"]) == 1 and body["pagination"]["next_cursor"] is None


def test_manual_refresh_cooldown(connected, aws):
    track(aws)
    path = {"repoId": str(REPO)}
    status, body = dash("POST /v1/github/repositories/{repoId}/sync", path_params=path)
    assert status == 429 and body["error"]["code"] == "sync_cooldown"
    status, body = dash(
        "POST /v1/github/repositories/{repoId}/sync", path_params={"repoId": str(REPO + 1)}
    )  # untracked
    assert status == 409


def test_rate_limited_sync_is_requeued(connected, aws, monkeypatch):
    requeued = []
    from github import processor

    monkeypatch.setattr(processor, "enqueue", lambda msg, delay_seconds=0: requeued.append((msg, delay_seconds)))
    dash("POST /v1/github/repositories", body={"repo_ids": [str(REPO)]})
    connected.rate_limited = 1
    process_github(aws)
    assert requeued and requeued[0][0]["attempt"] == 1 and 0 < requeued[0][1] <= 900
    _, body = dash("GET /v1/github/repositories/{repoId}", path_params={"repoId": str(REPO)})
    assert body["data"]["sync_status"] == "rate_limited"


def test_rate_limit_attempts_are_bounded(connected, aws):
    from github import processor

    record = {"messageId": "m1", "body": json.dumps({"kind": "sync", "account_id": "x", "repo_id": 1})}
    result = processor.handler({"Records": [record]}, None)
    # Invalid account id -> permanent -> dead-lettered (not retried forever).
    assert result == {"batchItemFailures": []}
    dlq = drain(aws, "github_dlq_url")
    assert len(dlq) == 1


def test_untrack_purges_synced_data(connected, aws):
    track(aws)
    status, body = dash("DELETE /v1/github/repositories/{repoId}", path_params={"repoId": str(REPO)})
    assert status == 200 and body["data"]["tracked"] is False
    process_github(aws)
    from accounts.service import find_account_id_for_user
    from github import store

    account = find_account_id_for_user("user-a")
    assert store.query_prefix(account, REPO, "PR#") == []
    assert store.query_prefix(account, REPO, "BRANCH#") == []


def test_disconnect_revokes_repositories(connected, aws):
    track(aws)
    status, body = dash("DELETE /v1/github/installations/{installationId}", path_params={"installationId": str(INST)})
    assert status == 200 and body["data"]["repositories_revoked"] == 2
    process_github(aws)
    _, body = dash("GET /v1/github/repositories", query={"scope": "all"})
    assert {r["access"] for r in body["data"]["items"]} == {"revoked"}
    _, status_body = dash("GET /v1/github")
    assert status_body["data"]["installations"][0]["status"] == "disconnected"
    # Once released, the installation can be connected by another account.
    connected.codes["code-b"] = [INST]
    dash("GET /v1/github", "user-b")
    status, _ = connect(connected, "user-b", "code-b")
    assert status == 201


def test_refresh_installation_detects_removed_access(connected, aws):
    track(aws)
    del connected.repos[REPO + 1]
    status, body = dash(
        "POST /v1/github/installations/{installationId}/refresh", path_params={"installationId": str(INST)}
    )
    assert status == 200
    access = {r["full_name"]: r["access"] for r in body["data"]["items"]}
    assert access == {"acme/web": "active", "acme/api": "revoked"}


def test_cross_account_isolation(connected, aws):
    track(aws)
    path = {"repoId": str(REPO)}
    assert dash("GET /v1/github/repositories/{repoId}", "user-b", path_params=path)[0] == 404
    assert dash("POST /v1/github/repositories/{repoId}/sync", "user-b", path_params=path)[0] == 404
    assert dash("DELETE /v1/github/repositories/{repoId}", "user-b", path_params=path)[0] == 404
    status, _ = dash("POST /v1/github/repositories", "user-b", body={"repo_ids": [str(REPO)]})
    assert status == 404
    status, _ = dash(
        "DELETE /v1/github/installations/{installationId}", "user-b", path_params={"installationId": str(INST)}
    )
    assert status == 404
    _, body = dash("GET /v1/github/repositories", "user-b", query={"scope": "all"})
    assert body["data"]["items"] == []
    assert dash("GET /v1/github/repositories/{repoId}", path_params={"repoId": "../x"})[0] == 404


def test_repository_limit(connected, aws, monkeypatch):
    monkeypatch.setenv("MAX_REPOSITORIES_PER_ACCOUNT", "1")
    status, body = dash("POST /v1/github/repositories", body={"repo_ids": [str(REPO), str(REPO + 1)]})
    assert status == 409 and body["error"]["code"] == "repository_limit"


def test_github_unavailable_maps_to_502(connected, aws):
    connected.fail_status = 500
    status, body = dash(
        "POST /v1/github/installations/{installationId}/refresh", path_params={"installationId": str(INST)}
    )
    assert status in (502, 503)
    assert "boom" not in json.dumps(body)


def test_link_tracked_repository_to_project(connected, aws):
    track(aws)
    _, project = dash("POST /v1/projects", body={"name": "Web"})
    pid = project["data"]["project_id"]
    status, body = dash(
        "PUT /v1/projects/{projectId}/repositories/{repoId}", path_params={"projectId": pid, "repoId": str(REPO)}
    )
    assert status == 200 and str(REPO) in body["data"]["repository_ids"]
    # Untracked repositories cannot be linked.
    status, body = dash(
        "PUT /v1/projects/{projectId}/repositories/{repoId}", path_params={"projectId": pid, "repoId": str(REPO + 1)}
    )
    assert status == 409


def test_malformed_private_key_means_not_configured():
    import json as _json

    from github.config import _parse

    cfg = _parse(
        _json.dumps(
            {
                "app_id": "1",
                "app_slug": "pml",
                "client_id": "c",
                "client_secret": "s",
                "private_key": "-----BEGIN RSA PRIVATE KEY-----\nnot-a-key\n-----END RSA PRIVATE KEY-----",
                "webhook_secret": "w" * 32,
                "invalid": ["ignored"],
            }
        )
    )
    assert not cfg.configured
    assert cfg.invalid == ("private_key",)
    assert "private_key" in cfg.missing()


def test_state_key_is_derived_not_reused():
    from github.config import GitHubAppConfig

    cfg = GitHubAppConfig(webhook_secret="w" * 32, client_secret="c")
    assert cfg.signing_secret and cfg.signing_secret != cfg.webhook_secret
    assert GitHubAppConfig(webhook_secret="w" * 32, state_secret="s" * 32).signing_secret == "s" * 32
    assert GitHubAppConfig().signing_secret == ""
