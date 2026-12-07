# ADR-0028: Deterministic rules engine that recommends first

* Status: Accepted (v0.5)

## Context
Owners want automation around the development workflow (notify on failures, suggest status changes when pull requests
open, suggest corrective tasks after failed QA, re-evaluate blocked tasks, flag jobs on offline hosts). Automation must
be predictable, must not loop, must not run user-supplied code, and must not take consequential actions on its own.

## Options considered
1. **A rule language or user scripts.** Flexible, but executable user code in a multi-tenant Lambda and hard to
   reason about.
2. **AI-driven decisions.** Out of scope for v0.5 and not deterministic.
3. **A fixed catalogue of triggers, conditions and actions; recommend by default (chosen).**

## Decision
* A rule = one catalogue trigger + exact-match conditions on a small set of facts + one catalogue action with validated
  parameters, account-wide or per project, at most 50 per account. Unknown keys are 422.
* Mode `recommend` (default) stores a recommendation that a user applies (performed by the owning service with that
  user as actor) or dismisses. Mode `automatic` is allowed only for `notify`, `reevaluate_blocked` and `flag_jobs`.
* No action can approve, dispatch or cancel a job, change execution settings, verify or complete a task, or close a
  defect; `recommend_transition` cannot target `verified` or `completed`.
* Rules are evaluated fail-safe from `record_activity`. Idempotency: conditional `RULEKEY#<sha256(rule_id|event_id)>`.
  Loop prevention: events with `origin: rule`, and anything recorded while a rule runs, never trigger rules.
* Dry run evaluates one rule against a supplied event without writes; every evaluation is recorded in `RULEEXEC#`
  (90 days) and rule changes are audited.

## Consequences
+ Predictable, auditable automation with no user code and no loops.
+ Consequential steps stay with people.
− Fewer possibilities than a general rule language; new triggers/actions need code.
