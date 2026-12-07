# Infrastructure capacity report

Generated 2026-12-07T21:18:23.270Z from commit 5aa1ba66f1d16139bfa3dfc9f7f400158ae279ec by `npm run infra:capacity -- --write`. Source: **synthesized** templates of `amplify/backend.ts` (what Amplify deploys), not measured from AWS.

Release v0.5.2. Thresholds: warn 70%, high 80%, block 90% (`infra/capacity/thresholds.json`). Limits and sources: `infra/capacity/limits.json`. Baseline exceptions: `infra/capacity/baseline.json`.

**Gate: PASS**

## Scenario `production`

Production branch (main) with an alarm e-mail; optional features at their defaults (AI off, SES email off).

### CloudFormation templates

| Stack | Resources | % of limit | Remaining | Status | Outputs | Parameters | Mappings | Template bytes |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| ai | 65 / 500 | 13% | 435 | ok | 5 / 200 | 9 / 200 | 0 / 200 | 58134 |
| auth | 7 / 500 | 1.4% | 493 | ok | 3 / 200 | 0 / 200 | 0 / 200 | 8082 |
| pml | 461 / 500 | 92.2% | 39 | BASELINE (baseline max 470, expires v0.6) | 32 / 200 | 2 / 200 | 0 / 200 | 365851 |
| root | 10 / 500 | 2% | 490 | ok | 24 / 200 | 1 / 200 | 0 / 200 | 19910 |

All templates together: 543 resources (21.7% of the 2500 resources one nested-stack operation may touch).

### APIs

| Stack | API | Protocol | Routes | % | Status | Integrations | Authorizers | Stages | Route limit |
| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| pml | HttpApi | HTTP | 271 / 300 | 90.3% | BASELINE (baseline max 271) | 7 / 300 (fixed) | 1 / 10 | 1 | adjustable |
| pml | RealtimeApi | WEBSOCKET | 3 / 300 | 1% | ok | 1 / 300 (adjustable) | 0 / 10 | 1 | adjustable |
| ai | AiHttpApi | HTTP | 39 / 300 | 13% | ok | 1 / 300 (fixed) | 1 / 10 | 1 | adjustable |

### Lambda environment size (4 KB fixed limit, largest first)

| Stack | Function | Variables | Estimated bytes | % | Status |
| --- | --- | ---: | ---: | ---: | --- |
| pml | PmlDashboardFunction | 36 | 3613 | 88.2% | HIGH |
| pml | PmlIntegrationProcessorFunction | 25 | 2000 | 48.8% | ok |
| pml | PmlGitHubProcessorFunction | 24 | 1938 | 47.3% | ok |
| pml | PmlQaProcessorFunction | 23 | 1787 | 43.6% | ok |
| pml | PmlProcessorFunction | 22 | 1638 | 40% | ok |
| pml | PmlExecutionMaintenanceFunction | 21 | 1503 | 36.7% | ok |

Deploy-time values (table names, queue URLs, ARNs) are estimated at 128 bytes each.

## Scenario `worst_case`

Production with every optional feature on: SES email notifications, AI enabled, Bedrock permissions, scheduled AI reports.

### CloudFormation templates

| Stack | Resources | % of limit | Remaining | Status | Outputs | Parameters | Mappings | Template bytes |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| ai | 72 / 500 | 14.4% | 428 | ok | 5 / 200 | 9 / 200 | 0 / 200 | 69559 |
| auth | 7 / 500 | 1.4% | 493 | ok | 3 / 200 | 0 / 200 | 0 / 200 | 8082 |
| pml | 470 / 500 | 94% | 30 | BASELINE (baseline max 470, expires v0.6) | 32 / 200 | 2 / 200 | 0 / 200 | 379526 |
| root | 10 / 500 | 2% | 490 | ok | 24 / 200 | 1 / 200 | 0 / 200 | 19910 |

All templates together: 559 resources (22.4% of the 2500 resources one nested-stack operation may touch).

### APIs

| Stack | API | Protocol | Routes | % | Status | Integrations | Authorizers | Stages | Route limit |
| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| pml | HttpApi | HTTP | 271 / 300 | 90.3% | BASELINE (baseline max 271) | 7 / 300 (fixed) | 1 / 10 | 1 | adjustable |
| pml | RealtimeApi | WEBSOCKET | 3 / 300 | 1% | ok | 1 / 300 (adjustable) | 0 / 10 | 1 | adjustable |
| ai | AiHttpApi | HTTP | 39 / 300 | 13% | ok | 1 / 300 (fixed) | 1 / 10 | 1 | adjustable |

### Lambda environment size (4 KB fixed limit, largest first)

| Stack | Function | Variables | Estimated bytes | % | Status |
| --- | --- | ---: | ---: | ---: | --- |
| pml | PmlDashboardFunction | 41 | 3803 | 92.8% | BLOCK |
| pml | PmlIntegrationProcessorFunction | 30 | 2190 | 53.5% | ok |
| pml | PmlGitHubProcessorFunction | 29 | 2128 | 52% | ok |
| pml | PmlQaProcessorFunction | 28 | 1977 | 48.3% | ok |
| pml | PmlProcessorFunction | 27 | 1828 | 44.6% | ok |
| pml | PmlExecutionMaintenanceFunction | 26 | 1693 | 41.3% | ok |

Deploy-time values (table names, queue URLs, ARNs) are estimated at 128 bytes each.

