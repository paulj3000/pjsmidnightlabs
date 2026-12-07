# GitHub Issues integration

v0.4 connects GitHub issues, pull requests and commits to native tasks **using the existing read-only GitHub App**
from v0.2 ([GitHub App setup](../github/github-app-setup.md)). It needs no new GitHub permission, no new credential and
no GitHub API call: everything reads the issues, pull requests, commits and branches the GitHub Manager already
synchronizes for the project's tracked repositories.

## Permissions

* The GitHub App keeps its v0.2 read-only permissions. v0.4 does **not** request, expand or silently change
  permissions on any installation.
* Midnight Labs never creates, edits, comments on, labels or closes GitHub issues, and never merges pull requests.
* Where writing would be needed (opening an issue for a task or defect), a **copyable issue draft** and a direct
  GitHub link are provided instead; you create the issue yourself on github.com.
* GitHub issue write support, if added in a later version, would be a separate, optional capability requiring the
  minimum additional permission and an explicit owner decision.

## Issues list

**Integrations → GitHub Issues** (`GET /v1/projects/{projectId}/github-issues`) lists the synchronized issues of the
project's tracked repositories:

* repository, number, title, state (open/closed), labels, assignees, link, last update and closed time;
* **link state**: the task the issue is linked to (key and status), if any;
* filters: repository (`repo_id`), state (`open` default, `closed`, `all`), linked (`true`/`false`), search (`q`, title
  or number); paged.

Issue state comes from the last GitHub synchronization (webhooks and scheduled reconciliation of v0.2), so a closed
issue shows as closed in the list and on linked tasks. This is the issue synchronization status.

## Importing issues as tasks

Select issues and choose **Import as tasks** (`POST /v1/projects/{projectId}/tasks/import/github-issues` with
`{repo_id, numbers}`, up to 50 numbers):

| Issue | Task |
| --- | --- |
| Title | Title |
| Number and URL | Description "Imported from GitHub issue owner/repo#n." with the link; `issues` link list; `external_refs` entry |
| Labels | Labels; `bug`, `documentation`/`docs` and `enhancement` also set the task type |
| Repository | `repository` |

The response lists `created`, `existing` (already linked to a task in this project; no duplicate is created) and
`skipped` (`not_found`, or `import_in_progress` while a concurrent import of the same issue runs). Imports are
deduplicated per project with a conditional claim, so retries and parallel requests never create two tasks for one
issue. The import is recorded in the activity timeline with actor type `github`.

## Linking issues, pull requests and commits

* **Link** an existing issue, pull request or commit to a task by editing the task (`issues`, `pull_requests`,
  `commits` lists).
* **Detected** activity: the task's GitHub panel (`GET /v1/projects/{projectId}/tasks/{taskId}/github`) shows pull
  requests (title or head branch), commits (message or branch) and branches of the project's repositories that mention
  the task key (`TASK-12`). Detected items are shown, not linked, until a user links them.
* For each linked item the panel shows its synchronized state: pull requests open/merged/closed with checks,
  issues open/closed. **Merges and issue closures are displayed, never acted on**: a merged pull request or a closed
  issue does not move, verify or complete a task.

## Label and milestone mapping

* GitHub labels are copied to task labels on import, and three common labels map to task types (above).
* GitHub milestones are **not** mapped to Midnight Labs milestones in v0.4; assign the task's milestone in Midnight
  Labs.
* Issue discussions (comments) are not imported in v0.4; open the issue on GitHub from the link.

## Issue draft (fallback for read-only installations)

On any task, **GitHub issue draft** (`GET /v1/projects/{projectId}/tasks/{taskId}/github-issue-draft`) returns:

```json
{ "title": "[TASK-12] Fix login redirect",
  "body": "Midnight Labs task TASK-12\nType: bug\nPriority: high\nStatus: in_development\n\nDescription: …\n\nAcceptance criteria:\n- …",
  "labels": ["bug", "auth"],
  "repository": "owner/repo",
  "new_issue_url": "https://github.com/owner/repo/issues/new?title=…&body=…&labels=…" }
```

Copy the title and body, or open `new_issue_url` to get GitHub's new-issue form pre-filled; then link the new issue
to the task. The repository is the task's repository, or the project's first tracked repository; `new_issue_url` is
`null` when there is none. The labels are the task type plus up to 10 task labels. Secrets detected in the text are redacted.

## Troubleshooting

See [docs/work/troubleshooting.md](../work/troubleshooting.md#github-issues).
