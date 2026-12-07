"""GitHub webhooks: signature validation, queueing, idempotency, ordering and attribution (mocked GitHub)."""

from __future__ import annotations

import json

import pytest
from test_github import INST, REPO, connect

from backend_helpers import body, dash, drain, process_github, signed_webhook
from github import webhook

SHA = "1" * 40


@pytest.fixture
def tracked(aws, github_app):
    github_app.add_installation(INST, "acme", codes=("code-a",))
    github_app.add_repo(INST, REPO, "acme/web")
    github_app.add_repo(INST, REPO + 1, "acme/api", sample=False)
    assert connect(github_app)[0] == 201
    assert dash("POST /v1/github/repositories", body={"repo_ids": [str(REPO)]})[0] == 202
    process_github(aws)
    return github_app


REPOSITORY = {"id": REPO, "full_name": "acme/web", "html_url": "https://github.com/acme/web", "name": "web"}
_counter = iter(range(10_000, 99_999))


def delivery() -> str:
    return f"00000000-0000-0000-0000-{next(_counter):012d}"


def send(event: str, payload: dict, delivery_id: str | None = None, **kw) -> dict:
    payload = {"installation": {"id": INST}, "repository": REPOSITORY, "sender": {"login": "dev1"}, **payload}
    return webhook.handler(signed_webhook(event, payload, delivery_id or delivery(), **kw), None)


def deliver(aws, event: str, payload: dict, delivery_id: str | None = None) -> dict:
    resp = send(event, payload, delivery_id)
    assert resp["statusCode"] == 202, resp
    process_github(aws)
    return resp


def res(name: str, **query):
    return dash(
        "GET /v1/github/repositories/{repoId}/{resource}",
        path_params={"repoId": str(REPO), "resource": name},
        query=query or None,
    )[1]["data"]["items"]


def activity_types(**query) -> list[str]:
    return [e["type"] for e in dash("GET /v1/activity", query=query or None)[1]["data"]["items"]]


# ---------------------------------------------------------------- endpoint


def test_invalid_signature_is_rejected(tracked, aws):
    resp = send("push", {"ref": "refs/heads/main"}, signature="sha256=" + "0" * 64)
    assert resp["statusCode"] == 401
    assert body(resp)["error"]["code"] == "invalid_signature"
    resp = send("push", {"ref": "refs/heads/main"}, secret="wrong-secret-wrong-secret")
    assert resp["statusCode"] == 401
    assert drain(aws, "github_queue_url") == []


def test_missing_signature_header(tracked, aws):
    event = signed_webhook("push", {"x": 1}, delivery())
    del event["headers"]["x-hub-signature-256"]
    assert webhook.handler(event, None)["statusCode"] == 401


def test_signature_is_over_raw_body(tracked, aws):
    event = signed_webhook("push", {"a": 1}, delivery())
    event["body"] = event["body"].replace('"a": 1', '"a":1')  # same JSON, different bytes
    assert webhook.handler(event, None)["statusCode"] == 401


def test_base64_body_is_supported(tracked, aws):
    import base64

    event = signed_webhook("ping", {"zen": "hi"}, delivery())
    event["body"] = base64.b64encode(event["body"].encode()).decode()
    event["isBase64Encoded"] = True
    assert webhook.handler(event, None)["statusCode"] == 200


def test_ping_and_unsupported_events(tracked, aws):
    assert send("ping", {"zen": "Keep it logically awesome."})["statusCode"] == 200
    resp = send("star", {"action": "created"})
    assert resp["statusCode"] == 202 and body(resp)["status"] == "ignored"
    assert drain(aws, "github_queue_url") == []


def test_invalid_headers(tracked, aws):
    event = signed_webhook("push", {}, "not a delivery id!")
    assert webhook.handler(event, None)["statusCode"] == 400


def test_not_configured_returns_503(aws):
    resp = webhook.handler(signed_webhook("push", {}, delivery()), None)
    assert resp["statusCode"] == 503


def test_payload_too_large(tracked, aws, monkeypatch):
    monkeypatch.setenv("MAX_WEBHOOK_BYTES", "1024")
    resp = send("push", {"ref": "refs/heads/main", "padding": "x" * 5000})
    assert resp["statusCode"] == 413


