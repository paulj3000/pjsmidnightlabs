# Regression selection

QA → Regression recommends which test cases to run for a change (a pull request, a commit or a list of files). The
recommendation is computed by plain rule and path matching — no guessing — and every recommended case carries the
reasons it was chosen. A person approves (optionally narrowing the cases) and the approval creates a test plan.

## Rules

A project can have up to 200 rules (`POST /v1/qa/projects/{projectId}/regression/rules`):

| Field | Notes |
| --- | --- |
| `name` | Required, ≤ 120 characters |
| `description` | ≤ 2,000 characters |
| `file_patterns` | Required, 1–30 glob patterns (syntax below) |
| `repositories` | Optional `owner/name` list; empty means any repository |
| `case_ids` | Cases recommended explicitly |
| `features` | Active cases whose `feature` is in this list |
| `tags` | Active cases sharing at least one tag |
| `subsystems` | Cases of plans whose `subsystem` is in this list |
| `depends_on_rule_ids` | Rules that are triggered too when this rule matches (up to 5 levels) |
| `enabled` | Disabled rules are ignored |

## How a recommendation is computed

1. **Changed files.** With `repository` and `pull_number` (or `commit_sha`) the changed files are read from GitHub
   through the GitHub App, read-only. You can also send `changed_files` (up to 3,000 paths) yourself; they are used
   when GitHub data is unavailable.
2. **Rules.** A rule matches when any changed file matches one of its `file_patterns` and its `repositories` list is
   empty or contains the repository. A matched rule recommends its explicit cases, cases by feature, by tag and by
   plan subsystem, and triggers the rules it depends on.
3. **Case source paths.** Independently, an active case is recommended when one of its `source_paths` matches a
   changed file. A case's `repositories` only narrow this path match; they never recommend a case on their own.
4. **Explanation.** Each case lists up to 10 reasons (for example `Rule "QA backend" matched backend/qa/plans.py`).
   The recommendation also lists where the files came from, matched rules and unmatched files.

### Coverage

`coverage_complete` is `false` — and the explanation says why — when changed files could not be read from GitHub
(App not configured, repository not tracked, installation inactive, rate limit, network error) or GitHub returned a
partial list (very large pull requests). Treat such recommendations as a starting point, not as complete coverage.
The release readiness `regression` gate requires complete coverage.

## Glob syntax

| Pattern | Meaning |
| --- | --- |
| `**` | Any number of directories (`backend/**/test_*.py`) |
| `*` | Any characters inside one path segment |
| `?` | One character inside a segment |
| `[abc]`, `[!abc]` | A character class / negated class |
| `{a,b}` | Alternatives (`*.{ts,tsx}`) |
| no `/` in the pattern | Matches the file name at any depth (`*.tsx`) |
| leading `/` | Anchored to the repository root (`/README.md`) |
| trailing `/` | Everything below that directory (`frontend/src/`) |
| no wildcard at all | The path itself or anything below it (`backend/qa`) |

Patterns may only use letters, digits and `_ . * ? / @ + - [ ] { } ! ,` (≤ 300 characters).

## Request and decide

```http
POST /v1/qa/projects/{projectId}/regression/recommendations
{"repository": "my-org/web", "pull_number": 42}
```

or `{"repository": "my-org/web", "commit_sha": "3f2a9c1"}` or `{"changed_files": ["backend/qa/runs.py"]}`.
`repository` is required with `pull_number` or `commit_sha`. Each request creates a recommendation with status
`proposed` and records a `qa.regression_recommended` activity event.

**Approve** (`POST …/recommendations/{recId}/decision` with `decision: "approve"`, optional `plan_name`, `case_ids`
subset and `note`) creates a plan with the recommended (or chosen) active cases, named
`Regression: <repo>#<pr>` by default. **Reject** records the decision without a plan. A recommendation can be decided
once (`409 recommendation_decided`).

## Nothing automatic

Recommendations never start runs, never change plans other than the one created on approval, and never write to
GitHub.
