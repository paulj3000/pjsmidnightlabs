# Sample payloads (v0.2)

Illustrative examples built from the validation rules and response builders in `backend/`. All names, ids, URLs and
keys are fake (`demo-org/web`, `pml_live_xxxx`, `<signature>`); ids and timestamps are examples, not real values.
Reference: [rest-api.md](rest-api.md), [openapi.yaml](openapi.yaml), [../architecture/entities.md](../architecture/entities.md).

## Agent reports (`POST /v1/report`)

Headers for every report:

```http
POST /v1/report
Content-Type: application/json
X-API-Key: pml_live_xxxx
Idempotency-Key: 6f1c2a52-0d4e-4c1b-9a37-1d2f3e4a5b6c     (optional)
```

### Minimal (valid since v0.1)

```json
{"agent": "Builder Agent", "message": "Started PJS-142"}
```

### With status and data (v0.1 style)

```json
{
  "agent": "Builder Agent",
  "message": "Started PJS-142",
  "status": "in_progress",
  "data": {"project": "PJS", "ticket": "PJS-142"}
}
```

`in_progress` is stored as `latest_status` and normalised to `agent_status: "working"`.

### With project, assignment and git context (v0.2)

```json
{
  "agent": "Builder Agent",
  "message": "Opened PR for the login form",
  "status": "reviewing",
  "project_id": "prj_01jexampleproject000000000",
  "assignment": "Implement login form validation (PJS-142)",
  "session_id": "run-2026-12-07-001",
  "host": {"hostname": "build-runner-01", "os": "Ubuntu 24.04"},
  "ai": {"provider": "example-provider", "model": "example-model"},
  "git": {
    "repository": "demo-org/web",
    "branch": "feature/login-form",
    "commit_sha": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a",
    "pull_request": 42
  },
  "execution": {"started_at": "2026-12-07T09:00:00Z"},
  "metadata": {"ticket": "PJS-142", "attempt": 1, "dry_run": false}
}
```

Accepted forms: `git.repository` may also be `https://github.com/demo-org/web.git`; `git.branch` may be
`refs/heads/feature/login-form`; `git.pull_request` may be `"#42"`.

### Completion

```json
{
  "agent": "Builder Agent",
  "message": "PJS-142 done, PR #42 ready",
  "status": "completed",
  "session_id": "run-2026-12-07-001",
  "git": {"repository": "demo-org/web", "branch": "feature/login-form", "pull_request": 42},
  "execution": {"started_at": "2026-12-07T09:00:00Z", "completed_at": "2026-12-07T09:42:00Z"}
}
```

### Heartbeat

```json
{"agent": "Builder Agent", "event": "heartbeat"}
```

Optional status/context is allowed on a heartbeat (`{"agent": "Builder Agent", "event": "heartbeat", "status":
"working", "session_id": "run-2026-12-07-001"}`). The message defaults to `"Heartbeat"` and is not added to the history.

### Responses

```json
{"success": true, "message_id": "01JEXAMPLE00000000000000AB", "status": "accepted"}
```

```json
{
  "success": false,
  "error": {
    "code": "validation_error",
    "message": "The request failed validation.",
    "details": [
      {"field": "git.commit_sha", "issue": "must be a 7-40 character hexadecimal SHA"},
      {"field": "ai.temperature", "issue": "unknown field; allowed: model, provider"}
    ]
  },
  "request_id": "req-example"
}
```

## Dashboard responses

### Project (`GET /v1/projects/{projectId}`)

```json
{
  "success": true,
  "data": {
    "project_id": "prj_01jexampleproject000000000",
    "account_id": "acct_00000000000000000000000000000000",
    "name": "Demo Web",
    "description": "Customer-facing web app",
    "status": "active_development",
    "owner": "owner@example.com",
    "default_development_branch": "develop",
    "default_production_branch": "main",
    "website_url": "https://www.example.com",
    "development_url": "https://dev.example.com",
    "production_url": "https://www.example.com",
    "metadata": {"team": "web"},
    "settings": {
      "heartbeat_warning_minutes": 5,
      "heartbeat_offline_minutes": 15,
      "branch_inactive_days": 7,
      "review_waiting_hours": 24
    },
    "repository_ids": ["100000001"],
    "agent_ids": ["agt_015520ca8c8bca89311c8062810b8ad9"],
    "created_at": "2026-12-01T10:00:00Z",
    "updated_at": "2026-12-07T09:05:00Z",
    "archived_at": null,
    "created_by": "owner@example.com",
    "version": 3
  }
}
```

