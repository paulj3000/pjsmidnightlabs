# AI Engine contract for feature modules (v0.6)

Status: **binding interface** for every AI feature (PML02 project-manager analyses, PML03 agent coordination and
Recommendation Center, v0.7 QA/code review). Owner: PML01 (shared AI Engine). Package: `backend/ai_engine/`.

A feature module declares *what* it needs. The engine owns *everything else*: settings and the AI on/off switch,
provider adapters, credentials, model routing and fallback, budgets (atomic reservation, settlement, notifications),
tenant-scoped context retrieval, prompt construction with untrusted-data boundaries, secret redaction, structured
output validation with one bounded repair, the run record, usage records and the audit trail.

**Feature modules never import a provider adapter, never read a secret, never call boto3 for a model, never build
their own prompt envelope and never execute anything a model says.** If a feature needs something the contract does
not offer, ask PML01 to extend the engine; do not work around it.

## 1. Declaring a feature

Create a module in `backend/ai_features/` (auto-discovered: every module in that package is imported once when the
engine loads its registry) and call `register_feature`:

```python
from ai_engine import ContextNeed, FeatureSpec, PromptTemplate, register_feature

STATUS_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "health", "findings", "missing_information"],
    "properties": {
        "summary": {"type": "string", "maxLength": 2000},
        "health": {"type": "string", "enum": ["on_track", "at_risk", "off_track", "unknown"]},
        "findings": {
            "type": "array",
            "maxItems": 20,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["title", "detail", "evidence_refs"],
                "properties": {
                    "title": {"type": "string", "maxLength": 200},
                    "detail": {"type": "string", "maxLength": 1000},
                    "evidence_refs": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
                },
            },
        },
        "missing_information": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
    },
}

register_feature(
    FeatureSpec(
        name="pm.project_status",  # ^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$, unique
        title="Project status analysis",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": [],
            "properties": {"focus": {"type": "string", "maxLength": 200}},
        },
        output_schema=STATUS_OUTPUT,
        prompt=PromptTemplate(
            template_id="pm.project_status",
            version="1",  # bump on every wording change; stored on every run
            system="You are the project status analyst of PJS Midnight Labs ...",
            task="Assess the project's delivery status from the data blocks. Cite evidence_refs ...",
        ),
        context=(
            ContextNeed("project", required=True),
            ContextNeed("tasks", limit=60),
            ContextNeed("dependencies", limit=100),
            ContextNeed("defects", limit=30),
            ContextNeed("knowledge", limit=3),  # project knowledge base, keyword-ranked
        ),
        route_class="balanced",  # fast | balanced | deep | structured | long_context
        max_output_tokens=2000,
        max_context_tokens=24000,  # estimated tokens of all data blocks together (truncated to fit)
        requires_project=True,
        evidence_field="evidence_refs",  # every value must resolve to a context item of this run
        simulated_output=lambda sim: {...},  # deterministic, schema-valid; see section 6
    )
)
```

