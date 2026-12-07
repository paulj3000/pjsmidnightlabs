# Owner QA checklist — v0.3 (QA Manager, notifications, live updates)

Run after the v0.3 deployment, in addition to the v0.1/v0.2 checklist in `docs/qa/owner-qa-checklist.md`. Use a
real account and a second "isolation" account. Tick each item and note the date and environment.

Environment: ________  Date: ________  Site URL: ____________________

## 0. Deployment

- [ ] Amplify build succeeded; the stack outputs include `QaReportUrl`, `QaReportsQueueUrl`,
      `QaReportsDeadLetterQueueUrl`, `QaEvidenceBucketName` and `RealtimeUrl`
- [ ] `amplify_outputs.json` on the site contains `qa_report_url` and `realtime_url` (and no secrets)
- [ ] The three new alarms exist (`qa-dlq-not-empty`, `qa-processor-errors`, `realtime-errors`) and are OK
- [ ] The evidence bucket shows *Block all public access: On* and default encryption enabled
- [ ] Existing agents, messages, projects and GitHub data still show as before (additive upgrade)

## 1. Notifications inbox

- [ ] The dashboard no longer has a *Needs attention* panel; *Recent activity* takes its place
- [ ] The inbox button next to the avatar shows a count when there are warnings (stop an agent's heartbeats for
      15+ minutes to create one)
- [ ] The inbox button opens `/notifications`, which lists the warnings with links to the agent, repository or
      pull request
- [ ] Dismissing a notification removes it and lowers the count; a second open tab updates without reload
- [ ] A dismissed warning stays hidden while the condition persists; a different problem shows up again

## 2. Live updates

- [ ] The refresh bar on the dashboard shows **Live updates**
- [ ] Send an agent report with curl: the dashboard and agent list update within a few seconds without reloading
- [ ] Send a QA report: QA → Automated updates without reloading
- [ ] In the browser developer tools, the WebSocket URL contains `?ticket=…` and no access token (`eyJ…`)
- [ ] Block the WebSocket host (or go offline briefly): the bar falls back to *Auto-refresh every 60s*; data still
      refreshes and the socket reconnects when allowed again

## 3. Documentation

- [ ] `/docs` lists the Quality Assurance guides; every QA page opens (`/docs/qa`, `/docs/qa/plans`, … ,
      `/docs/qa/troubleshooting`)
- [ ] `/docs/github-integration` shows this deployment's Homepage, Callback and Webhook URLs with copy buttons
- [ ] QA → Automated → *Read the automated reporting guide* opens the automated results guide

## 4. Test cases and plans

- [ ] Import `docs/qa-manager/self-test-cases.json` (QA → Test Cases → Import): all cases created, no errors
- [ ] Import the same file again: duplicates are created (rows have no `case_id`) — then archive the duplicates, or
      import an *export* instead, which only updates
- [ ] Export CSV, open it in a spreadsheet: formulas are not evaluated (cells start with an apostrophe)
- [ ] Edit a case's steps: version 2 appears; version 1 is still viewable
- [ ] Create a plan from the imported cases, reorder, pin one case, duplicate, archive the copy

## 5. Manual execution

- [ ] Start a run with environment `staging` and a commit SHA; every case is *not run*
- [ ] Save progress, reload, the step results are still there
- [ ] Finalize one case with a failed step → result *failed*; *Create defect* is offered
- [ ] Trying to finalize as *passed* with a blocked step is refused
- [ ] Correct a finalized result with a reason; the correction shows and is in the audit log
- [ ] Complete the run; counts and pass rate exclude not-run and not-applicable; skipped/blocked never count as passed

## 6. Defects

- [ ] Create a defect from the failed execution: fields are prefilled, key `DEF-1`
- [ ] Move it through assigned → in development → ready for retest; direct close is refused
- [ ] Verified without a retest is refused; record a passing retest from a new run; verify; close
- [ ] Reopen clears the retest
- [ ] Link a tracked repository, pull request and fix commit: the GitHub panel shows them, a merged PR shows the
      "retest may be ready" hint, and the defect status does not change
- [ ] Prepare the issue draft: secrets in the description are `[redacted]`; *Open new issue on GitHub* only pre-fills the title

## 7. Evidence

- [ ] Upload a PNG screenshot to a step and to a defect; both show as available
- [ ] Download opens a file download (not an inline page)
- [ ] An `.svg` or `.html` upload is refused; a text file renamed to `.png` is rejected after upload
- [ ] Delete evidence: it disappears from the defect; the audit log records it
- [ ] In S3, objects are under `acct/<account>/projects/<project>/evidence/` and have no public access

## 8. Automated results

- [ ] Create a project-scoped API key
- [ ] `examples/qa/send-junit.sh` with a small JUnit file → `202`, report visible with suites and results
- [ ] A JUnit file over 200 KiB → upload flow, report visible
- [ ] The same request twice with one `Idempotency-Key` → second answer `duplicate: true`, one report
- [ ] A report with `workflow.conclusion: "success"` and a failed result shows outcome *failed* and the conclusion
      separately
- [ ] JUnit with `<!DOCTYPE` → `422`; wrong project with a scoped key → `403`; another account's project → `404`
- [ ] More than 60 requests in a minute → `429` with `Retry-After`
- [ ] (Optional) The example GitHub Actions workflow sends a report with commit, branch and run link

## 9. Regression and readiness

- [ ] Create a rule (`backend/qa/**`, tag `qa`); request a recommendation for a pull request of a tracked repository;
      reasons are listed; approve → a plan is created
- [ ] A recommendation for an untracked repository shows *coverage incomplete*
- [ ] Create a release candidate with a full commit SHA; assess: gates without evidence are incomplete/unknown
- [ ] Complete a passing run and send a passing automated report on that commit; assess: those gates pass
- [ ] An open critical defect makes the status *blocked*; approval is refused
- [ ] With all required gates passing, approve; then edit the commits: status returns to *not assessed*

## 10. Isolation (second account)

- [ ] Account B sees no QA data, notifications or activity of account A
- [ ] Opening account A's plan, case, run, defect, evidence or report URLs as B shows *not found*
- [ ] B's API key with A's `project_id` → `404`
- [ ] Live update hints for A never reach B's open dashboard

## 11. Operations

- [ ] Send a report whose upload is never completed and one with an invalid uploaded document: the invalid one lands
      in the QA DLQ with a `failure_reason`, and the `qa-dlq-not-empty` alarm e-mail arrives
- [ ] CloudWatch logs of `qa-ingestion`, `qa-processor` and `realtime` contain no API keys (`pml_live_`), tokens
      (`eyJ`) or report contents
- [ ] Purge the DLQ message after checking it