### Overview (`GET /v1/overview`, abbreviated)

```json
{
  "success": true,
  "data": {
    "generated_at": "2026-12-07T10:00:00+00:00",
    "filters": {"project_id": null, "repo_id": null, "agent_id": null},
    "totals": {
      "projects": 2, "active_projects": 1, "connected_repositories": 1,
      "agents": 3, "agents_online": 2, "agents_working": 1, "agents_idle": 0, "agents_blocked": 1,
      "agents_offline": 1, "agents_failed": 0,
      "open_pull_requests": 4, "pull_requests_awaiting_review": 2,
      "builds_passing": 3, "builds_failing": 1, "builds_other": 0
    },
    "attention": [
      {
        "code": "pr_checks_failing", "severity": "error",
        "message": "PR demo-org/web#42 has failing checks.",
        "repo_id": "100000001", "pr_number": 42, "url": "https://github.com/demo-org/web/pull/42",
        "agent_id": "agt_015520ca8c8bca89311c8062810b8ad9"
      }
    ],
    "recent_activity": [],
    "builds": [
      {
        "repo_id": "100000001", "repo_name": "demo-org/web", "run_id": 9000001, "name": "CI",
        "conclusion": "failure", "head_branch": "feature/login-form",
        "html_url": "https://github.com/demo-org/web/actions/runs/9000001",
        "updated_at": "2026-12-07T09:40:00Z", "run_number": 118
      }
    ],
    "options": {
      "projects": [{"project_id": "prj_01jexampleproject000000000", "name": "Demo Web", "status": "active_development"}],
      "repositories": [{"repo_id": "100000001", "full_name": "demo-org/web"}],
      "agents": [{"agent_id": "agt_015520ca8c8bca89311c8062810b8ad9", "agent_name": "Builder Agent"}]
    }
  }
}
```

### Agent correlation with warnings (`GET /v1/agents/{agentId}/correlation`, abbreviated)

```json
{
  "success": true,
  "data": {
    "agent": {
      "agent_id": "agt_015520ca8c8bca89311c8062810b8ad9",
      "agent_name": "Builder Agent",
      "latest_status": "done",
      "agent_status": "completed",
      "connectivity": "online",
      "effective_status": "completed",
      "last_heartbeat_at": "2026-12-07T09:58:00Z",
      "last_seen_at": "2026-12-07T09:58:00Z",
      "project_id": "prj_01jexampleproject000000000",
      "assignment": "Implement login form validation (PJS-142)",
      "session_id": "run-2026-12-07-001",
      "git": {"repository": "demo-org/web", "branch": "feature/login-form", "pull_request": 42},
      "execution": {"started_at": "2026-12-07T09:00:00Z", "completed_at": "2026-12-07T09:42:00Z"}
    },
    "correlation": {
      "repository": {"repo_id": "100000001", "full_name": "demo-org/web", "tracked": true, "access": "active"},
      "branch": {"name": "feature/login-form", "head_sha": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a",
                 "last_commit_at": "2026-12-07T09:30:00Z", "last_commit_message": "Validate email field",
                 "protected": false},
      "commit": null,
      "pull_request": {"number": 42, "state": "open", "draft": false, "head_ref": "feature/login-form",
                       "merge_state": "clean",
                       "checks": {"state": "failure", "total": 3, "failed": 1, "pending": 0, "passed": 2},
                       "review": {"decision": "review_required", "approvals": 0, "changes_requested": 0,
                                  "requested": 1, "reviews": 0}},
      "issue": null,
      "workflow_runs": [{"run_id": 9000001, "name": "CI", "status": "completed", "conclusion": "failure",
                         "head_branch": "feature/login-form", "run_number": 118}],
      "match": {"repository": "explicit", "branch": "explicit", "commit": "not_reported",
                "pull_request": "explicit", "issue": "not_reported"},
      "warnings": [
        {"code": "pr_checks_failing", "severity": "error", "message": "PR demo-org/web#42 has failing checks.",
         "repo_id": "100000001", "pr_number": 42, "url": "https://github.com/demo-org/web/pull/42",
         "agent_id": "agt_015520ca8c8bca89311c8062810b8ad9"},
        {"code": "status_inconsistent", "severity": "warning",
         "message": "Builder Agent reports completion, but PR #42 has failing checks.",
         "agent_id": "agt_015520ca8c8bca89311c8062810b8ad9", "repo_id": "100000001", "pr_number": 42},
        {"code": "pr_awaiting_review", "severity": "debug", "message": "PR demo-org/web#42 is awaiting review.",
         "repo_id": "100000001", "pr_number": 42, "url": "https://github.com/demo-org/web/pull/42",
         "agent_id": "agt_015520ca8c8bca89311c8062810b8ad9"}
      ],
      "project_ids": ["prj_01jexampleproject000000000"]
    },
    "related_github_activity": [],
    "projects": [{"project_id": "prj_01jexampleproject000000000", "name": "Demo Web", "status": "active_development"}]
  }
}
```