### `FeatureSpec` fields

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | yes | Dotted, lower case, unique. Used in API calls, run records, usage records and per-feature budgets. |
| `title` | yes | Human label (provider-neutral). |
| `input_schema` | yes | JSON Schema of the run input (validated at enqueue: 422 `ai_input_invalid`). Max 16 KB of input. |
| `output_schema` | yes | JSON Schema of the structured result. Must be an object schema in the **strict subset** (section 4). |
| `prompt` | yes | `PromptTemplate(template_id, version, system, task)`: *trusted* text only — never interpolate input or data into it. |
| `context` | no | Tuple of `ContextNeed(kind, limit=None, params={}, required=False, priority=None)` (section 3). |
| `route_class` | no | Default model route class (default `balanced`). Owners may override per feature. |
| `max_output_tokens` | no | Hard cap sent to the provider and used for the budget reservation (default 2000, max 32000). |
| `max_context_tokens` | no | Budget for all data blocks (default 24000, max 200000). |
| `requires_project` | no | When true (default) the run must name a project of the caller's account. |
| `evidence_field` | no | Name of the output key holding context references (default `evidence_refs`). Unknown references make the output invalid (repair, then typed failure) — the model cannot cite records it was not given. |
| `simulated_output` | no | `callable(SimulationInput) -> dict` returning a deterministic schema-valid result for the Simulated provider. Without it the simulated provider synthesizes a minimal schema-valid object. |
| `context_builder` | no | `callable(ContextRequest) -> list[ContextItem]` for extra, feature-specific context. It receives the *authenticated* account id; it must read only that account's data and return bounded, redacted items (they are still wrapped as untrusted data). |
| `context_builder_priority` | no | Truncation priority (integer 0..100, default 50) of the `context_builder` block; higher is kept longer (section 3). Declare it when the builder returns small, high-value items (measured facts, approved requirements, agent profiles). |
| `on_result` | no | `callable(RunOutcome) -> dict | None`, called in the worker **after** validation with the validated output. Use it to persist recommendations (status `pending`). It must not execute, dispatch, approve or merge anything. Its return value (small JSON) is stored as `run.links` (for example `{"recommendation_ids": [...]}`). Exceptions are caught, logged by type and stored as `links_error`; the run stays succeeded. |
| `scheduled_allowed` | no | Default false. Scheduled (non-user) runs of this feature are refused unless true **and** the owner enabled scheduled AI. |
| `subsystem` | no | Grouping label for usage reports (`pm`, `coordination`, `qa`, `review`, ...). |

## 2. Running a feature

```python
from ai_engine import enqueue_run, execute_run, get_run, list_runs, run_feature_sync

run = enqueue_run(
    account_id,
    actor=principal_sub,
    feature="pm.project_status",
    input={"focus": "release"},
    project_id=pid,
    idempotency_key="optional-client-key",
)
# -> public run dict, status "queued" (the API returns 202)

run = execute_run(account_id, run["run_id"])  # what the worker does (tests may call it directly)
run = run_feature_sync(account_id, actor=..., feature=..., input=..., project_id=...)  # enqueue + execute inline
```

* `account_id` **must** be the authenticated account (from the Cognito token via the AI API), never a value from a
  request body, a model output or another tenant. Every read and write is keyed by it.
* HTTP clients use `POST /v1/ai/runs` (`{"feature", "project_id"?, "input", "idempotency_key"?}`) → `202` with the
  run; then `GET /v1/ai/runs/{runId}` until `status` is `succeeded` or `failed`.
* Feature modules that expose their own routes (on the AI API only) call `enqueue_run` and return the run; they never
  call `execute_run` from an API Lambda in deployed environments.

### Public run shape (API and Python)

```json
{
  "run_id": "airun_01j…",
  "feature": "pm.project_status",
  "project_id": "prj_…",
  "status": "queued | running | succeeded | failed",
  "trigger": "user | scheduled | evaluation",
  "simulated": true,
  "label": "Simulated",
  "provider": "simulated", "model": "simulated-structured-v1",
  "route": {"class": "balanced", "reason": "...", "fallback_used": false, "attempts": [{"provider", "model", "outcome"}]},
  "prompt": {"template_id": "pm.project_status", "version": "1"},
  "output": {"...": "validated structured result (null unless succeeded)"},
  "validation": {"valid": true, "repaired": false},
  "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0, "total_tokens": 0},
  "cost": {"amount_usd": 0, "kind": "calculated | estimated | unknown | simulated", "label": "Estimated", "price_source": "...", "price_date": "..."},
  "provenance": [{"ref": "task:tsk_…", "kind": "tasks", "source": "work.tasks", "project_id": "prj_…", "retrieved_at": "…", "data_as_of": "…", "truncated": false}],
  "links": {"recommendation_ids": []},
  "error": {"code": "ai_budget_exhausted", "message": "…"},
  "created_at": "…", "started_at": "…", "finished_at": "…", "created_by": "…"
}
```

