# ADR-0031: Domain-specific APIs, starting with the AI API

* Status: Accepted (v0.5.2)
* Related: [ADR-0030](0030-modular-infrastructure.md), [ADR-0034](0034-capacity-management.md),
  [ADR-0036](0036-ai-infrastructure-foundation.md)

## Context

The core HTTP API (`pjsmidnightlabs-prod`, `https://ofb532uo9h.execute-api.us-west-1.amazonaws.com`) serves 271
routes: the dashboard (255, Cognito JWT), agent reporting (`POST /v1/report`, API key), QA report upload (API key),
the GitHub and Trello webhooks (signatures), and the Orchestrator host API (10 routes, host credentials). The default
quota is 300 routes per HTTP API; it can be raised per API, but every route also costs CloudFormation resources in
the `pml` template (a route and, for most, a Lambda permission).

Agents, CI pipelines, the GitHub App, Trello webhooks and Orchestrator hosts are configured with URLs on this API.
Changing those URLs breaks integrations that the platform does not control.

## Decision

* **Existing URLs and contracts are preserved.** No existing route moves to another API, changes its path, method,
  authorization or response contract. `custom.pml.*` in `amplify_outputs.json` keeps its keys and values.
* **New domains get their own API in their own stack.** v0.5.2 starts with the **AI API** (`ai` stack):
  `GET /v1/ai/health` (no authorizer, data-free liveness) and `GET /v1/ai/status` (Cognito JWT, account-scoped). All
  future AI endpoints go on the AI API, never on the core API.
* **Existing domains are not migrated for symmetry.** Reporting, integrations, QA, tasks, Orchestrator and
  releases/analytics stay on the core API until one of these criteria is met for that domain:
  1. the core API would cross its block threshold (90 % of the route quota) without an owner-approved quota increase;
  2. the domain needs a different scaling, throttling or availability profile (for example high-volume ingestion);
  3. the domain needs a different authentication model at the gateway (host credentials, webhooks, API keys);
  4. the domain moves to its own stack under [ADR-0030](0030-modular-infrastructure.md).
  A domain that moves gets a **new** API for **new** routes. Existing routes stay where they are unless the owner
  separately authorizes a URL migration with a published deprecation period.
* **No catch-all routes to reduce counts.** Routes stay explicit (method + path). A proxy route (`ANY /{proxy+}`) or
  grouped route would hide route-level authorization, validation, throttling and observability; it is not used to
  save routes. If routes are ever grouped, each grouped route must keep its own authorization decision, validation,
  per-route throttling where needed, and route-level logging and metrics.
* **Consistency across APIs.** Every API uses:
  * the shared Cognito user pool and app client for user requests (same access token; the frontend reuses one session);
  * separate, non-Cognito authentication only where it exists today: API keys (agent reporting, QA upload), webhook
    signatures (GitHub, Trello), host credentials (Orchestrator);
  * the same CORS policy (`httpApiCorsPreflight` in `amplify/pml/resources.ts`: site origins, no credentials);
  * the same error envelope (`{"success": false, "error": {...}, "request_id"}`), validation helpers and base headers;
  * stage throttling and access logs with the API Gateway request id (the correlation id returned in errors);
  * a version prefix (`/v1/...`), and an OpenAPI description in `docs/api/` when the API gains public routes.
* **Frontend service configuration.** The website reads every API URL through `frontend/src/config/services.ts`
  (`custom.services` > `custom.pml` > `VITE_*`). A missing optional API (for example the AI API) shows as "not
  configured" and never breaks the build.

## Consequences

* The core API stays at 271 routes (90.3 % of 300); its baseline exception forbids growth
  ([ADR-0034](0034-capacity-management.md)). New dashboard features in v0.6+ that need routes go to a domain API.
* Each new API has its own URL, stage, throttling and alarms, and appears in `custom.services` and the capacity
  report.
* Clients that only use existing URLs need no change.
* Cross-API features (for example a page that calls the core API and the AI API) make two requests with the same
  token; there is no API-to-API call through the public endpoints.