This endpoint returns warnings unfiltered (including `debug`); `/v1/overview` and the project overview drop `debug`
warnings and de-duplicate them.

### Activity item (`GET /v1/activity`)

```json
{
  "event_id": "01JEXAMPLE00000000000000CD",
  "occurred_at": "2026-12-07T09:40:00Z",
  "type": "github.workflow_run.completed",
  "category": "github",
  "severity": "error",
  "title": "CI #118 failure on feature/login-form",
  "summary": null,
  "project_ids": ["prj_01jexampleproject000000000"],
  "repo_id": "100000001",
  "repo_name": "demo-org/web",
  "agent_id": null,
  "agent_name": null,
  "actor": "demo-dev",
  "url": "https://github.com/demo-org/web/actions/runs/9000001",
  "details": {"schema_version": 1, "conclusion": "failure",
              "head_sha": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a",
              "branch": "feature/login-form", "run_id": 9000001}
}
```

## GitHub webhook deliveries (`POST /v1/github/webhook`)

Headers that matter (GitHub sends more; they are ignored):

```http
POST /v1/github/webhook
Content-Type: application/json
X-GitHub-Event: pull_request
X-GitHub-Delivery: 72d3162e-cc78-11e3-81ab-4c9367dc0958
X-Hub-Signature-256: sha256=<hex HMAC-SHA256 of the raw body with the App webhook secret>
```

Every delivery must carry `installation.id`; repository events also need `repository.id`. Only the fields below are
used; everything else GitHub sends is dropped or truncated before queueing. Responses: `202 {"success": true,
"status": "accepted"}` (or `"ignored"` for unsupported events), `200 {"success": true, "status": "pong"}` for `ping`.

### pull_request

```json
{
  "action": "opened",
  "installation": {"id": 5000001},
  "repository": {"id": 100000001, "full_name": "demo-org/web", "html_url": "https://github.com/demo-org/web"},
  "sender": {"login": "demo-dev"},
  "pull_request": {
    "number": 42,
    "title": "Login form validation",
    "state": "open",
    "draft": false,
    "merged": false,
    "merged_at": null,
    "closed_at": null,
    "created_at": "2026-12-07T09:35:00Z",
    "updated_at": "2026-12-07T09:35:00Z",
    "user": {"login": "demo-dev"},
    "head": {"ref": "feature/login-form", "sha": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a"},
    "base": {"ref": "main"},
    "html_url": "https://github.com/demo-org/web/pull/42",
    "requested_reviewers": [{"login": "demo-reviewer"}],
    "labels": [{"name": "frontend"}]
  }
}
```

Activity for `opened`, `reopened`, `ready_for_review`, `converted_to_draft`, `review_requested` and `closed`
(merged/closed); other actions only update the stored PR.

### push

