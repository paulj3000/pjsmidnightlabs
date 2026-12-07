# ADR-0033: Deployment strategy — Amplify is the single deployer

* Status: Accepted (v0.5.2)
* Related: [ADR-0010](0010-amplify-gen2-backend.md), [ADR-0030](0030-modular-infrastructure.md),
  [ADR-0035](0035-stateful-resource-protection.md), [deployment guide](../../deployment/amplify.md)

## Context

Amplify Hosting builds every push to a connected branch: the backend phase runs `npx ampx pipeline-deploy` (all
nested stacks of the branch), then the frontend phase builds the website with the generated `amplify_outputs.json`.
`main` is production. GitHub Actions (`.github/workflows/ci.yml`) runs tests, the capacity gate and the template diff
guard; it does not deploy.

With several stacks, one could deploy some stacks from GitHub Actions (CDK) and others from Amplify. Two deployment
systems for the same account and the same resources would race, disagree about state and make rollback ambiguous.

## Decision

* **Amplify owns every stack.** Root, `auth`, `pml`, `ai` and any future domain stack are deployed only by the Amplify
  build of the branch. There is no CDK deploy, `cdk bootstrap`-based pipeline, CloudFormation change-set pipeline or
  manual stack update competing with it. GitHub Actions verifies (tests, synth, capacity, diff guard) and never deploys.
* **Environments.** Each connected branch is an isolated environment with its own stacks (generated names, destroyed
  with the branch); `PML_PRODUCTION_BRANCH` (default `main`) gets fixed names, retention and deletion protection. Local
  development needs no AWS (`make dev`); the optional `ampx sandbox` is a personal copy. Secrets are separated per
  environment by name prefix (`pjsmidnightlabs/<env>/...`).
* **Sequencing.** Within one deployment CloudFormation orders the nested stacks by their references: `auth` → `pml` →
  `ai` → root outputs ([ADR-0032](0032-shared-resources-and-cross-stack-references.md)). The frontend is built only
  after the backend succeeded, so the website never points at an API that does not exist yet.
* **Before merging to `main`.** CI must be green, including the capacity gate and the template diff guard against the
  previous `main`. Any replacement or deletion of a stateful production resource blocks the merge unless the owner
  authorized it separately ([ADR-0035](0035-stateful-resource-protection.md)). Infrastructure changes are tried on a
  non-production branch first when they are not purely additive.
* **Backward compatibility.** `custom.pml.*` outputs keep their names; new values go to `custom.services`. New
  optional services (the AI API) are optional in the frontend, so an old backend with a new frontend, or the
  reverse during a rollback, still builds and runs.
* **Custom domains** (`pjsmidnightlabs.com`, `www`) are attached to the Amplify app, not to a stack, and are not
  affected by stack changes. CORS origins for them are part of the shared settings used by every API.

## Rollback

* **How:** revert the commit(s) on `main` and push. Amplify deploys the previous backend and website. Do not roll
  back by editing stacks in the CloudFormation console; that creates drift Amplify will fight.
* **Failed deployment:** if any nested stack fails to update, CloudFormation rolls back the whole root stack update to
  the last good state, including stacks that had already updated. The website build does not run, so the previous
  site stays live.
* **Reverting v0.5.2 specifically:**
  * `pml`: its Lambda code returns to the previous version and the 5 outputs added for `ai` are removed. No resource is
    created, replaced or deleted.
  * `auth`: the `platform-operators` group is deleted (memberships are lost; nothing else).
  * `ai`: the nested stack is removed from the root template, so CloudFormation **deletes the `ai` stack**. No
    stateful data is lost: AI usage/refusal records live in the shared `pml-platform` table, which is not in the `ai`
    stack; the AI request queue and DLQ hold only transient messages (nothing is produced in v0.5.2). The AI log
    groups are **retained** in production with fixed names (`/aws/lambda/pjsmidnightlabs-prod-ai-api`,
    `/aws/lambda/pjsmidnightlabs-prod-ai-worker`, `/aws/apigateway/pjsmidnightlabs-prod-ai-access`). Before
    re-deploying v0.5.2 after a rollback, delete those three log groups (after exporting them if needed), or the
    re-deployment fails with "already exists".
  * The AI API URL disappears from `custom.services`; the reverted frontend does not use it.
  * The template diff guard reports the deletion of the `ai` nested stack and of the operator group as stateful
    deletions. A rollback commit therefore adds entries for them to `infra/diff-allowlist.json` with the owner's
    authorization as the reason (or the owner accepts that CI fails for that one commit; Amplify deploys regardless).
* **Rollback drill:** performed by the owner on a non-production branch ([QA-V052-08](../../qa/v0.5.2-owner-qa.md)),
  never first on `main`.

## Consequences

* One deployment history per branch (Amplify console + CloudFormation events) explains every change.
* A failure in a new stack blocks the whole branch deployment, including unrelated `pml` code updates. Additive-only
  stacks with synth tests keep this risk low.
* GitHub Actions results do not stop Amplify from deploying a pushed commit. The protection is procedural: merge to
  `main` only after CI is green.