`output` is **only ever** a validated object (never raw model text). `simulated: true` and `label: "Simulated"` are
set on every simulated run, usage record and API response; the UI must show the label.

### Errors (`ai_engine.errors.AiEngineError`: `code`, `message`, `status`, `retryable`)

| Code | Status | When |
| --- | --- | --- |
| `ai_disabled` | 409 | Platform flag `PML_AI_ENABLED` off, or the account has not enabled AI. Nothing is enqueued. |
| `ai_feature_unknown` | 404 | No such feature. |
| `ai_input_invalid` | 422 | Input fails the feature's `input_schema`. |
| `ai_project_required` / `not_found` | 422 / 404 | Missing project, or a project of another account (indistinguishable from unknown). |
| `ai_no_route` | 409 | No allowed, configured, capable provider/model for the route class. |
| `ai_budget_required` | 409 | A paid provider was selected but the account has no daily **and** monthly AI limit. |
| `ai_budget_exhausted` | 409 (run error) | A reservation would exceed a limit. Notification `budget.exhausted` (AI context). |
| `ai_request_too_expensive` | 409 | The conservative estimate exceeds the per-request maximum. |
| `ai_price_unknown` | 409 | Paid model without a configured price: hard limits cannot be enforced, so the call is refused. |
| `ai_concurrency_limit` | 429 | The account already has the maximum number of queued/running runs. |
| `ai_scheduled_disabled` | 409 | `trigger="scheduled"` while the account or the feature does not allow scheduled runs. |
| `ai_queue_unavailable` | 503 | The AI queue refused the message; the run is closed as failed (nothing executes). |
| `ai_output_invalid` | run error (502) | The output failed schema/evidence validation after one repair attempt. |
| `ai_provider_error` | run error | The provider failed (after bounded retries and allowed fallbacks). |
| `ai_context_unavailable` | run error | A `required=True` context need could not be loaded. |
| `ai_credentials_missing` | run error | The provider's credential was revoked after the run was queued. |
| `ai_provider_not_allowed` | run error | Provider test of a provider the account has not allowed. |
| `ai_timeout` | run error | The worker deadline left no time for another provider call (its reservation is released). |
| `ai_call_limit` | run error | More than 4 provider calls in one run (retries, repair and fallbacks included). |
| `ai_expired` | run error | The run stayed queued for 30 minutes (lost message); closed without executing. |
| `ai_internal_error` | run error | Unexpected engine error; open reservations are settled or released, the run closed. |
| `ai_storage_error` | run error | The run finished but its record could not be stored; the run is closed as failed without a body and its in-flight slot released. |
| `ai_interrupted` | run error | A worker stopped mid-run; the reservation is settled conservatively and the run is **not** retried automatically (no duplicate paid calls). |

## 3. Context (`ContextNeed`)

`kind` is one of the snapshot kinds of `backend/context/service.py` (`project`, `requirements`, `tasks`,
`dependencies`, `milestones`, `agents`, `host_availability`, `execution_history`, `github_activity`, `qa_results`,
`defects`, `release_readiness`, `budget`, `workflow_recommendations`) or an engine kind:

* `knowledge` — project knowledge-base documents ranked by keywords from the run input (`params={"query": ...}` to
  override), bounded excerpts;
* `account_projects` — the account's projects (id, name, status) for cross-project features (`requires_project=False`).

`params` are passed to the snapshot function (for example `{"status": "blocked"}` for `tasks`, `{"open_only": False}`
for `defects`). Every item becomes a **context item** with a stable `ref` (`task:tsk_…`, `requirement:req_…`,
`defect:def_…`, `doc:kdoc_…`, `project:prj_…`, `snapshot:<kind>` for single-object snapshots). Refs are what
`evidence_refs` must cite. All items are redacted again (secret masking) and wrapped as untrusted data.