def test_oversized_after_compaction_becomes_resync(tracked, aws):
    commits = [{"id": f"{i:040x}", "message": "m", "timestamp": "2026-12-01T00:00:00Z"} for i in range(20)]
    # Many distinct large keys survive compaction (strings are capped, so use many fields).
    payload = {"ref": "refs/heads/main", "commits": commits, **{f"k{i}": "y" * 1900 for i in range(200)}}
    resp = send("push", payload)
    assert resp["statusCode"] == 202
    messages = [json.loads(r["body"]) for r in drain(aws, "github_queue_url")]
    assert [m["kind"] for m in messages] == ["resync"]
    assert "payload" not in messages[0]


def test_compact_drops_noise_and_caps_lists():
    payload = {
        "repository": {"id": 1, "html_url": "https://github.com/a/b", "hooks_url": "x", "node_id": "y"},
        "commits": [{"id": i} for i in range(100)],
        "body": "z" * 5000,
    }
    out = webhook.compact(payload)
    assert out["repository"] == {"id": 1, "html_url": "https://github.com/a/b"}
    assert len(out["commits"]) == 20
    assert len(out["body"]) == 2000


# ---------------------------------------------------------------- processing


def test_push_updates_branch_and_commits(tracked, aws):
    deliver(
        aws,
        "push",
        {
            "ref": "refs/heads/feature/new",
            "after": SHA,
            "commits": [
                {
                    "id": SHA,
                    "message": "Add feature\n\nbody",
                    "timestamp": "2026-12-06T10:00:00Z",
                    "author": {"name": "Agent", "username": "agent-bot"},
                }
            ],
            "head_commit": {"id": SHA, "message": "Add feature", "timestamp": "2026-12-06T10:00:00Z"},
            "pusher": {"name": "agent-bot"},
            "compare": "https://github.com/acme/web/compare/a...b",
        },
    )
    branches = {b["name"]: b for b in res("branches")}
    assert branches["feature/new"]["head_sha"] == SHA
    commits = res("commits", branch="feature/new")
    assert commits[0]["sha"] == SHA and commits[0]["message"] == "Add feature"
    events = dash("GET /v1/activity", query={"repo_id": str(REPO)})[1]["data"]["items"]
    push = next(e for e in events if e["type"] == "github.push")
    assert push["title"] == "dev1 pushed 1 commit to feature/new"
    assert push["url"] == "https://github.com/acme/web/compare/a...b"


def test_push_branch_and_tag_deletion(tracked, aws):
    deliver(aws, "push", {"ref": "refs/heads/old/experiment", "deleted": True, "after": "0" * 40})
    assert "old/experiment" not in {b["name"] for b in res("branches")}
    deliver(aws, "push", {"ref": "refs/tags/v2.0.0", "after": SHA})
    assert "v2.0.0" in {t["name"] for t in res("tags")}
    deliver(aws, "push", {"ref": "refs/tags/v2.0.0", "deleted": True})
    assert "v2.0.0" not in {t["name"] for t in res("tags")}


def test_create_and_delete_branch_events(tracked, aws):
    deliver(aws, "create", {"ref": "topic/x", "ref_type": "branch"})
    assert "topic/x" in {b["name"] for b in res("branches")}
    deliver(aws, "delete", {"ref": "topic/x", "ref_type": "branch"})
    assert "topic/x" not in {b["name"] for b in res("branches")}
    types = activity_types(repo_id=str(REPO))
    assert "github.branch.created" in types


def pr_payload(action: str, updated_at: str, **overrides) -> dict:
    pr = {
        "number": 1,
        "title": "Add login",
        "state": "open",
        "draft": False,
        "merged": False,
        "user": {"login": "agent-bot"},
        "head": {"ref": "feature/login", "sha": "b" * 40},
        "base": {"ref": "main"},
        "html_url": "https://github.com/acme/web/pull/1",
        "created_at": "2026-12-01T00:00:00Z",
        "updated_at": updated_at,
        **overrides,
    }
    return {"action": action, "pull_request": pr, "number": 1}


def test_pull_request_lifecycle_and_out_of_order(tracked, aws):
    deliver(aws, "pull_request", pr_payload("edited", "2099-01-01T00:00:00Z", title="Newest title"))
    # An older delivery arriving late does not overwrite newer state.
    deliver(aws, "pull_request", pr_payload("edited", "2098-01-01T00:00:00Z", title="Stale title"))
    pulls = {p["number"]: p for p in res("pulls")}
    assert pulls[1]["title"] == "Newest title"
    deliver(
        aws,
        "pull_request",
        pr_payload("closed", "2099-02-01T00:00:00Z", state="closed", merged=True, closed_at="2099-02-01T00:00:00Z"),
    )
    closed = {p["number"]: p for p in res("pulls", state="closed")}
    assert closed[1]["merged"] is True
    assert "github.pull_request.merged" in activity_types()


