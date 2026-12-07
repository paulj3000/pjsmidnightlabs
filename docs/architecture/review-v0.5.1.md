# Architecture and technical-debt review (v0.5.1)

Scope: the whole implementation at the v0.5.1 integration base (`057589b`, branch
`feature/v0.5.1-production-hardening`), plus the v0.5.1 branches that had not been merged into it at the time of
writing (`feature/v0.5.1-runtime`, `-concurrency`, `-work`, `-ui-live`, read with `git show`). Every number below
comes from the repository and names how it was obtained. Nothing was measured in a live AWS account
([deployment verification](../deployment/verification-v0.5.1.md) explains why).

**Verdict.** The current organisation is maintainable for v0.6, provided two infrastructure limits are addressed
first (D1, D2): the CloudFormation resource count of the backend stack and the HTTP API route count. No critical
architectural problem requires a rewrite. Module boundaries, tenant isolation and the single-table design hold up.
The debt is concentrated in route registration, one large dashboard Lambda with a broad role, shared validation code
in the wrong module, and documentation drift.

## 1. API route inventory

### Method
1. **Backend route tables.** `ROUTES` in `backend/dashboard/handler.py` is the union of the v0.1/v0.2 table in that
   file, `qa.routes.QA_ROUTES`, `work.routes.WORK_ROUTES`, `integrations.routes.INTEGRATION_ROUTES`,
   `execution.routes.V5_ROUTES` and `readiness.service.ROUTES`. It was counted by importing the module
   (`len(ROUTES)`). The Orchestrator API table `orchestrator_api.handler.ROUTES` was counted the same way.
2. **CDK registration.** `amplify/pml/resources.ts` was parsed with the regular expression used by
   `backend/tests/test_qa_routes.py` (`[apigwv2.HttpMethod.X, '/path']` tuples in `DASHBOARD_ROUTES`,
   `DASHBOARD_ROUTES_V3`, `_V4`, `_V5`) plus the literal `ORCHESTRATOR_ROUTES` list and the explicit `addRoutes`
   calls.
3. **Synthesized template.** The stack was synthesized with the same construction as `amplify/pml/resources.test.ts`
   (production settings), and resources were counted by type. The synthesized stack includes the test's Cognito
   pool and client (2 resources) that Amplify deploys in its separate auth stack.
4. **Unmerged branches.** Route strings added by `feature/v0.5.1-work` were read from `backend/work/branches.py` and
   `backend/work/wip.py` on that branch. The runtime, concurrency and ui-live branches add no routes.

### Result

| Group | Source | Routes |
| --- | --- | ---: |
| v0.1/v0.2 dashboard (per-route Lambda permission) | `DASHBOARD_ROUTES` | 38 |
| v0.3 dashboard (QA, notifications, realtime ticket) | `DASHBOARD_ROUTES_V3` | 64 |
| v0.4 dashboard (tasks, requirements, milestones, integrations) | `DASHBOARD_ROUTES_V4` | 61 |
| v0.5 dashboard (execution, hosts, profiles, jobs, rules, notifications v2, command center) | `DASHBOARD_ROUTES_V5` | 64 |
| Public ingestion and webhooks | `/v1/report`, `/v1/github/webhook`, `/v1/qa/reports`, `/v1/qa/reports/uploads`, Trello webhook `HEAD` + `POST` | 6 |
| Orchestrator API (host credential) | `ORCHESTRATOR_ROUTES` | 10 |
| **HTTP API routes registered in CDK** | | **243** |
| WebSocket API (`$connect`, `$disconnect`, `$default`) | realtime | 3 |

This matches the reported 243 HTTP routes for v0.5.

**v0.5.1 routes not yet registered in CDK.** The dashboard handler on the base has **245** routes, and **18** of
them are missing from `resources.ts`. These are budgets (10), email notifications (6), `GET /v1/readiness` and rule
executions (2: list and retry):

```
GET/PUT /v1/budgets/settings, GET /v1/budgets/status, GET /v1/budgets/events,
GET/PUT /v1/projects/{projectId}/budget-policy, GET/PUT /v1/agent-profiles/{agentProfileId}/budget,
GET /v1/jobs/{jobId}/budget, GET /v1/readiness, GET /v1/rules/executions,
POST /v1/rules/{ruleId}/executions/{executionId}/retry, GET/PUT /v1/notifications/email,
PUT/DELETE /v1/notifications/email/projects/{projectId}, GET /v1/notifications/email/deliveries,
POST /v1/notifications/email/test
```

`feature/v0.5.1-work` adds **10** more (task branches ×4, project branches, project WIP status and reconcile,
`GET /v1/wip`, `GET`/`PUT /v1/wip/settings`). After all v0.5.1 branches are merged and registered:

