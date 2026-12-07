# Pjs Midnight Labs — Agent Monitoring Platform (V2)

A secure, multi-tenant, serverless platform where people create an account, generate an API key, and let any
application, script or AI agent report what it is doing with one HTTP call:

```bash
curl -X POST "$PML_API_URL" -H "Content-Type: application/json" -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Builder Agent","message":"Started PJS-142","data":{"status":"in_progress","project":"PJS"}}'
# → 202 {"success":true,"message_id":"01J...","status":"accepted"}
```

The dashboard (React SPA on Amplify Hosting, Cognito sign-in) shows agents, latest status, message history, filters
and search, and refreshes every 60 seconds. Each account only ever sees its own data.

**Stack:** React 19 · TypeScript · Vite · React Router · Amazon Cognito · API Gateway (HTTP API) · Lambda (Python 3.13,
arm64) · SQS + DLQ · DynamoDB · AWS SAM · CloudWatch · GitHub Actions.

## Quick start (local, no AWS)

```bash
make install
make dev            # http://localhost:5173 — mock sign-in (confirmation code 123456), local API on :8787
make check          # lint, unit tests, template validation, production build
make test-e2e       # Playwright
```

## Documentation

| Topic | Link |
| --- | --- |
| Architecture & ADRs | [docs/architecture/overview.md](docs/architecture/overview.md), [database](docs/architecture/database.md), [ADRs](docs/architecture/adr/) |
| REST API / OpenAPI | [docs/api/rest-api.md](docs/api/rest-api.md), [docs/api/openapi.yaml](docs/api/openapi.yaml) |
| Python SDK | [docs/sdk/python.md](docs/sdk/python.md) |
| Orchestrator integration | [docs/orchestrator/integration-guide.md](docs/orchestrator/integration-guide.md) |
| Local development | [docs/engineering/local-development.md](docs/engineering/local-development.md) |
| Deployment (GitHub Actions, SAM, Amplify, costs) | [docs/deployment/github-actions.md](docs/deployment/github-actions.md), [aws.md](docs/deployment/aws.md), [amplify.md](docs/deployment/amplify.md), [cost-estimate.md](docs/deployment/cost-estimate.md) |
| Security | [docs/security/security.md](docs/security/security.md) |
| Operations | [monitoring](docs/operations/monitoring.md), [troubleshooting](docs/operations/troubleshooting.md) |
| Legacy S3 reports | [docs/migration/legacy-s3.md](docs/migration/legacy-s3.md) |
| Owner QA checklist | [docs/qa/owner-qa-checklist.md](docs/qa/owner-qa-checklist.md) |
| Plan & progress | [docs/engineering/development-plan.md](docs/engineering/development-plan.md) |

## Repository layout

```
backend/      Lambda code (shared, authorizer, ingestion, processor, dashboard, accounts, api_keys) + tests
frontend/     React SPA (src/, e2e/)
sdk/python/   pjsmidnightlabs reporting SDK
scripts/      local_api.py (local dev server), migrate_s3_reports.py
deploy/       Amplify rewrites and security headers
docs/         documentation
legacy/       V1 static site and read-only S3 reports Lambda (reference only, not deployed by V2)
template.yaml AWS SAM template      amplify.yml  Amplify build
```

## Status

Implemented and verified locally (unit, integration-with-moto and browser tests). Pushes to `main` deploy the backend to `us-west-1` automatically once the one-time setup in
[docs/deployment/github-actions.md](docs/deployment/github-actions.md) is done. Existing S3 reports are
preserved and untouched.