def test_pull_request_review(tracked, aws):
    deliver(
        aws,
        "pull_request_review",
        {
            "action": "submitted",
            "review": {
                "id": 77,
                "state": "approved",
                "user": {"login": "reviewer"},
                "submitted_at": "2099-01-01T00:00:00Z",
                "html_url": "https://github.com/acme/web/pull/1#r",
            },
            "pull_request": pr_payload("x", "2099-01-01T00:00:00Z")["pull_request"],
        },
    )
    _status, pr = dash(
        "GET /v1/github/repositories/{repoId}/pulls/{number}", path_params={"repoId": str(REPO), "number": "1"}
    )
    assert pr["data"]["review"]["decision"] == "approved"
    assert "github.pull_request.review" in activity_types()


def test_issues_and_comments(tracked, aws):
    issue = {
        "number": 9,
        "title": "New bug",
        "state": "open",
        "user": {"login": "qa"},
        "labels": [],
        "html_url": "https://github.com/acme/web/issues/9",
        "updated_at": "2099-01-01T00:00:00Z",
        "created_at": "2099-01-01T00:00:00Z",
    }
    deliver(aws, "issues", {"action": "opened", "issue": issue})
    assert 9 in {i["number"] for i in res("issues")}
    deliver(
        aws,
        "issue_comment",
        {
            "action": "created",
            "issue": issue,
            "comment": {
                "body": "<script>alert(1)</script>",
                "user": {"login": "qa"},
                "html_url": "https://github.com/acme/web/issues/9#c",
            },
        },
    )
    events = dash("GET /v1/activity", query={"type": "github.issue_comment"})[1]
    comment = events["data"]["items"][0]
    assert comment["summary"] == "<script>alert(1)</script>"  # stored as inert text, rendered escaped


def test_workflow_run_and_checks(tracked, aws):
    run = {
        "id": 900,
        "name": "CI",
        "workflow_id": 77,
        "run_number": 40,
        "status": "completed",
        "conclusion": "failure",
        "head_branch": "feature/login",
        "head_sha": "b" * 40,
        "html_url": "https://github.com/acme/web/actions/runs/900",
        "created_at": "2099-01-01T00:00:00Z",
        "updated_at": "2099-01-01T00:05:00Z",
        "event": "push",
    }
    deliver(aws, "workflow_run", {"action": "completed", "workflow_run": run})
    assert 900 in {r.get("run_id", r.get("id")) for r in res("runs")}
    events = dash("GET /v1/activity", query={"type": "github.workflow_run"})[1]["data"]["items"]
    assert events[0]["severity"] == "error"
    # A late "in_progress" delivery does not regress the completed run.
    deliver(
        aws,
        "workflow_run",
        {
            "action": "in_progress",
            "workflow_run": {**run, "status": "in_progress", "conclusion": None, "updated_at": "2099-01-01T00:01:00Z"},
        },
    )
    stored = next(r for r in res("runs") if r.get("run_id", r.get("id")) == 900)
    assert stored["status"] == "completed"
    check = {
        "id": 7001,
        "name": "e2e",
        "status": "completed",
        "conclusion": "success",
        "head_sha": "9" * 40,
        "started_at": "2099-01-01T00:00:00Z",
        "completed_at": "2099-01-01T00:02:00Z",
        "html_url": "https://github.com/acme/web/runs/7001",
    }
    deliver(aws, "check_run", {"action": "completed", "check_run": check})
    assert [c["name"] for c in res("checks", sha="9" * 40)] == ["e2e"]
    deliver(
        aws,
        "check_suite",
        {
            "action": "completed",
            "check_suite": {
                "id": 1,
                "head_sha": "9" * 40,
                "status": "completed",
                "conclusion": "success",
                "updated_at": "2099-01-01T00:00:00Z",
            },
        },
    )


def test_release_events(tracked, aws):
    release = {
        "id": 4000,
        "tag_name": "v2.0.0",
        "name": "Two",
        "draft": False,
        "prerelease": False,
        "published_at": "2099-01-01T00:00:00Z",
        "html_url": "https://github.com/acme/web/releases/tag/v2.0.0",
        "author": {"login": "dev1"},
    }
    deliver(aws, "release", {"action": "published", "release": release})
    assert "v2.0.0" in {r["tag_name"] for r in res("releases")}
    deliver(aws, "release", {"action": "deleted", "release": release})
    assert "v2.0.0" not in {r["tag_name"] for r in res("releases")}