| | Routes |
| --- | ---: |
| Dashboard Lambda | 255 |
| Public + Orchestrator API | 16 |
| **HTTP API total** | **271** |

The OpenAPI document (`docs/api/openapi.yaml`, 261 operations) covers every dashboard route on the base: a set
difference against `ROUTES` is empty.

## 2. Modules

Lines of Python per backend package (non-test, `wc -l`):

| Package | LOC | Responsibility |
| --- | ---: | --- |
| `qa/` | 8,562 | QA Manager: cases, plans, runs, defects, evidence, automated results, regression, release readiness. **Also hosts the shared validation helpers** (`qa/common.py`) |
| `execution/` | 7,434 | Remote execution: settings, profiles, prompts, jobs, claims, dispatch, budgets (1,595), maintenance, redaction, command center |
| `work/` | 5,327 | Tasks, requirements, milestones, dependencies, views, defect-to-task (+ WIP and branches on the work branch) |
| `integrations/` | 4,358 | Universal Integration Engine, Trello adapter, sync, webhooks, credentials |
| `github/` | 2,756 | GitHub App auth, webhook, processor, sync, reconcile |
| `rules/` | 2,231 | Rules engine, durable executions, outbox runner |
| `hosts/` | 2,047 | Host Manager, enrollment, health schedule |
| `notifications/` | 2,008 | Inbox, stored notifications, SES email (api, worker, adapter) |
| `shared/` | 1,616 | Config, responses, logging, schema, keys |
| `processor/`, `dashboard/`, `correlation/`, `projects/`, `context/`, `readiness/`, `activity/`, `orchestrator_api/`, `api_keys/`, `accounts/`, `ingestion/`, `realtime/`, `authorizer/` | 80–937 each | |
| **Total** | **42,676** | |

Cross-package imports (`from <pkg>` lines): `execution` → `qa` 20, `hosts` → `execution` 14 and → `qa` 12,
`work` → `qa` 10, `integrations` → `work` 7 and → `qa` 6, `rules` → `execution` 6. `readiness` and `context` import
lazily or not at all. No cycles that break imports were found, but `qa` has become a de facto shared library (D4).

Frontend (`frontend/src`, 42,912 lines of TypeScript/TSX without tests): a module registry
(`src/modules/registry.tsx`) defines navigation and routes. API clients are split per domain (`services/api.ts`,
`qaApi.ts`, `workApi.ts`, `integrationsApi.ts`, `orchestratorApi.ts`, `budgetsApi.ts`, `readinessApi.ts`), with
types per domain under `src/types/`. There are 86 page components, lazy-loaded per route. Live updates use WebSocket
hints with 60-second polling as the fallback (v0.5.1 removes the manual *Refresh now* button and the *Updated* label).
Runtime dependencies are only `aws-amplify`, `react`, `react-dom` and `react-router`.

The Orchestrator (`orchestrator/`) and the SDK (`sdk/python/`) are dependency-free standard-library packages. The
backend has no runtime dependencies beyond the boto3 provided by the Lambda runtime (`backend/requirements.txt`).

## 3. Cross-cutting concerns

