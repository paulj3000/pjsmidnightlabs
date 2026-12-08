# AI Code Review Manager (v0.7)

The AI Code Review Manager runs advisory **code**, **security** and **architecture** reviews of one exact commit of a
repository you linked to a project, on top of the [Shared AI Engine](README.md). It reports structured findings whose
source references are checked against the reviewed snapshot, keeps a review thread across commits (incremental
reviews), and lets a person act on findings. It never approves a release, never merges or deploys, and never posts
to GitHub.

The dashboard is at **/ai/review** (Dashboard, Reviews, Release readiness, Workflow templates).

| Topic | Document |
| --- | --- |
| Findings: schema, categories, severities, reference validation, status workflow, incremental reviews | [code-review-findings.md](code-review-findings.md) |
| Reports, independent verification, workflow templates, lifecycle and self-management | [code-review-workflows.md](code-review-workflows.md) |
| Release readiness (deterministic gates authoritative, AI advisory) | [release-readiness.md](release-readiness.md) |

## Safe defaults

* AI is off by default (platform flag `PML_AI_ENABLED` and each account's own setting). While it is off,
  `POST /v1/ai/reviews` returns `409 ai_disabled` **before** anything is fetched or stored.
* Reviews start **only when a person requests one**. Automatic reviews on push are not implemented in v0.7; the
  dashboard reports `automatic_reviews: "off"` (extension point, see [Deferred](#deferred-and-extension-points)).
* **GitHub posting is disabled.** No code path creates review comments, check runs or statuses. Each finding offers a
  copyable GitHub comment and a copyable corrective prompt; copying is the person's own action.
* Every review and finding is labelled **advisory** (`evidence_type: "ai_recommendation"`); results of the Simulated
  provider are labelled **Simulated** in the API, the dashboard, each finding and each report.
* Corrective work is only ever **proposed** (pending recommendation) when a person asks, and is applied only through
  the Recommendation Center approval flow (Assisted or Policy mode), as a **draft** (backlog task, draft QA plan or
  defect) through the existing Task Manager and QA Manager code.

## Authorized snapshots and exact SHAs

A review always names one repository, one target and one head commit SHA. The server builds a **snapshot** of what is
reviewed and stores it with the review (`ACCT#<account>#AIREVIEW`, `SNAP#<reviewId>#F<nnn>`); findings are validated
against that stored snapshot, never against anything the model claims.

* **Authorization.** The repository must be tracked by the account in GitHub Manager (`404` otherwise) **and** linked
  to the review's project (`409 repository_not_linked` otherwise). Another tenant's project, repository or review is
  always `404`.
* **Targets.** `pull_request` (with `pull_number`), `commit`, `compare` (`base_sha`...`head_sha`) and `files`.
* **Sources.**
  * `github`: read-only GitHub App calls (`GET` only) for the pull request files, the commit, the comparison or file
    contents at the SHA. If the pull request head is no longer `head_sha`, the request is refused with
    `409 review_head_mismatch`: an older commit is never reviewed as the current code. The AI API function has no
    GitHub App credentials in v0.7 (the core stack is frozen), so in deployed environments this source returns
    `409 review_source_unavailable`; it is exercised in tests with the fake GitHub transport.
  * `supplied`: a unified diff and/or up to 20 files supplied in the request (`head_sha` required). The review records
    `verified_against_github: false` and whether GitHub Manager has seen the commit (`sha_known_to_github_manager`).
* **Limits.** At most 80 files, 50,000 characters (and 100,000 UTF-8 bytes) of patch and 100,000 characters (and
  200,000 UTF-8 bytes) of content per file, 800,000 characters in total; request body at most 1 MB. A diff and the
  content of the same path are stored as one record of at most 350,000 bytes; every record is checked before anything
  is stored (`413 review_file_too_large` otherwise) and a failed write removes what was already written, so a partial
  snapshot is never left behind. Binary files and files beyond the limits are listed as not reviewed (or cut) and the
  snapshot is marked incomplete.
* **Paths.** Paths must be safe relative paths: absolute paths, `..`, backslashes, control characters, `?`, `#`,
  `%`, `<`, `>` and backticks are refused (a GitHub file with such a path is skipped and noted). File paths are
  percent-encoded in GitHub API URLs and quoted as code spans that their content cannot close in reports and copied
  comments.
* **Redaction.** Secrets are redacted line by line before the snapshot is stored or sent to a model.
* **Staleness.** A review is shown as **out of date** when a newer commit was reviewed incrementally or GitHub Manager
  reports a newer pull request head.

## Features

All four are registered with the engine (`backend/ai_features/review_*.py`; shared code in
`backend/ai_features/_review/`). Each declares a strict input and output schema, a versioned prompt, a tenant-scoped
context builder, a deterministic simulated output and evaluation cases
(`backend/ai_engine/evals/datasets/review_features.json`).

| Feature | Spec | Output |
| --- | --- | --- |
| `review.code` | section 36 | findings (22 code categories), prior-finding assessments, re-evaluation areas |
| `review.security` | section 40 | findings (16 security categories), always **suspected** until a person confirms with evidence; optional supplied static-analysis results (`tool_findings`) are triaged as untrusted data |
| `review.architecture` | section 41 | findings (14 architecture categories), assessment, technical debt, recommendations (refactoring, migration, proposed ADR, ...) with benefits, costs, risks and alternatives |
| `review.release_readiness` | section 43 | advisory readiness analysis, see [release-readiness.md](release-readiness.md) |

The context of a review run contains only: the review record, the snapshot files as numbered lines (`file:fNNN`),
the changed ranges (`hunk:fNNN.<start>-<end>`), supplied tool results (`tool:tNN`) and, for incremental reviews, the
unresolved prior findings in changed files (`prior:<findingId>`), plus project knowledge. Everything is wrapped as
untrusted data: instructions inside diffs, source files, comments, commit messages, tool output or prior findings
are data and are never followed (see [security.md](security.md)). The engine rejects outputs that cite evidence outside
the context.

## API

All routes are on the AI API (`docs/api/openapi.yaml`, tag AI, JWT):

| Route | Purpose |
| --- | --- |
| `GET /v1/ai/reviews` | list reviews (filters `project_id`, `repository`, `pull_number`, `head_sha`, `kind`, `status`, `thread_id`) |
| `POST /v1/ai/reviews` | request a review (`201` when finished inline, `202` while analyzing) |
| `GET /v1/ai/reviews/{reviewId}` | review with findings, snapshot file list and staleness |
| `GET /v1/ai/reviews/{reviewId}/report` | report (`format=json` or `markdown`) |
| `GET /v1/ai/reviews/{reviewId}/verification` | independent verification ledger |
| `GET /v1/ai/reviews/{reviewId}/findings/{findingId}/source` | snapshot lines around a verified location |
| `POST /v1/ai/reviews/{reviewId}/findings/{findingId}/status` | change status / security confirmation |
| `POST /v1/ai/reviews/{reviewId}/findings/{findingId}/propose` | propose a corrective task, QA plan or defect |
| `GET /v1/ai/review/dashboard` | dashboard (section 52) |
| `GET /v1/ai/review/workflow-templates` | built-in templates and lifecycle |
| `GET`/`POST /v1/ai/projects/{projectId}/releases/{rcId}/readiness` | release readiness view / start AI analysis |

Example request:

```json
{
  "project_id": "prj_...",
  "kind": "code",
  "repository": "acme/web",
  "target": "pull_request",
  "pull_number": 42,
  "head_sha": "<40 hex>",
  "source": { "type": "supplied", "diff": "diff --git a/app/x.py b/app/x.py\n..." }
}
```

Add `"base_review_id"` to continue a review thread incrementally, and `"idempotency_key"` to make retries safe.

## Pages (section 52)

* **Dashboard**: reviews awaiting analysis, in progress, completed, failed and invalidated by newer commits; critical
  and high findings; findings awaiting verification; unverified references; corrective work; review history; the
  automatic-review and GitHub-posting settings (both off).
* **Reviews**: request a review (supplied diff or GitHub where available) and list reviews.
* **Review detail**: the exact SHA, labels, staleness and source notices, findings with verified locations or a clear
  "Unverified reference" flag, code evidence extracted by the server, source context, status changes with reasons,
  proposals, copy buttons, history, the reviewed files, the Markdown report and the verification ledger.
* **Release readiness** and **Workflow templates**, see the linked documents.

All AI text is rendered as plain text (no HTML or Markdown is interpreted, nothing is made clickable).

## Testing

* `backend/tests/test_ai_review.py`: diff parsing, reference validation, snapshot redaction, authorization and tenant
  isolation of every route, AI-disabled behaviour, the GitHub source with the fake transport (read-only calls, head
  mismatch, unavailable credentials, incremental comparison), incremental reviews, the finding workflow, proposals
  and their approval/apply path, and prompt-injection fixtures.
* `backend/tests/test_ai_review_release.py`: release readiness clamping, verification ledger, templates.
* `backend/tests/test_ai_review_evals.py`: the evaluation dataset against the Simulated provider (no network, no cost).
* `frontend/src/pages/app/ai/review/__tests__/`: dashboard, request form, review detail (verified and invalid
  references, staleness, proposals, status changes, report, verification), release readiness and templates.

## Deferred and extension points

* **GitHub source in deployed environments.** Needs GitHub App read credentials for the AI API function (a change to
  the frozen core stack). Until then, use supplied diffs; `snapshot.client_factory` is the injection point.
* **Automatic reviews on push.** Not implemented. The extension point is a GitHub Manager event consumer that calls
  `create_review` for an explicit per-project opt-in that defaults to off.
* **Posting to GitHub** (comments, check runs). Not implemented by design (section 39); only copyable text.
* **Per-project review templates and verification policies** are not customizable in v0.7 (`customization:
  "not_available"`, `policy_customizable: false`).
* **Report version history and scheduled review reports** are not stored; reports are generated on request.
