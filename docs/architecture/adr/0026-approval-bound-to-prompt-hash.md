# ADR-0026: Approval bound to the prompt hash and an execution hash

* Status: Accepted (v0.5)

## Context
The owner approves what an agent will do by reviewing a prompt. If the prompt — or anything else that changes what
would run (repository, branches, profiles, provider, template, parameters, environment allowlist, limits) — changes
after approval, the approval must not silently carry over. The host must also be able to detect a prompt altered in
transit or storage.

## Options considered
1. **Approval as a boolean on the job.** Any later edit would run unapproved content.
2. **Lock the job after approval.** Safe but forces re-creation for every small fix.
3. **Bind the approval to hashes and re-check at claim (chosen).**

## Decision
* `prompt_hash` = SHA-256 of the UTF-8 prompt; it is sent to the host, which recomputes it and refuses a mismatch.
* `execution_hash` = SHA-256 over the prompt and the fields that change what runs (`HASHED_FIELDS` in
  `execution/jobstore.py`).
* `POST /v1/jobs/{jobId}/approve` requires the `prompt_hash` the reviewer saw; a different current hash is
  `409 prompt_changed`. The approval record (`APPROVAL#<job_id>#<ulid>`) stores approver, time and both hashes.
* Editing a hashed field re-hashes the job; an approved job returns to `awaiting_approval` when
  `reapprove_on_prompt_change` is on (default). Dispatch and claim re-check that the stored approval matches both
  current hashes whenever approval is required.
* Approval is required by default (account, project, and agent profiles with `approval_policy: always`).

## Consequences
+ What runs is exactly what a person approved; tampering is detected on the host.
+ Edits remain possible before and after approval, at the cost of re-approval.
− Any change, even cosmetic, needs re-approval.
− The hash covers what the platform sends; content the agent reads at run time (repository files, issues it fetches)
  is not covered — see the [threat model](../../orchestrator/threat-model.md).
