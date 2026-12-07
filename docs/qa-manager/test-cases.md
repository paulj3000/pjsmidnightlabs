# Test cases

A test case describes one thing to verify: preconditions, numbered steps with expected results, and an overall
expected result. Cases belong to a project and are reused by any number of plans.

## Fields

| Field | Limits | Versioned |
| --- | --- | --- |
| `title` | Required, up to 200 characters | yes |
| `description`, `preconditions` | Up to 5,000 characters | yes |
| `steps` | Up to 100 steps: `{instruction (required, ≤ 2,000), expected_result (≤ 2,000)}`; numbered by position | yes |
| `expected_result` | Up to 2,000 characters | yes |
| `priority` | `critical`, `high`, `medium` (default), `low` | yes |
| `test_type` | `manual` (default), `unit`, `integration`, `end_to_end`, `functional`, `regression`, `performance`, `security`, `accessibility`, `compatibility`, `smoke`, `user_acceptance` | yes |
| `feature` | Up to 200 characters | yes |
| `tags` | Up to 30 tags: letters, digits and `_ . : / -`, starting with a letter or digit, ≤ 64 characters | yes |
| `estimated_minutes` | 0–10,000 | no |
| `requirements` | Up to 50 references (≤ 200 characters each) | no |
| `github_issues` | Up to 50, `owner/repo#123` or `https://github.com/owner/repo/issues/123` | no |
| `repositories` | Up to 20 `owner/name`; narrows `source_paths` matching to these repositories | no |
| `source_paths` | Up to 50 path patterns (glob syntax of [regression](regression.md)); a changed file matching one recommends the case | no |
| `automated_test_id` | Up to 500 characters; the name of the automated test that covers this case | no |
| `metadata` | Small key/value map | no |

Unknown fields are rejected with `422 validation_error`.

## Versions

* Creating a case writes the case and its **version 1** in one transaction.
* Saving a change to any *versioned* field (see the table) writes a new immutable version and increments
  `current_version`. An optional `change_note` (≤ 500 characters) is stored with the version.
* Changing only unversioned fields (requirements, links, estimates, metadata) does not create a version.
* Every write needs the case's `version` as `expected_version` (`409 version_conflict` otherwise).
* Old versions stay readable (`GET …/cases/{caseId}/versions` and `…/versions/{n}`). Runs record which version they
  executed, so history stays accurate after edits.
* Archiving keeps the case and its history; archived cases are excluded from new runs, plans and exports.

The case page also shows its latest result: the most recent finalized execution with its run, commit and environment.

## Listing

`GET /v1/qa/projects/{projectId}/cases` filters by `q` (text), `test_type`, `priority`, `tag`, `feature` and
`status` (`active` by default, or `archived`), sorts by `updated` (default), `created`, `title` or `priority`, and
pages with `limit` (≤ 200) and `cursor`.

## Import

In the app: **QA → Test Cases → Import**, then choose a `.json` or `.csv` file (≤ 1 MiB) or paste the content, and
press Import. The API call is:

```http
POST /v1/qa/projects/{projectId}/cases/import
Content-Type: application/json

{"format": "json", "content": "<the file contents as a string>"}
```

Rules:

* At most 1,000 rows and a 1 MiB request body.
* A row **without** `case_id` creates a new case. A row **with** `case_id` updates that case of the same project
  (a new version only when versioned content changed; unchanged rows are counted as skipped). `expected_version` in
  rows is ignored.
* Rows are validated one by one. A bad row is skipped and reported with its row number (first issue only, up to 200
  errors); the other rows are still imported.
* The response is `{created, updated, skipped, errors: [{row, field?, issue}], case_ids}` and the import is written
  to the audit log.

Importing an export of the same project again therefore changes nothing.

### JSON format

Either an array of cases or an object `{"cases": [...]}` (the export format). Field names are those of the table
above.

```json
[
  {
    "title": "Sign in with a valid password",
    "feature": "Accounts",
    "priority": "high",
    "test_type": "functional",
    "tags": ["accounts", "smoke"],
    "preconditions": "A confirmed account exists.",
    "steps": [
      {"instruction": "Open /signin", "expected_result": "The sign-in form is shown"},
      {"instruction": "Enter the e-mail and password and submit", "expected_result": "The dashboard opens"}
    ],
    "expected_result": "The user is signed in.",
    "estimated_minutes": 3,
    "source_paths": ["frontend/src/pages/public/SignIn.tsx"]
  }
]
```

### CSV format

The first row is a header; column names are case-insensitive and unknown columns are ignored. A `title` (or
`case_id`) column is required. Supported columns:

`case_id, title, description, feature, preconditions, steps, expected_result, priority, test_type,
estimated_minutes, tags, requirements, github_issues, repositories, source_paths, automated_test_id`

* List columns (`tags`, `requirements`, `github_issues`, `repositories`, `source_paths`) are separated by `;`.
* `steps`: one step per line, with an optional expected result after `=>`
  (`Open /signin => The form is shown`). A cell that starts with `[` is read as a JSON array of steps (objects or
  plain strings); exports use this form when a step contains a line break or `=>`.
* Empty cells are treated as "not given".
* A leading apostrophe before `=`, `+`, `-`, `@`, tab or carriage return is removed on import (see export).

```csv
title,feature,priority,test_type,tags,steps,expected_result
Sign in with a valid password,Accounts,high,functional,accounts;smoke,"Open /signin => The sign-in form is shown
Enter the e-mail and password and submit => The dashboard opens",The user is signed in.
Sign out,Accounts,medium,functional,accounts,Choose Sign out in the user menu => The sign-in page opens,
```

## Export

**QA → Test Cases → Export JSON / Export CSV**, or `GET /v1/qa/projects/{projectId}/cases/export?format=json|csv`.
The response is `{format, filename, content, count}`; the app saves `content` as `test-cases-<project>.json|csv`.

* Only active cases are exported, sorted by title, with their `case_id` so that a re-import updates them.
* JSON exports are `{"cases": [...]}`. Steps are exported without their index.
* CSV cells that start with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with an apostrophe, so
  spreadsheet programs never evaluate them as formulas. Import removes that apostrophe again.

## Example file

`docs/qa-manager/self-test-cases.json` is a complete, importable example (see [self-test plan](self-test-plan.md)).
