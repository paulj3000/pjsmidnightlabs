# ADR-0010: Amplify Gen 2 deploys the backend (replaces SAM)

* Status: Accepted — supersedes the SAM template and the GitHub Actions deploy workflow

## Context
The website is hosted on Amplify with automatic builds on push. A separate SAM stack meant two deployment systems:
Amplify could not build the site until someone deployed the backend and copied five values into Amplify environment
variables. The owner's other Amplify app (naughtychess) uses Amplify Gen 2, where the build deploys the backend too.

## Decision
* `amplify/` defines the backend with `@aws-amplify/backend`. `amplify.yml`'s backend phase runs
  `ampx pipeline-deploy --outputs-out-dir frontend`, and the frontend reads `frontend/amplify_outputs.json`.
* Cognito is `defineAuth` with the previous hardening applied via CDK escape hatches (12-character password policy,
  SRP + refresh only, token revocation, no user-existence errors, case-insensitive e-mail, deletion protection in prod).
* Everything else is a CDK construct (`amplify/pml/resources.ts`) in a custom stack, ported 1:1 from the SAM template.
  The Python Lambda code in `backend/` is unchanged and packaged with `Code.fromAsset`.
* The production branch (`main`) keeps the resource names from the original specification and enables deletion
  protection, PITR and retention; other branches/sandboxes are disposable and use generated names.
* Only the two API URLs are added to `amplify_outputs.json` (it ships in the public bundle); operator values are
  CloudFormation outputs.
* The Cognito PostConfirmation trigger is dropped: the trigger would need the accounts table (pml stack) while the pml
  stack needs the user pool (auth stack) — a circular dependency. The dashboard API already provisions the account
  idempotently on the user's first authenticated request, so behaviour is unchanged.
* CDK synth tests (`amplify/pml/resources.test.ts`) assert the resources, security settings, routes and table-schema
  parity with `backend/shared/schema.py`.

## Consequences
+ One push deploys backend and frontend together, per branch, with no manual values to copy.
+ Preview branches get isolated backends.
− Requires the Amplify service role to have `AmplifyBackendDeployFullAccess`, and CDK bootstrap in the region.
− Infrastructure is TypeScript (CDK) while Lambda code stays Python.
