# Milestones

Milestones (v0.4) are lightweight release plans: a name, a target date, the requirements and test plans that belong
to it, completion criteria and a progress summary that explains every number it shows.

## Milestone fields

| Field | Notes |
| --- | --- |
| `key` | `MS-<n>` from an atomic per-project counter |
| `name`, `description` | Plain text |
| `target_date` | `YYYY-MM-DD`, optional |
| `status` | planned, active, completed, cancelled (set by a user) |
| `requirement_ids` | Requirements of the same project |
| `test_plan_ids` | QA test plans of the same project (QA progress) |
| `depends_on` | Other milestones of the same project (up to 20); cycles are rejected with `409 dependency_cycle` |
| `completion_criteria` | Up to 50 `{id, text, met}` entries, ticked by a user |
| `release_candidate_id` | Optional QA release candidate (release readiness) |
| `version` | Optimistic concurrency (`expected_version`) |

**Tasks** join a milestone through the task's own `milestone_id`. **Defects** join through the `defect_ids` of the
milestone's tasks.

## Progress

The milestone page (and every list row) shows `MilestoneProgress`:

| Number | How it is computed |
| --- | --- |
| Counts by group | `open` (backlog, planning, ready for development, assigned), `in_development` (in development, code review, integration, QA failed), `blocked`, `ready_for_qa` (ready for QA, QA in progress), `verified`, `completed`, `cancelled`. Archived tasks are excluded |
| `development_percent` | Tasks that reached ready for QA, QA in progress, verified or completed ÷ tasks that are not cancelled |
| `verification_percent` | Tasks verified or completed **by a user** ÷ tasks that are not cancelled |
| `outstanding_defects` | Defects linked to the milestone's tasks that are still open in the QA Manager |
| `qa_progress` | For each linked test plan: passed, failed and not run cases (latest finalized results) and the pass rate |
| `pull_requests` | Pull requests linked to the tasks: merged, open, closed without merge, and not synchronized |
| `readiness` | The latest assessment status of the linked QA release candidate, if any |
| `explanation` | Sentences describing exactly how each number above was computed and what is unknown |

### No misleading numbers

* A percentage is **null** (shown as `—`) when there is nothing to divide by, for example no tasks or only cancelled
  tasks. It is never a fabricated 0 % or 100 %.
* Agent reports, merged pull requests and synchronization never count as verification.
* Missing information is called out in the explanation: a test plan or release candidate that no longer exists, pull
  requests that are not synchronized (state unknown), defects that were deleted, no test plans linked ("QA progress
  is not tracked"), no release candidate ("release readiness is not available").
* Completion criteria are counted ("2 of 3 completion criteria are marked met by a user") but do not change the
  percentages.

## Release readiness

Milestones reuse the v0.3 QA release-readiness subsystem rather than duplicating it: link a QA release candidate
(`release_candidate_id`) and the milestone shows that candidate's latest assessment status (or *never assessed*).
Quality gates, assessments and owner approval stay in **QA → Readiness**; see
[release readiness](../qa-manager/release-readiness.md).

## Milestone page

* Outstanding, completed and blocked tasks of the milestone, with links.
* Outstanding defects, QA progress per test plan, development progress and linked pull requests.
* Release readiness when a release candidate is linked.
* The explanation list.

## API summary

| Method | Path |
| --- | --- |
| GET | `/v1/projects/{projectId}/milestones` (`status` csv, `q`, `limit`, `cursor`; ordered by target date, undated last) |
| POST | `/v1/projects/{projectId}/milestones` (201) |
| GET | `/v1/projects/{projectId}/milestones/{milestoneId}` (milestone, progress, tasks, requirements) |
| PATCH | `/v1/projects/{projectId}/milestones/{milestoneId}` (`expected_version`) |

The task dashboard (`GET /v1/projects/{projectId}/work/overview` and the account-wide `GET /v1/work/overview`) lists
planned and active milestones with their progress.
