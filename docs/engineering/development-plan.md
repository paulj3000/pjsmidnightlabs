# V2 development plan and progress

Branch: `claude/pml-v2-platform-vhwdic` (mirrored to `feature/pml-v2-platform`). Not merged into `main`.

| # | Phase | Status | Commit |
| --- | --- | --- | --- |
| 0 | Inspect V1 (static site + read-only S3 Lambda); keep it under `legacy/` | Done | 97a7067 |
| 1 | Backend shared library, accounts, API keys, ingestion, processor, dashboard API + pytest (moto) | Done | 97a7067 |
| 2 | SAM template: Cognito, HTTP API, SQS + DLQ, 4 tables, 4 functions, alarms; cfn-lint/sam validate | Done | 8b4d090 |
| 3 | React 19 SPA: auth flows, dashboard, agents, messages, keys, integration, settings, docs; Vitest | Done | a4b2466 |
| 4 | Python SDK (retries, idempotency, background, outbox) | Done | 63126d5 |
| 5 | Legacy S3 migration script (dry-run default) | Done | 0fa18f9 |
| 6 | Playwright E2E (desktop + mobile) on local API | Done | 1b8205c |
| 7 | Amplify config, security headers, Makefile, CI, OpenAPI, docs, ADRs | Done | (this commit) |
| 8 | Region us-west-1, production defaults | Done | 286bd65 |
| 9 | Amplify Gen 2 backend (replaces SAM + GitHub deploy workflow), frontend reads amplify_outputs.json | Done | 16692be |
| 10 | Tailwind CSS v4 styling | Done | (this commit) |
| 11 | **First Amplify build + live verification** | **Pending (owner pushes / checks the build)** | — |

## Deferred / out of scope
Billing, Stripe, Trello/GitHub sync, AI features, remote commands, WebSockets, OpenSearch, MFA, SES setup, custom
domains, WAF. See the final report for recommended next steps.
