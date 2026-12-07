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

## v0.2 — project management and GitHub integration

Branch: `feature/v0.2-project-github-management`.

| # | Phase | Status |
| --- | --- | --- |
| 1 | Platform single table, activity and audit log | Done |
| 2 | Enhanced agent manager (heartbeats, context, status vs connectivity, executions) | Done |
| 3 | Project manager (CRUD, archive, links, settings, metadata) | Done |
| 4 | GitHub manager (App auth, connect flow, sync, webhooks, DLQ, reconcile, revocation) | Done |
| 5 | Correlation, warnings, overview | Done |
| 6 | Infrastructure (additive resources, IAM, alarms, retention, settings) + CDK tests | Done |
| 7 | React modules (navigation, projects, GitHub, activity, agent correlation, settings) + Vitest | Done |
| 8 | Local fake GitHub, Playwright end-to-end, SDK `context`/`heartbeat` | Done |
| 9 | Documentation, ADRs, CHANGELOG | Done |
| 10 | **Live AWS deployment check, real GitHub App registration and owner QA** | **Pending (owner)** |

## Deferred / out of scope
Billing, Stripe, Trello, GitHub write actions (autonomous merges/deploys), full QA platform, AI project management, AI features, remote commands, WebSockets, OpenSearch, MFA, SES setup, custom
domains, WAF. See the final report for recommended next steps.
