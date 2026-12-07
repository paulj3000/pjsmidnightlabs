# Routing, models and fallback

## Route classes

Features declare a class; the owner decides which model serves it.

| Class | Intended use |
| --- | --- |
| `fast` | Short summaries, cheap checks |
| `balanced` | General reasoning: status analysis, prioritization, reports |
| `deep` | Architecture, dependencies, risk, defect investigation |
| `structured` | Economical model with native structured output (extraction, test cases) |
| `long_context` | Large documents, code review |

## Resolution order

1. `routes.features[<feature>]` may move a feature to another class (owner override).
2. Chain for the class: `routes.projects[<project>][<class>]`, else `routes.classes[<class>]`, else the catalog default
   model of the account's `default_provider` for that class.
3. For every provider in `settings.fallback_providers` (in order) its catalog default for the class is appended.
4. Every candidate is checked and skipped with a recorded reason when: the provider is not the primary and not an
   allowed fallback; not in `allowed_providers`; data handling not acknowledged; not configured (no credential or
   Bedrock flag off); model unknown; `global.` Bedrock profile without explicit opt-in; no native structured output;
   context window too small; no price for a paid model.

The run stores `route.class`, `route.reason`, the candidates, the skipped entries and `fallback_used`.

## Fallback policy (explicit)

* The engine **never moves a request to another provider unless that provider is listed in the account's
  `fallback_providers`** (and is allowed and acknowledged). A class chain that names another provider is not enough.
* Within the chain, the next candidate is tried after provider errors of kind `auth`, `not_found`, `invalid_request`,
  `quota`, `rate_limited` (after bounded retries), `unavailable` or `timeout`. Each call has its own budget
  reservation.
* Transient errors (`429` with retry-after, `5xx`, throttling) are retried at most twice with backoff and jitter, never
  when the provider may already have billed the call; at most 4 provider calls per run (retries, repair, fallbacks).

## Custom models and prices

`PUT /v1/ai/routes` accepts `models` (provider, model_id, context_window, max_output_tokens, capabilities,
source_url, read_date) and `prices` (per 1M tokens: input, output, cache read/write, optional long-context tier;
`source_url` and `read_date` required). Use this for Azure deployment names, OpenRouter/Ollama models or price
updates. Prices are labelled as estimates everywhere.
