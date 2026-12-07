# Self-test plan

Pjs Midnight Labs can test itself with its own QA Manager. `docs/qa-manager/self-test-cases.json` contains 32
importable manual test cases that cover the whole platform:

| Area | Cases |
| --- | --- |
| Accounts | Registration, e-mail confirmation, sign-in / sign-out / password reset |
| API keys | Create, rotate, revoke; project-scoped keys |
| Reporting | Agent reports, heartbeats and connectivity |
| Projects and GitHub | Projects, GitHub connect, repository sync, signed webhooks |
| Platform | Activity and audit, notifications inbox, live updates, account isolation |
| QA Manager | Plans, case versions, import/export, manual execution, corrections, defects (creation, workflow, GitHub correlation), evidence, automated reports (JSON, JUnit and uploads, SDK and GitHub Actions, rate limit), regression, release readiness, QA overview |

Every case is tagged `self-test` plus an area tag (`accounts`, `api-keys`, `reporting`, `heartbeats`, `projects`,
`github`, `webhooks`, `activity`, `notifications`, `realtime`, `security`, `isolation`, `qa`, `qa-plans`,
`qa-cases`, `qa-runs`, `qa-defects`, `qa-evidence`, `qa-automated`, `qa-regression`, `qa-readiness`, …). Cases list
the repository `source_paths` they exercise, so [regression rules](regression.md) can recommend them when those files
change.

## 1. Import the cases

1. Create (or choose) a project for the platform itself, for example *Pjs Midnight Labs*.
2. Open **QA → Test Cases**, make sure that project is selected, and choose **Import**.
3. Keep the format **JSON**, choose the file `docs/qa-manager/self-test-cases.json` from a checkout of the repository
   (or paste its contents), and press **Import**.
4. The result should read *32 created, 0 updated, 0 skipped* with no errors.

The rows have no `case_id`, so importing the file twice creates the cases twice. To update cases you already
imported, export them (**Export JSON**), edit the export and import that file instead: rows with a `case_id`
update the existing cases.

With the API (signed in; the dashboard sends your access token):

```bash
jq -Rs '{format: "json", content: .}' docs/qa-manager/self-test-cases.json \
  | curl -s -X POST "$PML_API/v1/qa/projects/$PROJECT_ID/cases/import" \
      -H "Authorization: Bearer $ACCESS_TOKEN" -H 'Content-Type: application/json' --data-binary @-
```

## 2. Create the plan

1. Open **QA → Test Plans → New plan**.
2. Name it *v0.3 self-test*, set the target release (`v0.3.0`), the environment (`staging` or `prod`) and yourself as
   tester, and choose **Create plan**.
3. On the plan page, use *Search test cases…* to find and add the cases. The search also matches tags and shows 25
   results at a time, so search by area tag (`accounts`, `github`, `qa-runs`, `qa-defects`, …) until all 32 are in
   the plan. Order them as you want to execute them; the file order (accounts first, readiness last) works well.
4. Save, and set the status to *ready*.

With the API, pass the `case_ids` returned by the import straight to the new plan:

```bash
curl -s -X POST "$PML_API/v1/qa/projects/$PROJECT_ID/plans" \
  -H "Authorization: Bearer $ACCESS_TOKEN" -H 'Content-Type: application/json' \
  -d "$(jq -n --argjson ids "$CASE_IDS" '{name: "v0.3 self-test", target_release: "v0.3.0", case_ids: $ids}')"
```

where `CASE_IDS` is the JSON array `data.case_ids` from the import response.

Smaller plans are easy to cut from the same cases, for example a *smoke* plan from the cases tagged `smoke`, or a
*QA Manager* plan from the cases tagged `qa`.

## 3. Run it

1. Start a run from the plan with the deployed commit SHA and the environment you are testing.
2. Execute each case: record a result per step, attach screenshots where useful, and finalize.
3. Create defects from failed executions.
4. Complete the run. Use the plan in a release candidate's `manual_plans` gate to make it part of
   [release readiness](release-readiness.md).

Some cases need preparation: a second account (isolation), a registered GitHub App (GitHub cases), an API key and a
terminal with `curl`/`jq` (reporting and automated cases), and about 20 minutes of waiting for the heartbeat case.
Each case lists its preconditions and an estimate in minutes.

## Locally

With `make dev` the same file can be imported into a local project. `scripts/seed_qa_samples.py` creates sample
projects with QA data instead (see `docs/engineering/local-development.md`).