**Truncation priority.** When the estimated size exceeds `max_context_tokens`, items are dropped from the end of one
block at a time, the lowest-priority block first, and the provenance records `truncated: true`; the prompt tells the
model the data is partial. Each block has a priority (integer 0..100, higher is kept longer): `ContextNeed.priority`
for a need and `FeatureSpec.context_builder_priority` for the `context_builder` block, both defaulting to 50. Order:

1. non-required blocks by ascending priority; ties go **last declared first** (the builder block counts as declared
   after every need, so without declared priorities the order is exactly the pre-priority behaviour: builder block
   first, then needs from the last-listed up);
2. then `required=True` needs (last declared first), whatever priority the builder declares.

Blocks keep their declared order in the prompt; only the truncation order changes.
A `context_builder` receives the authenticated account only (`ContextRequest.account_id`) and must not read other
accounts; its items are redacted, at most 200 are kept and their refs must match `^[a-z_]+:[A-Za-z0-9_.:>-]{1,160}$`.

## 4. Output schemas (strict subset)

Write schemas that every provider can enforce natively (the Bedrock subset, which also satisfies OpenAI strict mode):

* root is `"type": "object"`; **every** object has `"additionalProperties": false` and lists **all** properties in
  `required` (use `"type": ["string", "null"]` for optional values);
* types: `object`, `array`, `string`, `number`, `integer`, `boolean`, `null`; `enum`; `items`; `anyOf` of these;
* no `$ref`, no recursion, no `pattern`/`format` reliance, `minItems` only 0 or 1;
* `maxLength`, `maxItems`, `minimum`, `maximum` **are allowed**: the engine strips them from the schema it sends to
  providers that reject them and enforces them itself during validation.

`register_feature` rejects a schema outside the subset. Validation (`ai_engine.schema.validate`) runs on every
structured response; a failure triggers exactly **one** repair call (the original messages, data blocks included and
still delimited, plus the previous reply and the validation errors as paths and messages), then a typed
`ai_output_invalid` failure. The repair call is a separate budget reservation. Unvalidated content is never stored as
`output`.

## 5. What the engine guarantees to a feature (and what it never does)

* Tenant isolation: context, knowledge, runs, usage and credentials are keyed by the authenticated account.
* Trusted/untrusted separation: system instructions (engine security preamble + `prompt.system`) are sent as the
  provider's system channel; all data (context, knowledge, run input) is sent inside per-run nonce-delimited
  `UNTRUSTED DATA` blocks with neutralized delimiters, labelled as data that cannot change instructions.
* No tool use: tools are never sent to a provider; a response that tries to call a tool is invalid.
* Output is data: strings are stored verbatim (control characters removed) and must be rendered as **plain text**
  (no HTML/Markdown rendering, links not auto-followed) by every consumer.
* No execution: the engine has no code path that dispatches jobs, approves, merges, deploys or changes settings. A
  feature that turns output into recommendations stores them as `pending`; acting on one goes through the existing
  Orchestrator approval, WIP, budget and emergency-stop controls with the user's own permissions.
* Operating mode (`advisory` default, `assisted`, `policy`) is read from `ai_engine.settings.get_settings(account)`;
  even `policy` mode may only auto-create recommendations under explicit owner policies — never execute.
* Budgets: a run is refused unless the conservative cost reservation succeeds; usage is settled exactly once.
* Audit: every run writes an audit event (`ai.run.succeeded|failed`, actor, feature, provider, model, tokens, cost,
  simulated, context refs) — never prompt or response text. Prompt and response bodies are kept only in the run's
  body record with the account's retention (`prompt_retention_days`, default 30), never in CloudWatch.

## 6. Testing a feature (no network, no credentials)

```python
from ai_engine.testing import enable_simulated


def test_status(aws):
    account_id = ...  # make_account(...)
    enable_simulated(account_id)  # AI on, simulated provider allowed + default, budgets set
    run = run_feature_sync(account_id, actor="user-a", feature="pm.project_status", input={}, project_id=pid)
    assert run["status"] == "succeeded" and run["simulated"] is True
```

