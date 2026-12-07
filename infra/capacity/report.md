# Infrastructure capacity report

Generated 2026-12-07T18:48:15.459Z from commit 4a0d8053eaf611411ad355023e9137f9440392be by `npm run infra:capacity -- --write`. Source: **synthesized** templates of `amplify/backend.ts` (what Amplify deploys), not measured from AWS.

Release v0.5.2. Thresholds: warn 70%, high 80%, block 90% (`infra/capacity/thresholds.json`). Limits and sources: `infra/capacity/limits.json`. Baseline exceptions: `infra/capacity/baseline.json`.

**Gate: PASS**

## Scenario `production`

Production branch (main) with an alarm e-mail; optional features at their defaults (AI off, SES email off).

### CloudFormation templates

| Stack | Resources | % of limit | Remaining | Status | Outputs | Parameters | Mappings | Template bytes |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| ai | 26 / 500 | 5.2% | 474 | ok | 5 / 200 | 7 / 200 | 0 / 200 | 32081 |
| auth | 7 / 500 | 1.4% | 493 | ok | 3 / 200 | 0 / 200 | 0 / 200 | 8082 |
| pml | 461 / 500 | 92.2% | 39 | BASELINE (baseline max 470, expires v0.6) | 30 / 200 | 2 / 200 | 0 / 200 | 365545 |
| root | 10 / 500 | 2% | 490 | ok | 24 / 200 | 1 / 200 | 0 / 200 | 19250 |

All templates together: 504 resources (20.2% of the 2500 resources one nested-stack operation may touch).

### APIs

| Stack | API | Protocol | Routes | % | Status | Integrations | Authorizers | Stages | Route limit |
| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| pml | HttpApi | HTTP | 271 / 300 | 90.3% | BASELINE (baseline max 271) | 7 / 300 (fixed) | 1 / 10 | 1 | adjustable |
| pml | RealtimeApi | WEBSOCKET | 3 / 300 | 1% | ok | 1 / 300 (adjustable) | 0 / 10 | 1 | adjustable |
| ai | AiHttpApi | HTTP | 2 / 300 | 0.7% | ok | 1 / 300 (fixed) | 1 / 10 | 1 | adjustable |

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

Production with every optional feature on: SES email notifications, AI enabled, Bedrock permissions.

### CloudFormation templates

| Stack | Resources | % of limit | Remaining | Status | Outputs | Parameters | Mappings | Template bytes |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| ai | 26 / 500 | 5.2% | 474 | ok | 5 / 200 | 7 / 200 | 0 / 200 | 33799 |
| auth | 7 / 500 | 1.4% | 493 | ok | 3 / 200 | 0 / 200 | 0 / 200 | 8082 |
| pml | 470 / 500 | 94% | 30 | BASELINE (baseline max 470, expires v0.6) | 30 / 200 | 2 / 200 | 0 / 200 | 379220 |
| root | 10 / 500 | 2% | 490 | ok | 24 / 200 | 1 / 200 | 0 / 200 | 19250 |

All templates together: 513 resources (20.5% of the 2500 resources one nested-stack operation may touch).

### APIs

| Stack | API | Protocol | Routes | % | Status | Integrations | Authorizers | Stages | Route limit |
| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| pml | HttpApi | HTTP | 271 / 300 | 90.3% | BASELINE (baseline max 271) | 7 / 300 (fixed) | 1 / 10 | 1 | adjustable |
| pml | RealtimeApi | WEBSOCKET | 3 / 300 | 1% | ok | 1 / 300 (adjustable) | 0 / 10 | 1 | adjustable |
| ai | AiHttpApi | HTTP | 2 / 300 | 0.7% | ok | 1 / 300 (fixed) | 1 / 10 | 1 | adjustable |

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

