# Local development

Requirements: Python 3.12+ (Lambda runs 3.13), Node 22, npm 10. No AWS account is needed for local work.

```bash
make install        # pip install -r requirements-dev.txt && npm install
make dev            # local API on 127.0.0.1:8787 + Vite on http://localhost:5173 (mock auth)
```

* `scripts/local_api.py` runs the **real** Lambda handlers (ingestion, processor, dashboard, provisioning) against an
  in-memory DynamoDB/SQS (moto). Reports are processed synchronously after each `POST /v1/report`. It binds to
  127.0.0.1 only and accepts `Authorization: Bearer dev:<sub>:<email>` tokens — never expose it.
* `frontend/.env.mock` sets `VITE_AUTH_MODE=mock`; the mock auth provider (browser localStorage) accepts any password of 12+ characters
  and the confirmation code `123456`. Production builds refuse mock auth.
* Try it: sign up, confirm with `123456`, create an API key, then

```bash
curl -s -X POST http://127.0.0.1:8787/v1/report -H 'Content-Type: application/json' \
  -H "X-API-Key: $PML_API_KEY" -d '{"agent":"Builder Agent","message":"Hello","status":"ok","data":{"key":"value"}}'
```

## v0.2: projects, GitHub and heartbeats locally

`scripts/local_api.py` also runs the GitHub webhook receiver and the GitHub queue processor, and by default installs an
**offline fake GitHub** (`backend/tests/fake_github.py`) in place of github.com/api.github.com. Nothing talks to the
real GitHub.

* The GitHub App is configured from a throwaway RSA key generated at start-up (`GITHUB_APP_CONFIG`; only honoured when
  `PML_ENVIRONMENT` is `local`/`test`, like the `GITHUB_API_URL`/`GITHUB_WEB_URL` overrides).
* *GitHub → Connect GitHub* goes to a fake install page that immediately redirects to `/github/callback` with the
  demo installation **1001** (`demo-org`). Repositories `demo-org/web` and `demo-org/api` come with sample branches,
  pull requests, issues and runs; `demo-org/docs` is empty. Track one and it syncs at once.
* The local API drains both queues synchronously after every report, webhook and non-GET dashboard request, so syncs
  and purges finish before the response. The reconcile schedule does not run locally; use *Refresh*.
* Webhooks: `POST http://127.0.0.1:8787/v1/github/webhook` with `X-GitHub-Event`, `X-GitHub-Delivery` (hex/UUID) and
  `X-Hub-Signature-256` = `sha256=` + HMAC-SHA256 of the raw body, keyed with the development-only constant
  `LOCAL_WEBHOOK_SECRET` in `scripts/local_api.py`.
* `python scripts/local_api.py --no-fake-github` leaves the App unconfigured to see the "GitHub App not configured"
  state. Data is in memory only and is lost when the server stops.

Heartbeat and context example (after creating a project and tracking `demo-org/web`):

```bash
curl -s -X POST http://127.0.0.1:8787/v1/report -H 'Content-Type: application/json' -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Web-Agent-1","message":"Implementing login","status":"working",
       "git":{"repository":"demo-org/web","branch":"feature/login"}}'
curl -s -X POST http://127.0.0.1:8787/v1/report -H 'Content-Type: application/json' -H "X-API-Key: $PML_API_KEY" \
  -d '{"agent":"Web-Agent-1","event":"heartbeat"}'
```

**Vite modes:** `npm run dev:mock --workspace frontend` (`make dev`/`make dev-web`) uses `frontend/.env.mock`;
Playwright starts `npx vite --mode e2e --port 5173 --strictPort` with `frontend/.env.e2e` (currently the same mock-auth
settings against `http://localhost:8787`). `npm run build:e2e --workspace frontend` builds that mode. Production builds
refuse mock auth.

## v0.3: QA Manager locally

`scripts/local_api.py` also runs the QA ingestion handler (`POST /v1/qa/reports` and `POST /v1/qa/reports/uploads`)
and drains the QA queue through the QA processor right after each accepted report, so automated results show up at
once. Pre-signed report-upload URLs are rewritten to a local `/__local_s3/<bucket>` endpoint backed by the in-memory
S3; that endpoint only accepts automated-report upload keys, so evidence file uploads from the dashboard are not
stored locally. There is no WebSocket server locally: without `VITE_REALTIME_URL` the dashboard polls every 60 s.

Sample QA data (three `[Sample]` projects, each with four test cases, a plan, a completed manual run, a defect raised
from the failed execution and one automated report):

```bash
make dev   # or: python scripts/local_api.py
PML_ENVIRONMENT=local python scripts/seed_qa_samples.py --email you@example.com
```

* Use the email you sign in with in the mock-auth dashboard; the script derives the same mock user id
  (`--user` overrides it). `--api` defaults to `http://127.0.0.1:8787`.
* It refuses to run unless `PML_ENVIRONMENT` is `local` or `test` **and** the API host is `localhost`, `127.0.0.1` or
  `::1`. It only uses the Python standard library.
* It is idempotent: projects whose name already exists (archived ones included) are skipped. It creates one
  unscoped API key named `[Sample] QA seed reporter` for the automated reports.
* The local API keeps data in memory, so re-run the script after restarting it.

## v0.5.2: service configuration and the AI API locally

The frontend reads every backend URL through `frontend/src/config/services.ts` (`getServiceConfig()`), with this
precedence per URL: `custom.services.*` in `frontend/amplify_outputs.json` > `custom.pml.*` (older deployments) >
`VITE_*` variables.

