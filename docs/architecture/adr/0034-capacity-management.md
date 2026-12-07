# ADR-0034: Capacity management — thresholds, baseline exceptions and CI enforcement

* Status: Accepted (v0.5.2)
* Related: [ADR-0030](0030-modular-infrastructure.md), [ADR-0031](0031-domain-specific-apis.md),
  [inventory](../infrastructure-inventory.md)

## Context

At v0.5.1 the `pml` template had 461 resources (470 with SES e-mail) of the fixed 500, and the core HTTP API 271
routes of the default 300. Nothing stopped a change from crossing these limits; the first sign would have been a
failed production deployment.

AWS quotas are either **fixed** (cannot be raised) or **adjustable** (can be raised for an account, sometimes per
resource, through Service Quotas or Support). Treating them alike is wrong in both directions.

## Decision

* **Measured from synthesized templates in CI.** `npm run infra:capacity` (`scripts/infra_capacity.ts`,
  `infra/lib/*.ts`) synthesizes the real `amplify/backend.ts` for two scenarios — `production` (main, alarm e-mail,
  optional features at defaults) and `worst_case` (SES e-mail, AI and Bedrock on) — and counts per template:
  resources, outputs, parameters, mappings and template bytes; per API: routes, integrations, authorizers, stages;
  per function: estimated environment size. No AWS calls.
* **Limits are configuration, with sources.** `infra/capacity/limits.json` lists each quota with its value, `kind`
  (`fixed` or `adjustable`), the official AWS documentation URL and the date it was read. Fixed CloudFormation limits:
  500 resources, 200 outputs, 200 parameters, 200 mappings per template, 1 MB template body from S3, 2,500 resources
  per nested-stack operation. HTTP API routes per API: 300, adjustable per API. Adjustable quotas take an
  `account_override` (the value AWS granted); fixed ones ignore it.
* **Thresholds** (`infra/capacity/thresholds.json`, percent of the effective limit): **warn 70**, **high 80**,
  **block 90**. Warn and high are reported; block fails the gate.
* **Baseline exceptions** (`infra/capacity/baseline.json`) cover infrastructure that was already above the block
  threshold when the gate was introduced: `pml` resources (max 470, the v0.5.1 worst case) and `pml/HttpApi` routes
  (max 271). An item under an exception may stay **at or below** its recorded value; any growth fails. Exceptions
  carry a reason, the owner decision reference and an expiry (`v0.6`); after the expiry the normal thresholds apply,
  so `pml` must be at or below its baseline and every new resource must go elsewhere. Raising a baseline `max` is not
  an allowed fix.
* **Fixed limits always fail.** Exceeding a fixed AWS limit fails the gate even under a baseline exception.
* **Enforcement.** The `infrastructure` job of `.github/workflows/ci.yml` runs the gate on every push and pull
  request, and the infrastructure tests fail when the committed reports (`infra/capacity/report.json`,
  `infra/capacity/report.md`, `backend/readiness/infra_capacity.json`) are stale.
* **Reports.** `report.json` (machine-readable), `report.md` (human-readable) and the readiness copy shown to
  platform operators, all labelled *synthesized*.

## Current numbers (synthesized, v0.5.2)

From `infra/capacity/report.md` (generated from the integration commit; not measured from AWS):

| Stack | Production | Worst case | Status |
| --- | ---: | ---: | --- |
| `pml` | 461 / 500 (92.2 %) | 470 / 500 (94 %) | baseline exception (max 470, expires v0.6) |
| `ai` | 26 / 500 (5.2 %) | 26 / 500 | ok |
| `auth` | 7 / 500 | 7 / 500 | ok |
| root | 10 / 500 | 10 / 500 | ok |
| all templates | 504 / 2,500 per operation | 513 | ok |

| API | Routes | Status |
| --- | ---: | --- |
| core HTTP API (`pml`) | 271 / 300 (90.3 %) | baseline exception (max 271) |
| realtime WebSocket API (`pml`) | 3 / 300 | ok |
| AI HTTP API (`ai`) | 2 / 300 | ok |

Also reported: the dashboard function's environment variables are about 3.6 KB of the fixed 4 KB Lambda limit in
production (88 %, *high*) and about 3.8 KB with SES e-mail (93 %). Do not add environment variables to the dashboard
function; new configuration belongs to new functions in new stacks.

## Consequences

* Capacity problems are found in CI, not during a production deployment.
* `pml` cannot grow. v0.6 and v0.7 work that needs resources or routes must use the AI API/stack or a new domain stack
  ([v0.6/v0.7 requirements](../v0.6-v0.7-infrastructure.md)).
* Raising the core API's route quota is possible (adjustable) but does not help: the `pml` template would still hit
  the fixed resource limit. The route quota override is for future domain APIs if they ever need it.
* The numbers are synthesized. The readiness page never shows them as healthy, and the owner confirms deployed counts
  ([QA-V052-02](../../qa/v0.5.2-owner-qa.md)).