```json
{
  "ref": "refs/heads/feature/login-form",
  "after": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a",
  "deleted": false,
  "forced": false,
  "compare": "https://github.com/demo-org/web/compare/1a2b3c4d5e6f...3f2a9c1e5b7d",
  "installation": {"id": 5000001},
  "repository": {"id": 100000001, "full_name": "demo-org/web", "html_url": "https://github.com/demo-org/web"},
  "sender": {"login": "demo-dev"},
  "pusher": {"name": "demo-dev"},
  "head_commit": {"id": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a", "message": "Validate email field",
                  "timestamp": "2026-12-07T09:30:00Z"},
  "commits": [
    {"id": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a", "message": "Validate email field",
     "timestamp": "2026-12-07T09:30:00Z", "author": {"name": "Demo Dev", "username": "demo-dev"}}
  ]
}
```

`refs/tags/*` pushes save or delete a tag; `deleted: true` on a branch marks it deleted. At most 20 commits per push
are kept.

### check_run

```json
{
  "action": "completed",
  "installation": {"id": 5000001},
  "repository": {"id": 100000001, "full_name": "demo-org/web", "html_url": "https://github.com/demo-org/web"},
  "sender": {"login": "demo-dev"},
  "check_run": {
    "id": 7000001,
    "name": "e2e",
    "status": "completed",
    "conclusion": "failure",
    "head_sha": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a",
    "started_at": "2026-12-07T09:31:00Z",
    "completed_at": "2026-12-07T09:38:00Z",
    "html_url": "https://github.com/demo-org/web/runs/7000001",
    "app": {"slug": "github-actions"}
  }
}
```

A `github.check_run.failed` activity event is recorded only for completed runs with a failing conclusion.

### workflow_run

```json
{
  "action": "completed",
  "installation": {"id": 5000001},
  "repository": {"id": 100000001, "full_name": "demo-org/web", "html_url": "https://github.com/demo-org/web"},
  "sender": {"login": "demo-dev"},
  "workflow_run": {
    "id": 9000001,
    "name": "CI",
    "display_title": "Validate email field",
    "workflow_id": 8000001,
    "run_number": 118,
    "run_attempt": 1,
    "event": "push",
    "status": "completed",
    "conclusion": "failure",
    "head_branch": "feature/login-form",
    "head_sha": "3f2a9c1e5b7d4a6f8c0e2b4d6f8a0c2e4b6d8f0a",
    "html_url": "https://github.com/demo-org/web/actions/runs/9000001",
    "created_at": "2026-12-07T09:31:00Z",
    "updated_at": "2026-12-07T09:40:00Z",
    "actor": {"login": "demo-dev"}
  }
}
```

### installation

```json
{
  "action": "suspend",
  "installation": {
    "id": 5000001,
    "account": {"login": "demo-org", "type": "Organization"},
    "html_url": "https://github.com/organizations/demo-org/settings/installations/5000001",
    "repository_selection": "selected",
    "permissions": {"contents": "read", "metadata": "read", "pull_requests": "read"},
    "suspended_at": "2026-12-07T11:00:00Z"
  },
  "sender": {"login": "demo-admin"}
}
```

Handled actions: `created`, `suspend`, `unsuspend`, `new_permissions_accepted` (installation record updated) and
`deleted` (installation marked `revoked`, ownership removed, all its repositories revoked and purged). Deliveries for
installations that were never connected through the dashboard are ignored.

### installation_repositories

```json
{
  "action": "added",
  "installation": {"id": 5000001},
  "sender": {"login": "demo-admin"},
  "repository_selection": "selected",
  "repositories_added": [
    {"id": 100000002, "name": "api", "full_name": "demo-org/api", "private": true}
  ],
  "repositories_removed": [
    {"id": 100000003, "name": "legacy", "full_name": "demo-org/legacy", "private": true}
  ]
}
```

Added repositories become *available* (not tracked); removed repositories are revoked, their synchronised data is
purged and a `github.repository.access_revoked` event is recorded.

## Testing deliveries locally

`scripts/local_api.py` runs the handlers against an in-memory AWS emulation and a fake GitHub
(`backend/tests/fake_github.py`); webhooks can be posted to `POST /v1/github/webhook` signed with the local
development secret defined in that script. Compute the signature over the exact bytes you send:

```python
import hashlib, hmac, json

body = json.dumps(payload).encode()
signature = "sha256=" + hmac.new(b"<webhook-secret>", body, hashlib.sha256).hexdigest()
```