def test_repository_renamed(tracked, aws):
    deliver(
        aws,
        "repository",
        {
            "action": "renamed",
            "repository": {**REPOSITORY, "full_name": "acme/website", "name": "website", "owner": {"login": "acme"}},
        },
    )
    _, summary = dash("GET /v1/github/repositories/{repoId}", path_params={"repoId": str(REPO)})
    assert summary["data"]["full_name"] == "acme/website"


def test_duplicate_delivery_is_processed_once(tracked, aws):
    delivery_id = delivery()
    payload = {
        "ref": "refs/heads/main",
        "after": SHA,
        "commits": [{"id": SHA, "message": "x"}],
        "head_commit": {"id": SHA, "message": "x"},
    }
    deliver(aws, "push", payload, delivery_id)
    deliver(aws, "push", payload, delivery_id)
    pushes = [e for e in dash("GET /v1/activity")[1]["data"]["items"] if e["type"] == "github.push"]
    assert len(pushes) == 1


def test_untracked_and_unknown_are_ignored(tracked, aws):
    # A repository that is accessible but not tracked: acknowledged, nothing stored.
    resp = send(
        "push",
        {
            "repository": {"id": REPO + 1, "full_name": "acme/api"},
            "ref": "refs/heads/main",
            "after": SHA,
            "commits": [{"id": SHA, "message": "x"}],
        },
    )
    assert resp["statusCode"] == 202
    process_github(aws)
    # Unknown installation: never creates data in any account.
    resp = send("push", {"installation": {"id": 999999}, "ref": "refs/heads/main", "after": SHA})
    assert resp["statusCode"] == 202
    process_github(aws)
    assert "github.push" not in activity_types()


def test_repository_of_another_installation_is_ignored(tracked, aws):
    # Account B owns installation 2002; a delivery from it naming account A's repository id is dropped.
    tracked.add_installation(2002, "evil", codes=("code-b",))
    dash("GET /v1/github", "user-b")
    assert connect(tracked, "user-b", "code-b", 2002)[0] == 201
    deliver(
        aws,
        "push",
        {
            "installation": {"id": 2002},
            "ref": "refs/heads/main",
            "after": SHA,
            "commits": [{"id": SHA, "message": "injected"}],
        },
    )
    assert "github.push" not in activity_types()
    assert dash("GET /v1/activity", "user-b")[1]["data"]["items"] == [] or "github.push" not in [
        e["type"] for e in dash("GET /v1/activity", "user-b")[1]["data"]["items"]
    ]


def test_installation_repositories_and_uninstall(tracked, aws):
    deliver(
        aws,
        "installation_repositories",
        {
            "action": "added",
            "repositories_added": [{"id": 777, "full_name": "acme/new", "name": "new", "private": True}],
            "repositories_removed": [{"id": REPO, "full_name": "acme/web"}],
            "repository": None,
        },
    )
    _, body_ = dash("GET /v1/github/repositories", query={"scope": "all"})
    access = {r["full_name"]: r["access"] for r in body_["data"]["items"]}
    assert access["acme/new"] == "active" and access["acme/web"] == "revoked"
    deliver(aws, "installation", {"action": "deleted", "repository": None})
    _, status = dash("GET /v1/github")
    assert status["data"]["installations"][0]["status"] == "revoked"
    assert "github.installation.revoked" in activity_types()


def test_installation_suspend(tracked, aws):
    deliver(
        aws,
        "installation",
        {
            "action": "suspend",
            "repository": None,
            "installation": {"id": INST, "account": {"login": "acme"}, "suspended_at": "2099-01-01T00:00:00Z"},
        },
    )
    _, status = dash("GET /v1/github")
    assert status["data"]["installations"][0]["status"] == "suspended"


def test_invalid_queue_message_goes_to_dlq(aws):
    from github import processor

    result = processor.handler(
        {
            "Records": [
                {"messageId": "m1", "body": "not json"},
                {"messageId": "m2", "body": json.dumps({"kind": "bogus", "account_id": "x"})},
            ]
        },
        None,
    )
    assert result == {"batchItemFailures": []}
    dead = drain(aws, "github_dlq_url")
    assert len(dead) == 2