| Concern | Current state (evidence) | Assessment |
| --- | --- | --- |
| **Lambda responsibilities** | 15 functions in `resources.ts` (ingestion, processor, dashboard, 3 GitHub, 2 QA, 3 integration, orchestrator-api, execution-maintenance, host-health, realtime). The email worker (`notifications.email_worker.handler`) exists in code but is not yet in CDK | Clear split for queues and schedules. The **dashboard Lambda serves 245 routes** (255 after merge) and holds the union of all dashboard permissions (D3) |
| **DynamoDB access patterns** | Single table `pml-platform` with tenant-prefixed partitions (`ACCT#<a>#…`) and a sparse `gsi1`; the four v0.1 tables unchanged. No `Scan` in non-test backend code (`grep '\.scan('`: none). Conditional writes and transactions for claims, budgets, rule outbox and email queue | Sound. Lists that filter or sort in memory are capped (`qa/common.py` `MAX_ITEMS_LOADED = 5000` per entity type and project); large projects will hit this (D9) |
| **API Gateway limits** | 243 HTTP routes deployed, 271 after v0.5.1 registration. HTTP API default quota: 300 routes per API (adjustable). 38 v0.1/v0.2 routes still use one Lambda permission each | Approaching the quota (D2) |
| **CloudFormation** | Synthesized stack: **435 resources**, including 246 `AWS::ApiGatewayV2::Route`, 53 `AWS::Lambda::Permission`, 24 alarms, 15 functions/roles/policies, 16 log groups, 8 queues. CloudFormation allows 500 resources per stack | v0.5.1 registration adds 28 routes and the email worker's resources, which leaves very little headroom (D1) |
| **SQS processing** | 4 queues + 4 DLQs (agent events, GitHub, QA reports, integrations); DLQ alarms; idempotent processors | Good. The readiness page reads DLQ depth once its environment variables and `sqs:GetQueueAttributes` are added (pending infra) |
| **Authorization** | Cognito JWT authorizer on dashboard routes; API keys (hashed) for ingestion; host credentials for the Orchestrator API; account id only from the principal; 404 for foreign ids (cross-account tests in every feature suite) | Strong and consistent |
| **IAM** | Per-function roles. Integration secrets scoped to `pjsmidnightlabs/<env>/integrations/*` ([ADR-0029](adr/0029-v051-owner-decisions.md)). Dashboard role: platform table RW, legacy tables, GitHub secret, integration secret CRUD, QA evidence S3, GitHub and integration queues | Least privilege per function, but the dashboard role is wide because the function is wide (D3) |
| **Dependency management** | `pip-audit` and `npm audit` (high for shipped, critical for all) in CI. No Dependabot configuration in `.github/` | Add automated update PRs (D10) |
| **Logging** | Redacting structured logger (`shared/`); API access logs without headers; one log group per function with the configured retention (`logRetention` in `amplify/pml/settings.ts`); DLQ messages kept 14 days. 65 `except Exception` blocks outside tests, mostly isolation boundaries (readiness checks, processors) | Acceptable; review broad handlers for swallowed errors (D11) |
| **Operational costs** | Serverless, pay-per-use. Fixed baseline: two every-minute schedules (execution-maintenance, host-health), about 43,800 invocations each per month, a third with the email worker. Secrets Manager about $0.40 per secret per month (GitHub App + one per Trello connection). See [cost estimate](../deployment/cost-estimate.md), [orchestration costs](../orchestrator/costs.md), [email](../notifications/email.md#costs) | Low. The every-minute functions are the main idle cost (D8) |
| **Error handling** | Uniform `ApiError` → JSON envelope; validation with field-level issues; conditional-write failures mapped to 409; retries with backoff on queues; dead letters for rules and SES | Good |
| **Code duplication** | Four `is_id` implementations (`qa/common.py`, `work/common.py`, `integrations/common.py`, `execution/common.py`); two `now_iso` (`shared/timeutil.py`, `execution/clock.py`); text, choice and list validators in `qa/common.py` reused by other packages | Moderate (D4) |
| **Test coverage** | `def test_` functions by grep (parametrization expands them at run time): backend 841, Orchestrator 126, SDK 52, scripts 13. Frontend 35 Vitest files, 7 Playwright specs. CI runs `pytest --cov=backend` with no threshold, CDK synth tests, Playwright and, on the concurrency branch, a DynamoDB Local job | Broad. No coverage threshold, no frontend coverage, no real-AWS integration environment (D7) |
| **Documentation accuracy** | OpenAPI covers all dashboard routes. Drift: the architecture overview diagram shows the v0.2 system only; the readiness *Required owner QA* link points to the v0.5 plans; `docs/integrations/trello.md` named the code default `pml` as the prefix (corrected in v0.5.1) | Minor drift (D12) |
| **Scalability** | Per-account partitions; budget counters and slot sets are per account, project or host; every-minute maintenance queries `gsi1` shards | Adequate for single-owner and small-team use. Hot partitions only at much higher job rates than the platform targets |

## 4. Technical debt register

Severity: **Critical** (blocks safe operation), **High** (must be fixed before the next feature milestone grows the
affected area), **Medium** (plan it), **Low** (opportunistic).

| ID | Debt | Severity | Evidence | Proposed resolution | Milestone |
| --- | --- | --- | --- | --- | --- |
| D1 | Backend stack close to the CloudFormation limit of 500 resources per stack | **High** | 435 synthesized resources today. v0.5.1 registration adds 28 routes plus the email worker (function, role, policy, log group, 2 schedules, permissions, alarm), about 470 in total | Before v0.6 adds routes: (a) serve the authenticated dashboard routes through one greedy route (`ANY /v1/{proxy+}` with the JWT authorizer) and keep routing in the handler, which already has `ROUTES`, keeping literal public and Orchestrator routes explicit; or (b) move route groups into nested stacks. Also replace the 38 per-route Lambda permissions with one API-scoped permission (−37 resources) | v0.5.2 / start of v0.6 |
| D2 | HTTP API route count near the default quota | **High** | 271 routes after v0.5.1 vs 300 per API (adjustable) | Same as D1 (a), which reduces the dashboard to a handful of routes. Until then, request a quota increase before registering more | v0.5.2 / start of v0.6 |
| D3 | One dashboard Lambda with 255 routes and the union of all dashboard permissions | Medium | `ROUTES` count; dashboard grants in `resources.ts` (platform RW, S3 evidence, GitHub secret, integration secrets CRUD, queues) | Split by domain when D1 is done (core/QA, work+integrations, execution+hosts), each with its own role; the route tables already exist per package | v0.6–v0.7 |
| D4 | Shared validation lives in `qa/common.py`; duplicated helpers | Medium | 20 `from qa` imports in `execution`, 12 in `hosts`, 10 in `work`, 6 in `integrations`; four `is_id`, two `now_iso` | Move validators and id helpers to `shared/validation.py` and `shared/ids.py`; keep re-exports for one release | v0.6 (opportunistic) |
| D5 | v0.5.1 infrastructure not yet registered | **High (release)** | 18 + 10 routes missing from CDK; email worker not deployed; readiness DLQ variables and `sqs:GetQueueAttributes` missing; route-sync tests deselected on feature branches | The planned v0.5.1 infrastructure step; re-enable `test_every_dashboard_route_is_registered_in_cdk` and the v5 route-sync tests | v0.5.1 (before merge to main) |
| D6 | Production website gaps | **High** | No security headers; SPA deep links answer 301 → 404; hashed assets `max-age=0` ([verification](../deployment/verification-v0.5.1.md)) | Apply the proposed Amplify custom headers and the 200 SPA rewrite (owner action in the Amplify console or `deploy/`), then re-run `scripts/verify_deployment.sh web` | v0.5.2 (owner) |
| D7 | No real-AWS, real-provider or real-host verification; no coverage threshold | High (process) | Concurrency verified only against DynamoDB Local; providers mocked; systemd-scope mode designed but not run on a real systemd host | Owner QA ([v0.5.1 checklist](../qa/v0.5.1-owner-qa.md)), the [Orchestrator pilot](../orchestrator/pilot-v0.5.1.md) and [Trello pilot](../integrations/trello-pilot-v0.5.1.md); run the opt-in AWS concurrency procedure once in a non-production account; add a backend coverage floor | v0.5.1 owner QA, then v0.6 |
| D8 | Idle cost of every-minute schedules | Low | execution-maintenance and host-health, plus the email worker, each about 43,800 invocations per month | Merge into one scheduler with internal steps, or skip work when no account has hosts or queued email (cheap sentinel item) | v0.7 |
| D9 | In-memory list filtering capped at 5,000 items per entity type and project | Medium | `qa/common.py` `MAX_ITEMS_LOADED`, used by overview, plans, defects, evidence | Add sparse GSI keys for the most common filters (status, assignee) when a project approaches the cap; surface `truncated` in the UI | v0.7 |
| D10 | No automated dependency update PRs | Low | No Dependabot config in `.github/` | Add Dependabot for npm, pip and GitHub Actions (weekly) | v0.5.2 |
| D11 | Broad exception handlers | Low | 65 `except Exception` outside tests | Review each: keep at isolation boundaries with logging, narrow elsewhere | v0.6 (opportunistic) |
| D12 | Documentation drift | Low | Overview diagram is v0.2-only; readiness owner-QA link targets the v0.5 plans; route counts in older docs | Redraw the overview for v0.5.1; point readiness to `/docs/operations/owner-qa-v0.5.1` (`backend/readiness/service.py`); keep the route inventory in this review current | v0.5.2 |
| D13 | Shared Lambda runtime boto3 vs pinned test boto3/moto | Low | `backend/requirements.txt` relies on the runtime's boto3 | Pin a tested boto3 floor in `requirements-dev.txt` and record the runtime version in the verification script | v0.6 |

No item is Critical: none blocks safe operation today, because every risky capability (remote execution, automatic
dispatch, external writes, email) is off by default.

## 5. v0.6 preparation

§21 of the v0.5.1 specification is covered by [AI context interfaces](ai-context-interfaces.md). It provides a
read-only, tenant-scoped context service (`backend/context/service.py`) with snapshots for project information,
requirements, tasks, dependencies, milestones, agents, host availability, execution history, GitHub activity, QA
results, defects, release readiness, budget information and workflow recommendations. It also defines the rules for
explainability, authorization of recommendations and no inherited execution permissions. Nothing is missing from
that list. Before v0.6 starts, three items from this review apply:

1. Resolve D1 and D2 before adding AI routes, because the AI subsystem will need new API surface. *(v0.5.2: resolved
   without a catch-all route — AI routes go on the new AI API in the new `ai` stack, and `pml` may not grow; see
   [modular infrastructure](modular-infrastructure.md) and [v0.6/v0.7 infrastructure](v0.6-v0.7-infrastructure.md).)*
2. Any route that exposes snapshots must sit behind the existing Cognito authorizer and pass the account id from the
   principal, never from a request body or model output (rule 2 of the interfaces document).
3. AI recommendations must be stored through the existing recommendation path (`rules.store`) so that they inherit
   pending, expiry, audit and user-apply semantics. Do not add a parallel path.