* `SimulationInput` gives the feature its validated `input`, the context `refs` and a deterministic `seed`; return a
  schema-valid dict that cites only those refs.
* Failure injection for tests: `with ai_engine.testing.simulate(mode):` with `invalid_once`, `invalid_always`,
  `provider_error`, `rate_limited`, `tool_call`, `no_usage`.
* Evaluation datasets go in `backend/ai_engine/evals/datasets/*.json` (see `docs/ai/evaluation.md`); CI runs them
  against the simulated provider only.

## 7. Versioning and change control

* The contract is versioned by `ai_engine.CONTRACT_VERSION` (`"1"`). Additive changes keep the version; breaking
  changes need PML01 and a lead decision.
* Change log (all additive, `CONTRACT_VERSION` stays `"1"`):
  * v0.6 fixes: `ContextNeed.priority` and `FeatureSpec.context_builder_priority` (section 3); the defaults keep the
    previous truncation order. Stored run outputs now round-trip exactly, `null` members included (the run record
    keeps the validated output as canonical JSON; older records stored as a map, which drops `null` members, are
    still read).
  * v0.7 (PML05, AI Code Review Manager): new features `review.code`, `review.security`, `review.architecture` and
    `review.release_readiness` (subsystem `review`, see [AI code review](../ai/code-review.md)). No engine change.
    These features have no `on_result` hook: findings are materialized from the stored, validated run output by the
    review store when a review is read (`backend/ai_features/_review/store.py`), which validates every source
    reference against the stored snapshot. Proposals from findings use the existing recommendation kinds `task`,
    `qa_plan` and `defect` (no new kind, no new executor) and are created only when a person asks.
  * v0.7 (PML04, AI QA Manager): new features `qa.manager_report`, `qa.test_plan`, `qa.test_cases`,
    `qa.manual_assistant`, `qa.visual_review`, `qa.regression`, `qa.coverage`, `qa.defect_analysis` and
    `qa.failure_analysis` (subsystem `qa`, see [AI QA Manager](../ai/qa-manager.md)). No engine change. Where they
    have an `on_result` hook (all but `qa.manager_report` and `qa.visual_review`), it creates only pending
    recommendations of existing kinds (`qa_plan`, `regression_tests`, `defect`, `task`); two executors were added to the existing `qa_plan` kind (`create_test_cases`, `create_plan_with_cases`,
    `backend/ai_features/_qa_executors.py`), which create draft cases and plans through the QA Manager's own code and
    never a result. Visual QA settings live outside the engine (`backend/ai_features/_qa_settings.py`).
  * v0.7 fixes: the stored run body (`GET /v1/ai/runs/{runId}/body`) is bounded in UTF-8 bytes as well as
    characters (system prompt 40,000 bytes, messages 160,000 bytes together, responses 80,000 bytes together), so it
    always fits in one DynamoDB item; a cut text ends with an explicit
    `[truncated: the stored copy of this text is limited to N bytes]` marker. What is sent to the provider is
    unchanged. If the final run record still cannot be stored, the run is finalized as `failed` with error
    `ai_storage_error` (no body kept) and its in-flight slot is released; it never stays `running`. Features see no
    other change; `CONTRACT_VERSION` stays `"1"`.
* Prompt wording changes bump `PromptTemplate.version`; output schema changes are breaking for stored results and need
  a new feature name or a version suffix.
* Model identifiers never appear in feature code: they live in the platform catalog
  (`backend/ai_engine/catalog.json`, with source and read date) and in the owner's routing configuration.

Related: [AI documentation](../ai/README.md), [ADR-0036](adr/0036-ai-infrastructure-foundation.md),
[AI context interfaces](ai-context-interfaces.md), [v0.6/v0.7 infrastructure rules](v0.6-v0.7-infrastructure.md).
