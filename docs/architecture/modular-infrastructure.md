# Modular infrastructure (v0.5.2)

v0.5.2 makes the AWS infrastructure extensible without moving anything that already exists. The production stack
`pml` stays as it is (same logical IDs, same physical resources, same URLs). New capabilities go into **new
Amplify-managed nested stacks** with their **own APIs**, starting with the shared AI Engine foundation in the `ai`
stack. Capacity guardrails and a template diff guard stop `pml` from growing past its limits and stop any change that
would replace or delete a stateful resource.

* Current design, synthesized counts and ownership: [infrastructure inventory](infrastructure-inventory.md).
* Decisions: [ADR-0030](adr/0030-modular-infrastructure.md) (nested stacks), [ADR-0031](adr/0031-domain-specific-apis.md)
  (domain APIs), [ADR-0032](adr/0032-shared-resources-and-cross-stack-references.md) (shared resources and
  cross-stack references), [ADR-0033](adr/0033-deployment-strategy.md) (deployment and rollback),
  [ADR-0034](adr/0034-capacity-management.md) (capacity), [ADR-0035](adr/0035-stateful-resource-protection.md)
  (stateful protection), [ADR-0036](adr/0036-ai-infrastructure-foundation.md) (AI infrastructure).
* What v0.6 and v0.7 must follow: [v0.6/v0.7 infrastructure requirements](v0.6-v0.7-infrastructure.md).

> **Verification level.** Everything here was verified by synthesizing the CloudFormation templates and by automated
> tests (CDK assertions, the capacity gate, the template diff guard, pytest with moto, Vitest). **Nothing was deployed
> or read from AWS** by this work. The counts below are synthesized; the deployed counts are confirmed by the owner
> ([v0.5.2 owner QA](../qa/v0.5.2-owner-qa.md)).

The docs center shows the Mermaid diagrams below as source text; each diagram also has a plain-text version.

## Current architecture (v0.5.1)

```mermaid
flowchart TB
  subgraph Clients
    SPA[React SPA - Amplify Hosting]
    AG[Agents / CI / SDK]
    GH[GitHub App webhooks]
    TR[Trello webhooks]
    OH[Orchestrator hosts]
  end
  subgraph root[Amplify root stack]
    subgraph auth[auth nested stack]
      UP[(Cognito user pool + client)]
    end
    subgraph pml[pml nested stack - 461 resources]
      API[Core HTTP API - 271 routes]
      WS[Realtime WebSocket API - 3 routes]
      FN[15 Lambda functions]
      Q[(4 queues + 4 DLQs)]
      T[(5 DynamoDB tables)]
      S3[(QA evidence bucket)]
      SEC[(GitHub App secret)]
      EB[4 schedules]
      CW[24 alarms + SNS]
    end
  end
  SPA -- Cognito JWT --> API
  SPA --> WS
  AG -- API key --> API
  GH -- HMAC --> API
  TR -- webhook secret --> API
  OH -- host credential --> API
  API --> FN
  WS --> FN
  EB --> FN
  FN --> Q --> FN
  FN --> T
  FN --> S3
  FN --> SEC
  API -. JWT issuer/audience .-> UP
```

```
Amplify root stack (amplify-d1963zeeaondu0-main-branch-408e1754cd)
├── auth (6 resources)  Cognito user pool + app client, identity pool, 2 roles
└── pml  (461 resources)
    ├── Core HTTP API      271 routes (255 Cognito JWT, 16 handler-authenticated)  ◄─ SPA, agents, CI, GitHub, Trello, hosts
    ├── Realtime WS API      3 routes                                                ◄─ SPA
    ├── 15 Lambda functions, 15 roles, 16 log groups
    ├── 4 SQS queues + 4 DLQs, 4 EventBridge schedules
    ├── 5 DynamoDB tables (pml-accounts, pml-api-keys, pml-agents, pml-messages, pml-platform)
    ├── QA evidence bucket, GitHub App secret
    └── 24 alarms → SNS topic
Limits: pml at 92.2 % of 500 resources (fixed); core API at 90.3 % of 300 routes (adjustable)
```

## Proposed architecture (v0.5.2 and later)

```mermaid
flowchart TB
  subgraph root[Amplify root stack - the only deployer]
    subgraph auth[auth]
      UP[(Cognito user pool + client)]
      GRP[platform-operators group]
    end
    subgraph pml[pml - frozen identity, additive only]
      API[Core HTTP API]
      WS[Realtime API]
      T[(Shared tables incl. pml-platform)]
      S3[(QA evidence bucket)]
      SNS[Alarm topic]
    end
    subgraph ai[ai - new in v0.5.2]
      AIAPI[AI HTTP API /v1/ai/*]
      AIF[AI API function]
      AIQ[(AI request queue + DLQ)]
      AIW[AI worker - event source disabled by default]
      PB[Permissions boundary]
    end
    subgraph future[future domain stacks - only when needed]
      F1[e.g. reporting, integrations, orchestrator, analytics]
    end
  end
  AIAPI -. JWT .-> UP
  AIF --> T
  AIW --> T
  AIQ --> AIW
  AIAPI --> AIF
  ai -. alarms .-> SNS
  future -. references .-> T
  future -. JWT .-> UP
```