| Service | `custom.services` key | Fallback |
| --- | --- | --- |
| Core API | `core_api_url` | `custom.pml.api_url`, `VITE_API_URL` |
| Agent reporting | `reporting_url` | `custom.pml.report_url`, `VITE_REPORT_API_URL`, `<core>/v1/report` |
| GitHub webhook | `integrations_webhook_url` | `<core>/v1/github/webhook` |
| QA report upload | `qa_report_url` | `<core>/v1/qa/reports` |
| Orchestrator host API | `orchestrator_api_url` | the core API |
| Live updates | `realtime_url` | `custom.pml.realtime_url`, `VITE_REALTIME_URL` (empty = polling) |
| AI API (optional) | `ai_api_url` | `VITE_AI_API_URL`; missing = AI shown as "not configured" |

`npm run check-env` (part of `npm run build`) never requires the AI API URL; when one is set it must be `https://`.
All APIs use the same Cognito session token (`services/serviceClients.ts`); no AWS credentials or secrets are ever
configured in the frontend.

`scripts/local_api.py` serves the AI API on the same origin: `GET /v1/ai/health` (public) and `GET /v1/ai/status`
(dev session). `frontend/.env.mock` sets `VITE_AI_API_URL=http://localhost:8787`; the e2e mode leaves it unset, so
the "not configured" path is exercised there. No AI provider is ever called. Start the API with `--operator` to make
dev users members of the `platform-operators` group and see the readiness page's infrastructure section (capacity
reads `backend/readiness/infra_capacity.json`; without that file capacity is shown as unverified).

### Infrastructure capacity and the template diff guard

Both synthesize the real `amplify/backend.ts` (every stack: root, `auth`, `pml`, `ai`) without AWS credentials or AWS
calls, the same way `ampx pipeline-deploy` does.

```bash
npm run infra:capacity                 # gate: fails on an AWS limit breach, growth past a baseline, or stale reports
npm run infra:capacity -- --write      # regenerate infra/capacity/report.{json,md} and backend/readiness/infra_capacity.json
npm run infra:diff -- --base origin/main                                   # create/update/replace-risk/delete per stack
npm run infra:diff -- --base origin/main --out infra/capacity/diff.md      # also write the Markdown report
```

* Regenerate the capacity reports whenever you change anything under `amplify/` (or the Python code bundled into the
  Lambdas) and commit them; the infrastructure tests fail on a stale report. The readiness page's operator section
  reads `backend/readiness/infra_capacity.json`.
* The diff guard checks out the base ref in a temporary `git worktree` and needs the full history (`git fetch` first).
  It fails on the deletion, type change or replacement of a stateful resource; `infra/diff-allowlist.json` stays
  empty unless the owner authorized a specific change ([ADR-0035](../architecture/adr/0035-stateful-resource-protection.md)).
* Limits, thresholds and baseline exceptions are configuration (`infra/capacity/limits.json`, `thresholds.json`,
  `baseline.json`), never edited to make a check pass ([ADR-0034](../architecture/adr/0034-capacity-management.md)).
* A new stack follows `amplify/ai/` (construct, settings, synth tests) and is created in `amplify/backend.ts` with
  `backend.createStack(...)`; never add resources or routes to `amplify/pml/resources.ts`
  ([ADR-0030](../architecture/adr/0030-modular-infrastructure.md)).
* The personal cloud sandbox (`npm run sandbox`) now also deploys the `ai` stack (AI off by default).

### AI worker locally

`scripts/local_api.py` serves only the AI API routes; nothing feeds the AI queue locally. The worker
(`backend/ai_api/worker.py`) is covered by `python3 -m pytest backend/tests/test_ai_api.py` (envelope validation,
refusal records, idempotent redelivery, malformed messages reported as batch item failures so SQS moves them to
the DLQ, all against moto). No test or local mode calls an AI provider.

## Quality gates

| Command | What it runs |
| --- | --- |
| `make lint` | Ruff lint + format check, ESLint (0 warnings), Prettier, `tsc` |
| `make test` | pytest (backend, SDK, migration) + Vitest + infrastructure (CDK synth) tests |
| `make test-backend` | `python3 -m pytest` (moto + fake GitHub; no AWS or GitHub calls) |
| `make test-frontend` | `npm run test --workspace frontend` (Vitest + React Testing Library) |
| `make test-infra` | `npm run test:infra` (`vitest run --root amplify`: `pml`, `ai` and capacity/diff-guard tests, including a synthesis of the whole backend) |
| `npm run infra:capacity` / `npm run infra:diff -- --base <ref>` | Capacity gate and template diff guard (see above); both run in CI's infrastructure job |
| `make test-e2e` | `npm run test:e2e --workspace frontend` — Playwright (desktop + Pixel 7 mobile) against `local_api.py` + Vite in e2e mode; starts both servers itself (reuses running ones outside CI) |
| `make check` | lint + test (incl. CDK synth tests of `amplify/`) + production build with placeholder config |
| `make infra-check` | Typecheck `amplify/` (and `infra/`) and run the CDK synth tests |
| `make sandbox` | Optional personal Amplify cloud sandbox (real AWS, billable) |

CI (`.github/workflows/ci.yml`) runs the same on pushes to `main` and feature branches (see its `on:` block) and on pull requests
(jobs: backend & SDK, infrastructure, frontend, e2e). Playwright uses the preinstalled Chromium; locally run
`npx playwright install chromium` once if needed (or point `PW_CHROMIUM_PATH` at a Chromium binary; `PYTHON` selects
the interpreter for the local API). Single files: `python3 -m pytest backend/tests/test_correlation.py`,
`npx playwright test e2e/v02.spec.ts` (in `frontend/`).

None of these tests touch live AWS or the real GitHub; live verification is a separate manual step
([owner QA checklist](../qa/owner-qa-checklist.md)).

## Repository layout

See [architecture overview](../architecture/overview.md#code-map).
