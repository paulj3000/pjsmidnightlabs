# Owner QA checklist — v0.4 (Task Management, Requirements and Integrations)

Run after the v0.4 deployment, in addition to the v0.3 checklist in
[docs/qa-manager/owner-qa-checklist.md](../qa-manager/owner-qa-checklist.md). Use a real account and a second
"isolation" account. For a structured run with results recorded in the QA Manager, import the
[owner QA test plans](owner-qa-plans.md) (QA-V04-01 … QA-V04-05). Tick each item and note the date and environment.

Environment: ________  Date: ________  Site URL: ____________________

## 0. Deployment

- [ ] Amplify build succeeded; the stack includes the integration queue and dead-letter queue, the integration
      webhook, processor and reconciler Lambdas, and their alarms
- [ ] Existing projects, agents, GitHub data and QA data still show as before (additive upgrade, no new table)
- [ ] `amplify_outputs.json` contains no secrets
- [ ] The main navigation shows **Requirements**, **Tasks** and **Integrations**

## 1. Tasks

- [ ] Create a task with title, description, two acceptance criteria, type, priority, labels, repository and due
      date; it gets the next `TASK-<n>` key
- [ ] Edit it in two tabs: the second save shows a version conflict and does not overwrite the first
- [ ] Assign a developer and an agent; the agent page lists the task
- [ ] Move it backlog → ready for development → in development → ready for QA; each move appears in history
- [ ] Moving to blocked asks for a reason; leaving blocked clears it
- [ ] Moving to verified without evidence fails with a clear message; after recording evidence for every
      criterion, verified and then completed work
- [ ] Reopen the completed task (completed → in development)
- [ ] Add a comment; duplicate the task (no history or links copied); archive and restore it
- [ ] Bulk: select three tasks, set priority; the result lists each task
- [ ] Filters, sort, search, preset views and a saved view work; the URL can be reloaded

## 2. Board

- [ ] Drag a card to another column; the move is announced
- [ ] With the keyboard only (Tab, the card's **Move to** select), move a card; no mouse needed
- [ ] A refused move (for example to verified without evidence) leaves the card in place with the reason
- [ ] A WIP limit set in Tasks → Settings shows on the column and highlights when exceeded
- [ ] On a phone-sized window the board scrolls horizontally and remains usable

## 3. Dependencies

- [ ] Make task B a prerequisite of task A; A cannot enter in development (`dependencies_incomplete`)
- [ ] Making A a prerequisite of B is refused as a circular dependency, with the cycle shown
- [ ] With **allow dependency override** off there is no override; turn it on, override with a reason, and find
      the override in Settings → Audit
- [ ] A prerequisite in another project of the same account works and is flagged as cross-project
- [ ] Tasks → Dependencies shows the tree and edge list with satisfied states

## 4. Requirements and milestones

- [ ] Create a requirement (`REQ-<n>`), edit its description: version 2 appears, version 1 is unchanged
- [ ] Link a task and a test case; traceability shows the task, its pull requests and test results with an
      explanation
- [ ] Moving the requirement to verified is refused until the task is verified and the test case's latest result
      is passed
- [ ] Create a milestone, assign tasks and a test plan; progress shows development and verification percentages
      with an explanation; a milestone without tasks shows `—`, not 0 %
- [ ] Link a QA release candidate; the milestone shows its readiness status

## 5. Defect-to-task

- [ ] From a failed QA execution create a defect, then **Create corrective task**; the task has the reproduction
      steps, the failed test case and the "retest passes" criterion
- [ ] Clicking again (or from a second tab) returns the same task, never a second one
- [ ] After the task reaches ready for QA with a merged pull request or passing automated results, the retest
      recommendation appears; **Request retest** moves the defect to ready for retest
- [ ] The defect is not closed or verified by any of this

## 6. Trello (requires a real Trello account — not verified by the automated tests)

- [ ] Follow [Trello setup](../integrations/trello.md) with a **read-only** token and an application secret
- [ ] Connect: the connection shows the Trello username and capabilities `read`, `webhooks`; writes are off
- [ ] The API key, token and secret are never shown again (connection page, network responses, CloudWatch logs)
- [ ] Bind a test board to a project, map lists to statuses and labels to priorities/types; the initial import
      creates tasks (archived cards are skipped) with comments
- [ ] Edit a card title in Trello: the task title updates within a minute (webhook) or after **Sync now**
- [ ] Set the description to `shared`, change it in both places, sync: a conflict appears; resolve it each way
- [ ] Try a card action from a task: refused (`external_write_disabled`)
- [ ] With a `read,write` token (rotate credentials), enable writes, grant only `comment`: a comment action works,
      create/move still refused; nothing in Trello is deleted or archived
- [ ] Revoke the token in Trello: the next sync marks the connection revoked and notifies; rotate to recover
- [ ] Disconnect: webhooks removed, writes off, the secret scheduled for deletion, imported tasks kept

## 7. GitHub Issues

- [ ] Integrations → GitHub Issues lists the synchronized issues of the project's repositories with link state
- [ ] Import two issues: two tasks are created; importing again reports them as existing
- [ ] A task's GitHub panel shows linked and detected pull requests/commits (key in branch or title)
- [ ] The issue draft can be copied and the *new issue* link opens GitHub with the title and body filled
- [ ] The GitHub App's permissions on github.com are unchanged (still read-only)

## 8. Isolation and security

- [ ] From the isolation account, task, requirement, milestone, connection, binding and conflict URLs of the first
      account are "not found"
- [ ] A card description containing HTML or `<script>` renders as text
- [ ] A POST to the Trello webhook URL without a valid `X-Trello-Webhook` signature returns 401
- [ ] Settings → Audit lists policy changes, overrides, integration connect/rotate/disconnect, write permission
      changes, external writes and conflict resolutions
