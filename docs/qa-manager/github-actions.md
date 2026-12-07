# GitHub Actions

Send test results from GitHub Actions to the QA Manager after every push and pull request. Ready-to-copy files live
in `examples/qa/`:

| File | Purpose |
| --- | --- |
| `examples/qa/github-actions-qa.yml` | Workflow: run pytest, then send the JUnit report with the Python SDK (or curl) |
| `examples/qa/send-junit.sh` | curl + jq script: inline for small files, upload flow for large ones, idempotent retries |
| `examples/qa/pytest.ini` | pytest settings that write JUnit XML (`--junitxml=reports/junit.xml`) |
| `examples/qa/vitest.config.ts` | Vitest `junit` reporter to `reports/vitest-junit.xml` |
| `examples/qa/playwright.config.ts` | Playwright `junit` reporter to `reports/playwright-junit.xml` |

## 1. Create a key and store it

1. In Pjs Midnight Labs open **API Keys** and create a key **scoped to the project** the results belong to.
2. In the GitHub repository open **Settings → Secrets and variables → Actions** and add:

| Kind | Name | Value |
| --- | --- | --- |
| Secret | `PML_API_KEY` | The API key (shown once when created) |
| Variable | `PML_QA_API_URL` | `https://<api-id>.execute-api.<region>.amazonaws.com/v1/qa/reports` (shown on QA → Automated) |
| Variable | `PML_PROJECT_ID` | Only for keys that are not scoped to a project |

The key is only read from the secret into an environment variable and sent in the `X-API-Key` header; never echo it.

## 2. Add the workflow

Copy `examples/qa/github-actions-qa.yml` to `.github/workflows/qa.yml`. The important part:

```yaml
- name: Unit tests
  id: tests
  run: python -m pytest -q --junitxml=reports/junit.xml

- name: Send QA report (SDK)
  if: always() && hashFiles('reports/junit.xml') != ''
  env:
    PML_API_KEY: ${{ secrets.PML_API_KEY }}
    PML_QA_API_URL: ${{ vars.PML_QA_API_URL }}
    PML_API_URL: ${{ vars.PML_QA_API_URL }}
    PML_PROJECT_ID: ${{ vars.PML_PROJECT_ID }}
  run: |
    pip install "git+https://github.com/paulj3000/pjsmidnightlabs.git#subdirectory=sdk/python"
    python - <<'PY'
    import os
    from pjsmidnightlabs import Reporter
    result = Reporter(max_retries=5).qa_report_junit(
        "reports/junit.xml",
        suite="unit",
        framework="pytest",
        project_id=os.environ.get("PML_PROJECT_ID") or None,
        workflow={"conclusion": "${{ steps.tests.outcome }}"},
        from_github_env=True,
    )
    print("queued" if result.ok else f"not sent: {result.error}")
    PY
```

* `if: always()` sends the report even when tests fail, which is exactly when you need it.
* `from_github_env=True` adds `commit_sha` (`GITHUB_SHA`), `branch` (`GITHUB_HEAD_REF` or `GITHUB_REF_NAME`),
  `repository`, `build_id` and the run URL as `build_url` and `workflow.run_url`.
* `workflow.conclusion` is the step outcome (`success`/`failure`). It is stored for reference only: the report
  outcome is always computed from the test results ([automated results](automated-results.md#outcome-vs-workflow-conclusion)).
* The SDK never fails the job: a delivery problem is printed and the step succeeds.

### Without Python: curl

Uncomment *Option B* in the example workflow, or call the script directly:

```bash
PML_API_KEY=... PML_QA_API_URL=https://<api>/v1/qa/reports \
  ./examples/qa/send-junit.sh reports/junit.xml unit pytest
```

The script needs `curl` and `jq`. It reads `PML_PROJECT_ID`, `PML_ENVIRONMENT` (`dev`/`staging`/`prod`) and
`WORKFLOW_CONCLUSION` when set, and the GitHub Actions variables for commit, branch, repository and run URL. It sends
the key through a header file rather than the command line, uses `Idempotency-Key: <run id>-<run attempt>-<suite>`,
retries transient failures, and switches to the upload flow for files over 190 KiB.

## Other test runners

| Runner | Produce JUnit XML | Send |
| --- | --- | --- |
| pytest | `pytest --junitxml=reports/junit.xml` (see `examples/qa/pytest.ini`) | `send-junit.sh reports/junit.xml unit pytest` |
| Vitest | `reporters: ['default', 'junit']`, `outputFile: { junit: 'reports/vitest-junit.xml' }` | `send-junit.sh reports/vitest-junit.xml frontend-unit vitest` |
| Playwright | `reporter: [['list'], ['junit', { outputFile: 'reports/playwright-junit.xml' }]]` | `send-junit.sh reports/playwright-junit.xml e2e playwright` |

Send each suite as its own report (different `suite` names) so trends and release gates can tell them apart. Use the
same suite names in the readiness `automated_suites` gate.

## Matrix builds and re-runs

* Use a distinct suite per matrix entry (`unit-py3.12`, `unit-py3.13`) or one report per entry with
  `metadata: {"matrix": "py3.13"}`.
* A re-run of a workflow gets a new `GITHUB_RUN_ATTEMPT`, so its report is a new report for the same commit. Release
  gates use the latest report of each suite on the release commits.

## Troubleshooting

* `401`: the secret is missing or the key was revoked or expired. `403 key_project_mismatch`: the key is scoped to a
  different project than `PML_PROJECT_ID`.
* `404`: the project id is wrong or belongs to another account.
* The report shows `no_tests`: the JUnit file was empty or every test was skipped.
* More in [troubleshooting](troubleshooting.md#automated-reports).
