# Pjs Midnight Labs — Agent Monitoring Platform (V2)

A secure, multi-tenant, serverless platform where people create an account, generate an API key, and let any
application, script or AI agent report what it is doing with one HTTP call:

```bash
curl -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","message":"Started PJS-142","status":"in_progress","data":{"project":"PJS"}}'
# → 202 {"success":true,"message_id":"01J...","status":"accepted"}
```

The dashboard (React SPA on Amplify Hosting, Cognito sign-in) shows agents, latest status, message history, filters
and search, and refreshes every 60 seconds. Each account only ever sees its own data.

**v0.2 — project management and GitHub integration** adds:

- **Projects** — create, edit and archive projects with owner-set statuses (never inferred), links, settings and
  metadata; link repositories and agents; per-project tabs for agents, repositories, branches, pull requests,
  issues, builds, activity and settings.
- **GitHub** — a read-only GitHub App (no personal access tokens): connect, choose repositories, sync, signed
  webhooks with idempotent processing, a dead-letter queue, scheduled reconciliation and clean revocation.
  Anything not known from GitHub is shown as unknown.
- **Agents** — optional heartbeats and git/assignment context; an agent's *reported status* is kept separate from
  its *connectivity* (online / delayed / offline / unknown). v0.1 reports keep working unchanged.
- **Correlation** — agent reports are matched to repositories, branches, pull requests and builds, with warnings
  (heartbeat lost, failing checks, merge conflicts, reviews waiting, completed without a push, inactive
  branches, …).
- **Activity** — one timeline for agent, GitHub and project events with filters and pagination (heartbeats do not
  flood it), plus an audit log.

```bash
# v0.2 report with context, and a heartbeat
curl -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","message":"Implementing login","status":"working",
       "assignment":"PJS-142","git":{"repository":"my-org/web","branch":"feature/login","pull_request":12}}'
curl -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","event":"heartbeat"}'
```

**Stack:** React 19 · TypeScript · Vite · React Router · Amazon Cognito · API Gateway (HTTP API) · Lambda (Python 3.13,
arm64) · SQS + DLQ · DynamoDB · AWS Amplify Gen 2 (CDK) · Tailwind CSS · CloudWatch · GitHub Actions CI.

## Quick start (local, no AWS)

```bash
make install
make dev            # http://localhost:5173 — mock sign-in (confirmation code 123456), local API on :8787
                    # includes an offline fake GitHub: "Connect GitHub" installs a demo App with demo-org repos
make check          # lint, unit tests, template validation, production build
make test-e2e       # Playwright
```

## Documentation

| Topic | Link |
| --- | --- |
| Architecture & ADRs | [docs/architecture/overview.md](docs/architecture/overview.md), [database](docs/architecture/database.md), [entities](docs/architecture/entities.md), [designs](docs/architecture/designs.md), [ADRs](docs/architecture/adr/) |
| REST API / OpenAPI | [docs/api/rest-api.md](docs/api/rest-api.md), [docs/api/openapi.yaml](docs/api/openapi.yaml), [sample payloads](docs/api/sample-payloads.md) |
| GitHub App | [setup & permissions](docs/github/github-app-setup.md), [webhooks](docs/github/webhooks.md), [testing with a real App](docs/github/testing-with-a-real-github-app.md) |
| Python SDK | [docs/sdk/python.md](docs/sdk/python.md) |
| Orchestrator integration | [docs/orchestrator/integration-guide.md](docs/orchestrator/integration-guide.md) |
| Local development | [docs/engineering/local-development.md](docs/engineering/local-development.md) |
| Deployment (Amplify Gen 2, costs) | [docs/deployment/amplify.md](docs/deployment/amplify.md), [cost-estimate.md](docs/deployment/cost-estimate.md) |
| Security | [docs/security/security.md](docs/security/security.md) |
| Operations | [monitoring](docs/operations/monitoring.md), [troubleshooting](docs/operations/troubleshooting.md) |
| Legacy S3 reports | [docs/migration/legacy-s3.md](docs/migration/legacy-s3.md) |
| Owner QA checklist, QA integration | [docs/qa/owner-qa-checklist.md](docs/qa/owner-qa-checklist.md), [docs/qa/qa-integration.md](docs/qa/qa-integration.md) |
| Changes | [CHANGELOG.md](CHANGELOG.md) |
| Plan & progress | [docs/engineering/development-plan.md](docs/engineering/development-plan.md) |

## Repository layout

```
backend/      Lambda code (shared, authorizer, ingestion, processor, dashboard, accounts, api_keys, projects, github,
              correlation, activity) + tests (backend/tests/fake_github.py is an offline GitHub for tests/local dev)
frontend/     React SPA (src/, e2e/)
sdk/python/   pjsmidnightlabs reporting SDK
scripts/      local_api.py (local dev server), migrate_s3_reports.py
deploy/       Amplify rewrites and security headers
docs/         documentation
legacy/       V1 static site and read-only S3 reports Lambda (reference only, not deployed by V2)
amplify/      Amplify Gen 2 backend (Cognito + CDK resources)   amplify.yml  Amplify build (backend, then site)
```

## Status

Deployed by AWS Amplify: every push to `main` deploys the backend (`amplify/`) and then the website, the same way as
naughtychess ([docs/deployment/amplify.md](docs/deployment/amplify.md)). Existing S3 reports are preserved and untouched.

v0.2 resources are additive (a new `pml-platform` table, a GitHub queue and DLQ, a Secrets Manager secret, three
GitHub Lambdas, routes and alarms). GitHub features stay inactive until the GitHub App is registered and its
credentials are stored ([docs/github/github-app-setup.md](docs/github/github-app-setup.md)). Live AWS deployment and
a live GitHub App have not been verified by the automated tests; see the owner QA checklist.