```
Amplify root stack — Amplify Gen 2 is the only deployment system
├── auth   Cognito user pool + client (+ group platform-operators)          owner of identity
├── pml    unchanged identity; additive changes only                         owner of shared data
│          core HTTP API (existing URLs), realtime API, 5 tables, evidence bucket, GitHub App secret, alarm topic
├── ai     new: AI HTTP API (/v1/ai/health, /v1/ai/status), AI API + worker functions,
│          request queue + DLQ, permissions boundary, alarms → pml alarm topic
└── (later) new domain stacks with their own APIs — only when a domain needs one (ADR-0031)
Logical boundaries (not all are stacks): core/shared · agent monitoring · external integrations · QA ·
tasks/requirements · Orchestrator · shared AI Engine · AI engineering intelligence · build/release · analytics · commercial
```

Logical boundaries are code and ownership boundaries first. A boundary gets its own stack only when it needs its own
deployable resources (an API, queues, functions) — [ADR-0030](adr/0030-modular-infrastructure.md) lists the
criteria, so the infrastructure does not fragment into many tiny stacks.

## Stack dependencies

```mermaid
flowchart LR
  auth[auth] --> pml[pml]
  auth --> ai[ai]
  pml --> ai
  auth --> root[root outputs]
  pml --> root
  ai --> root
```

```
auth ──► pml ──► ai ──► root outputs (amplify_outputs.json: custom.pml + custom.services)
  └──────────────► ai
pml never references ai (tested); auth references nothing; no cycles.
CloudFormation order: auth, then pml, then ai, then the root outputs.
```

| Consumer | Producer | Values (CDK reference → nested-stack parameter) |
| --- | --- | --- |
| `pml` | `auth` | user pool id, app client id (JWT authorizer issuer and audience) |
| `ai` | `auth` | user pool id, app client id |
| `ai` | `pml` | platform table name and ARN, accounts table name and ARN, alarm topic ARN (only with an alarm e-mail) |
| root | `pml`, `ai` | API endpoints for `custom.pml` and `custom.services` |

## AI API request flow

```mermaid
sequenceDiagram
  participant B as Browser (signed in)
  participant G as AI HTTP API (ai stack)
  participant C as Cognito (auth stack)
  participant L as AI API function
  participant D as Shared tables (pml stack)
  B->>G: GET /v1/ai/status, Authorization: Bearer access token
  G->>C: verify JWT (issuer, audience = shared app client; keys cached)
  alt invalid or missing token
    G-->>B: 401 (gateway)
  else valid
    G->>L: invoke with JWT claims and request id
    L->>L: re-check claims (access token, client id, issuer, expiry)
    L->>D: GetItem accounts (sub -> account), Query ACCT#a#AIUSAGE
    L-->>G: 200 status (AI disabled, no providers configured)
    G-->>B: response with the same envelope, headers and CORS as the core API
  end
  Note over L: never calls an AI provider, never reads a secret value, never returns ARNs or URLs
```

```
Browser ── GET /v1/ai/status (Bearer token, same Cognito session as the core API) ──► AI HTTP API ($default stage,
   10 req/s, burst 20, access logs with request id)
      │ JWT authorizer: shared user pool + app client  ── invalid ──► 401
      ▼
   AI API function (ai_api.handler): explicit route table; claims re-checked (access token, client id, issuer, expiry); unknown route → 404 envelope
      │ pml-accounts GetItem (resolve account, read-only)   pml-platform Query ACCT#<a>#AIUSAGE (read-only)
      ▼
   200 {ai_enabled: false, providers: [], limits: {paid_calls: "disabled"}, usage: {refused_requests, cost_usd: 0}, …}  — no provider call, no secret read

GET /v1/ai/health: no authorizer, data-free liveness ({"status": "ok", version}); reads nothing.
Queue path (future): producer ─► AI request queue ─► AI worker (event source DISABLED unless PML_AI_ENABLED=true)
   worker validates the envelope; malformed → DLQ (3 receives); valid → refused while no provider is configured,
   one idempotent ACCT#<a>#AIUSAGE REFUSED#<request_id> record.
```

## What changed in v0.5.2

| Area | Change |
| --- | --- |
| Stacks | New `ai` nested stack (26 resources synthesized). `pml` unchanged except Lambda code and 5 additive outputs. `auth` gains the `platform-operators` group. |
| APIs | New AI HTTP API with 2 routes. Core API: 271 routes, no route added, moved or renamed. |
| Frontend | `custom.services` output (one URL per service) next to the unchanged `custom.pml`; `frontend/src/config/services.ts`; the AI API URL is optional. |
| Readiness | Operators (`platform-operators`) see an infrastructure section (synthesized capacity, queues, AI configuration, deployment status `unverified`). |
| Guardrails | Capacity gate (warn 70 %, high 80 %, block 90 %, baseline exceptions for `pml`) and template diff guard in CI ([ADR-0034](adr/0034-capacity-management.md), [ADR-0035](adr/0035-stateful-resource-protection.md)). |
| Costs | AI stack idle cost is about zero ([cost estimate](../deployment/cost-estimate.md#v052-ai-stack)). |
